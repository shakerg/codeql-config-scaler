import base64
import hashlib
import re
import time
from .github import SyncError, ApiError, repo_path, contents, decode_file, installation_token

MARKER = '# managed-by: codeql-config-scaler; source-sha256: '
PER_PAGE = 100
MAX_INVENTORY = 100_000  # GitHub's documented repositories-per-organization limit
INVENTORY_ATTEMPTS = 3
ORPHAN_BATCH = 500


class InventoryChanged(SyncError):
    pass


def managed_bytes(source):
    return (MARKER+hashlib.sha256(source).hexdigest()+'\n').encode()+source


def managed_source(content):
    if content is None:return None
    header, separator, body=content.partition(b'\n')
    if not separator:return None
    prefix=MARKER if header.startswith(MARKER.encode()) else None
    if prefix is None:return None
    digest=header[len(prefix):].decode('ascii',errors='replace')
    if not re.fullmatch(r'[a-f0-9]{64}',digest) or hashlib.sha256(body).hexdigest()!=digest:
        raise SyncError('App-owned marker invalid or file edited; manual review required')
    return body


def target_file(gh,cfg,name,token,ref):
    try:obj=contents(gh,cfg.owner,name,cfg.target_path,token,ref)
    except ApiError as e:
        if e.status==404:return None,None
        raise
    return decode_file(obj),obj['sha']


def selected_ids(gh,cfg,token):
    item=gh.request('GET',f'/orgs/{cfg.owner}/private-registries/{cfg.registry_name}',token)
    if (item.get('name')!=cfg.registry_name or item.get('registry_type')!='git_source'
            or item.get('url','').rstrip('/')!=f'https://github.com/{cfg.owner}/{cfg.source_repo}'
            or item.get('visibility')!='selected'):
        raise SyncError('Git Source registry name/type/URL/visibility mismatch; no writes')
    ids=item.get('selected_repository_ids')
    if not isinstance(ids,list) or any(type(i) is not int or i<=0 for i in ids) or len(ids)!=len(set(ids)):
        raise SyncError('selected repository IDs absent/invalid; no writes')
    return set(ids)


def paged(gh,path,token,key=None):
    count=0; total=None
    for page in range(1,MAX_INVENTORY//PER_PAGE+2):
        data=gh.request('GET',f'{path}?per_page={PER_PAGE}&page={page}',token)
        if key:
            items=data.get(key); observed=data.get('total_count')
            if type(observed) is not int or observed<1 or observed>MAX_INVENTORY:
                raise SyncError('repository inventory count invalid; no writes')
            if total is not None and observed!=total:
                raise InventoryChanged('repository inventory count changed; no writes')
            total=observed
        else:items=data
        if not isinstance(items,list) or len(items)>PER_PAGE:
            raise SyncError('inventory page invalid; no writes')
        if not items and total is not None and count<total:
            raise InventoryChanged('repository inventory incomplete; no writes')
        for item in items:
            count+=1
            if count>MAX_INVENTORY or (total is not None and count>total):
                raise SyncError('inventory exceeds cap; no writes')
            yield item
        if key and count==total:return
        if len(items)<PER_PAGE:
            if key and count!=total:raise InventoryChanged('repository inventory short page; no writes')
            return
    raise SyncError('inventory pagination exceeded cap; no writes')


def inventory(gh,cfg,token):
    # Large listings span many requests, so repositories can be added or removed midway.
    for attempt in range(1,INVENTORY_ATTEMPTS+1):
        try:return read_inventory(gh,cfg,token)
        except InventoryChanged:
            if attempt==INVENTORY_ATTEMPTS:raise


def read_inventory(gh,cfg,token):
    by_id={};names=set();main_ids=set()
    for r in paged(gh,'/installation/repositories',token,'repositories'):
        rid,name=r.get('id'),r.get('name')
        if (type(rid) is not int or rid<=0 or not isinstance(name,str)
                or r.get('full_name','').lower()!=f'{cfg.owner}/{name}'.lower()):
            raise SyncError('invalid installed repository; no writes')
        if rid in by_id or name in names:
            raise InventoryChanged('duplicate installed repository; no writes')
        repo_path(cfg.owner,name)
        by_id[rid]=name;names.add(name)
        if r.get('default_branch','main')=='main':main_ids.add(rid)
    if cfg.source_repo not in names:raise SyncError('source repo not in App installation')
    return by_id,main_ids


def property_enrolled_ids(gh,cfg,token):
    ids=set()
    for entry in paged(gh,f'/orgs/{cfg.owner}/properties/values',token):
        rid,props=entry.get('repository_id'),entry.get('properties')
        if type(rid) is not int or not isinstance(props,list):
            raise SyncError('organization property values invalid; no writes')
        if any(p.get('property_name')==cfg.property_name and p.get('value')==cfg.local_property for p in props):
            ids.add(rid)
    return ids


def orphan_batch(ids,slot):
    # Stateless rotation: every ID is covered once per full pass. Reshuffling each
    # pass keeps regularly dropped scheduled runs from always skipping the same IDs.
    batches=max(1,-(-len(ids)//ORPHAN_BATCH))
    cycle,index=divmod(slot,batches)
    order=sorted(ids,key=lambda i:hashlib.sha256(f'{cycle}:{i}'.encode()).digest())
    return set(order[index*ORPHAN_BATCH:(index+1)*ORPHAN_BATCH]),index+1,batches


def property_value(gh,cfg,token,name):
    entries=gh.request('GET',repo_path(cfg.owner,name)+'/properties/values',token)
    if not isinstance(entries,list):raise SyncError('property read invalid')
    fields=[x for x in entries if x.get('property_name')==cfg.property_name]
    if len(fields)>1:raise SyncError('ambiguous CodeQL property')
    return fields[0].get('value') if fields else None


def set_property(gh,cfg,token,name,value):
    gh.request('PATCH',f'/orgs/{cfg.owner}/properties/values',token,{
        'repository_names':[name],
        'properties':[{'property_name':cfg.property_name,'value':value}]})
    if property_value(gh,cfg,token,name)!=value:
        raise SyncError('property write not confirmed; stop')


def assert_repo(gh,cfg,name,token,expected_id):
    r=gh.request('GET',repo_path(cfg.owner,name),token)
    if (r.get('full_name','').lower()!=f'{cfg.owner}/{name}'.lower() or r.get('default_branch')!='main'
            or r.get('archived') or r.get('disabled') or type(r.get('id')) is not int
            or r.get('id')!=expected_id):
        raise SyncError(f'{name}: repository unavailable or default branch is not main')
    return r['id']


def plan_target(gh,cfg,token,name,expected_id):
    rid=assert_repo(gh,cfg,name,token,expected_id)
    enrolled=rid in selected_ids(gh,cfg,token)
    prop=property_value(gh,cfg,token,name)
    source=None
    if enrolled:
        source_ref=gh.request('GET',repo_path(cfg.owner,cfg.source_repo)+'/branches/main',token)['commit']['sha']
        source=decode_file(contents(gh,cfg.owner,cfg.source_repo,cfg.source_path,token,source_ref))
    ref=gh.request('GET',repo_path(cfg.owner,name)+'/branches/main',token)['commit']['sha']
    current,sha=target_file(gh,cfg,name,token,ref)
    owned=managed_source(current)
    if enrolled:
        if prop not in (None,cfg.local_property):return {'status':'OTHER_PROPERTY'}
        if current is not None and owned is None:
            if name not in cfg.adopt_repositories:return {'status':'UNMANAGED_CONFIG'}
            operation='ADOPT'
        else:
            operation='UNCHANGED' if owned==source and prop==cfg.local_property else 'INSTALL_OR_UPDATE'
    else:
        if owned is None:
            return {'status':'MANUAL_PROPERTY_RESET_REQUIRED' if prop==cfg.local_property else 'NOT_SELECTED_NO_MANAGED_FILE'}
        if prop not in (None,cfg.local_property):return {'status':'OTHER_PROPERTY'}
        operation='REMOVE'
    return {'status':operation,'rid':rid,'prop':prop,'source':source,
            'digest':hashlib.sha256(source if source is not None else owned).hexdigest(),
            'ref':ref,'current':current,'blob_sha':sha}


def apply_target(gh,cfg,token,name,plan,expected_id):
    if plan['status']=='UNCHANGED':return {'status':'UNCHANGED','digest':plan['digest']}
    # Replan just before mutation; no stale selection/property/branch/blob writes.
    fresh=plan_target(gh,cfg,token,name,expected_id)
    if fresh!=plan:raise SyncError(f'{name}: state changed before write; retry next cycle')
    assert_repo(gh,cfg,name,token,expected_id)
    if plan['status'] in ('INSTALL_OR_UPDATE','ADOPT'):
        desired=managed_bytes(plan['source'])
        if desired!=plan['current']:
            body={'message':('Adopt existing CodeQL config as App-managed ' if plan['status']=='ADOPT' else 'Sync App-managed CodeQL config ')+plan['digest'][:12],
                  'content':base64.b64encode(desired).decode(),'branch':'main'}
            if plan['blob_sha']:body['sha']=plan['blob_sha']
            gh.request('PUT',repo_path(cfg.owner,name)+'/contents/'+cfg.target_path,token,body)
            if target_file(gh,cfg,name,token,'main')[0]!=desired:
                raise SyncError(f'{name}: file write unconfirmed; property unchanged')
        if plan['prop']!=cfg.local_property:
            set_property(gh,cfg,token,name,cfg.local_property)
        return {'status':'ADOPTED' if plan['status']=='ADOPT' else 'DIRECT_WRITTEN',
                'digest':plan['digest']}
    if plan['prop']==cfg.local_property:
        set_property(gh,cfg,token,name,None)
    if plan['rid'] in selected_ids(gh,cfg,token):
        raise SyncError(f'{name}: selection changed after property reset')
    assert_repo(gh,cfg,name,token,expected_id)
    current,sha=target_file(gh,cfg,name,token,'main')
    if current!=plan['current'] or sha!=plan['blob_sha'] or managed_source(current) is None:
        raise SyncError(f'{name}: file changed after property reset; not deleted')
    gh.request('DELETE',repo_path(cfg.owner,name)+'/contents/'+cfg.target_path,token,{
        'message':'Remove App-managed CodeQL config after deselection','sha':sha,'branch':'main'})
    if target_file(gh,cfg,name,token,'main')[0] is not None:
        raise SyncError(f'{name}: deletion unconfirmed')
    return {'status':'DIRECT_REMOVED','digest':plan['digest']}


def reconcile(gh,cfg,jwt,apply=False):
    inst=gh.request('GET',f'/app/installations/{cfg.installation_id}',jwt)
    if inst.get('account',{}).get('login','').lower()!=cfg.owner.lower() or inst.get('repository_selection') not in ('all','selected'):
        raise SyncError('installation owner/scope mismatch')
    read=installation_token(gh,jwt,cfg.installation_id,cfg.owner,cfg.source_repo)
    by_id,main_ids=inventory(gh,cfg,read)
    selected=selected_ids(gh,cfg,read)
    if selected-set(by_id):raise SyncError('selected repo lacks App access; no writes')
    source_id=next(i for i,n in by_id.items() if n==cfg.source_repo)
    if source_id in selected:raise SyncError('source selected as target; no writes')
    if len(selected)>cfg.max_targets:raise SyncError('selected target count over limit; no writes')
    candidates={by_id[i] for i in selected}
    if set(cfg.adopt_repositories)-candidates:
        raise SyncError('adoption allowlist contains a nonselected repository; no writes')
    # Deselected repositories normally still carry our property. Files left after an
    # interrupted removal do not, so also check a rotating batch of the others.
    # Never modify a nonselected human file: ownership marker must validate first.
    unselected=main_ids-selected-{source_id}
    flagged=property_enrolled_ids(gh,cfg,read)&unselected
    batch,index,batches=orphan_batch(unselected-flagged,int(time.time()//cfg.interval))
    for rid in sorted(flagged|batch,key=by_id.get):
        name=by_id[rid]
        try:
            file,_=target_file(gh,cfg,name,read,'main')
            if managed_source(file) is None:continue
        except SyncError as e:raise SyncError(f'{name}: {e}') from None
        repo=gh.request('GET',repo_path(cfg.owner,name),read)
        if repo.get('default_branch')!='main':continue
        if repo.get('id')!=rid:
            raise SyncError('repository identity changed during sweep; no writes')
        candidates.add(name)
    if len(candidates)>cfg.max_targets:raise SyncError('managed target count over limit; no writes')
    ids_by_name={n:i for i,n in by_id.items()}
    plans={};tokens={}
    for name in sorted(candidates):
        token=installation_token(gh,jwt,cfg.installation_id,cfg.owner,cfg.source_repo,name,write=True)
        tokens[name]=token
        plan=plan_target(gh,cfg,token,name,ids_by_name[name])
        if plan['status'] in ('UNMANAGED_CONFIG','OTHER_PROPERTY','MANUAL_PROPERTY_RESET_REQUIRED'):
            raise SyncError(f'{name}: manual review required; no targets changed')
        plans[name]=plan
    results={name:apply_target(gh,cfg,tokens[name],name,plans[name],ids_by_name[name]) for name in sorted(plans)} if apply else {
        name:{'status':p['status'],**({'digest':p['digest']} if 'digest' in p else {})} for name,p in plans.items()}
    return {'status':'RECONCILED','installed_count':len(by_id),'selected_count':len(selected),
            'orphan_batch':f'{index}/{batches}','targets':results}
