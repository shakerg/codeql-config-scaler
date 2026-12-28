import base64
import hashlib
import unittest
from urllib.parse import parse_qs,urlsplit
from unittest.mock import patch
from scaler.config import Config
from scaler.github import SyncError, ApiError
from scaler.reconcile import reconcile, managed_bytes, managed_source, paged, ORPHAN_BATCH

SRC=b'name: customer config\nqueries:\n  - uses: security-extended\n'
CFG=Config('example-org','central-config','CONFIG_SOURCE','42','123','/key')

class FakeGitHub:
    def __init__(self):
        self.repos={'central-config':5,'alpha':7,'beta':8}
        self.selected={7}
        self.files={'central-config':SRC}
        self.props={}
        self.calls=[]
        self.events=[]
        self.permissions={'contents':'write','organization_private_registries':'read','organization_custom_properties':'write'}
        self.property_failure=False
        self.main={k:'a'*40 for k in self.repos}
        self.default_branches={}
    def page(self,path):
        q=parse_qs(urlsplit(path).query);size=int(q['per_page'][0]);start=(int(q['page'][0])-1)*size
        return list(self.repos.items())[start:start+size]
    def request(self,method,path,token,body=None):
        self.calls.append((method,path,body))
        if path=='/app/installations/123':return {'account':{'login':CFG.owner},'repository_selection':'all'}
        if path=='/app/installations/123/access_tokens':
            if body.get('repositories'):
                assert body['repositories'][0]=='central-config'
                assert body['permissions']['contents']=='write'
                target=body['repositories'][1]
                assert target in self.repos
                return {'token':'write-'+target,'permissions':body['permissions'],
                        'repositories':[{'name':n} for n in body['repositories']]}
            assert body['permissions']['contents']=='read'
            return {'token':'read','permissions':body['permissions']}
        if path.startswith('/installation/repositories?'):
            return {'total_count':len(self.repos),'repositories':[
                {'id':i,'name':n,'full_name':CFG.owner+'/'+n,'default_branch':self.default_branches.get(n,'main')}
                for n,i in self.page(path)]}
        if path.startswith('/orgs/example-org/private-registries/'):
            return {'name':CFG.registry_name,'registry_type':'git_source',
                    'url':'https://github.com/example-org/central-config','visibility':'selected',
                    'selected_repository_ids':sorted(self.selected)}
        if path.startswith('/orgs/example-org/properties/values?'):
            return [{'repository_id':i,'repository_name':n,'properties':[
                {'property_name':CFG.property_name,'value':self.props.get(n)}]} for n,i in self.page(path)]
        if path=='/orgs/example-org/properties/values' and method=='PATCH':
            name=body['repository_names'][0]
            assert len(body['repository_names'])==1
            if self.property_failure:raise ApiError(403,method,path)
            self.props[name]=body['properties'][0]['value']
            self.events.append(('property',name,self.props[name]));return {}
        if path.startswith('/repos/example-org/'):
            parts=path.split('/')
            name=parts[3]
            if path==f'/repos/example-org/{name}':
                return {'id':self.repos[name],'full_name':'example-org/'+name,
                        'default_branch':self.default_branches.get(name,'main'),'archived':False,'disabled':False}
            if path.endswith('/properties/values'):
                return [{'property_name':CFG.property_name,'value':self.props[name]}] if self.props.get(name) else []
            if path.endswith('/branches/main'):
                return {'commit':{'sha':self.main[name]}}
            if '/contents/' in path:
                if method=='GET':
                    if name not in self.files:raise ApiError(404,method,path)
                    return {'type':'file','encoding':'base64','content':base64.b64encode(self.files[name]).decode(),
                            'sha':hashlib.sha256(self.files[name]).hexdigest()}
                if method=='PUT':
                    assert body['branch']=='main'
                    if name in self.files:assert body['sha']==hashlib.sha256(self.files[name]).hexdigest()
                    self.files[name]=base64.b64decode(body['content'])
                    self.main[name]='b'*40
                    self.events.append(('file-write',name));return {}
                if method=='DELETE':
                    assert body['sha']==hashlib.sha256(self.files[name]).hexdigest()
                    del self.files[name];self.main[name]='c'*40
                    self.events.append(('file-delete',name));return {}
        raise AssertionError((method,path))

class Tests(unittest.TestCase):
    def run_reconcile(self,g,apply=False):return reconcile(g,CFG,'jwt',apply)
    def test_selected_install_update_idempotent(self):
        g=FakeGitHub()
        p=self.run_reconcile(g)
        self.assertEqual(p['targets']['alpha']['status'],'INSTALL_OR_UPDATE')
        self.assertFalse(g.events)
        r=self.run_reconcile(g,True)
        self.assertEqual(r['targets']['alpha']['status'],'DIRECT_WRITTEN')
        self.assertEqual(g.events,[('file-write','alpha'),('property','alpha',CFG.local_property)])
        self.assertEqual(managed_source(g.files['alpha']),SRC)
        self.assertEqual(self.run_reconcile(g,True)['targets']['alpha']['status'],'UNCHANGED')
    def test_deselection_property_before_delete(self):
        g=FakeGitHub();self.run_reconcile(g,True);g.events=[];g.selected.clear()
        self.assertEqual(self.run_reconcile(g,True)['targets']['alpha']['status'],'DIRECT_REMOVED')
        self.assertEqual(g.events,[('property','alpha',None),('file-delete','alpha')])
        self.assertNotIn('alpha',g.files)
        self.assertNotIn('alpha',self.run_reconcile(g)['targets'])
    def test_interrupted_removal_orphan_is_retried(self):
        g=FakeGitHub();g.selected.clear();g.files['alpha']=managed_bytes(SRC)
        self.assertEqual(self.run_reconcile(g,True)['targets']['alpha']['status'],'DIRECT_REMOVED')
        self.assertEqual(g.events,[('file-delete','alpha')])
    def test_repository_identity_change_blocks_all_mutations(self):
        g=FakeGitHub();old=g.request
        def changed(method,path,token,body=None):
            value=old(method,path,token,body)
            if path=='/repos/example-org/alpha':value['id']=999
            return value
        g.request=changed
        with self.assertRaisesRegex(SyncError,'repository unavailable'):
            self.run_reconcile(g,True)
        self.assertFalse(g.events)
    def test_removal_does_not_depend_on_valid_central_source(self):
        g=FakeGitHub();g.selected.clear();g.files['alpha']=managed_bytes(SRC)
        g.files.pop('central-config')
        self.assertEqual(self.run_reconcile(g,True)['targets']['alpha']['status'],'DIRECT_REMOVED')
    def test_human_property_file_untouched(self):
        g=FakeGitHub();g.selected.clear();g.files['beta']=b'name: human\n';g.props['beta']=CFG.local_property
        self.assertEqual(self.run_reconcile(g,True)['targets'],{})
        self.assertFalse(g.events)
    def test_explicit_adoption_of_one_selected_human_file(self):
        g=FakeGitHub();g.files['alpha']=b'name: human\n';g.props['alpha']=CFG.local_property
        cfg=Config('example-org','central-config','CONFIG_SOURCE','42','123','/key',
                   adopt_repositories=('alpha',))
        preview=reconcile(g,cfg,'jwt',False)
        self.assertEqual(preview['targets']['alpha']['status'],'ADOPT')
        self.assertEqual(g.events,[])
        result=reconcile(g,cfg,'jwt',True)
        self.assertEqual(result['targets']['alpha']['status'],'ADOPTED')
        self.assertEqual(managed_source(g.files['alpha']),SRC)
        self.assertEqual(g.events,[('file-write','alpha')])
    def test_adoption_does_not_override_other_property_or_unselected_repo(self):
        cfg=Config('example-org','central-config','CONFIG_SOURCE','42','123','/key',
                   adopt_repositories=('alpha',))
        g=FakeGitHub();g.files['alpha']=b'name: human\n';g.props['alpha']='./custom/codeql.yml'
        with self.assertRaisesRegex(SyncError,'manual review'):
            reconcile(g,cfg,'jwt',True)
        self.assertEqual(g.events,[])
        g.props['alpha']=None;g.selected.clear()
        with self.assertRaisesRegex(SyncError,'nonselected'):
            reconcile(g,cfg,'jwt',True)
        self.assertEqual(g.files['alpha'],b'name: human\n')
    def test_unlisted_human_file_still_blocks_even_with_other_repo_allowlisted(self):
        g=FakeGitHub();g.selected={7,8};g.files['beta']=b'name: human\n'
        cfg=Config('example-org','central-config','CONFIG_SOURCE','42','123','/key',
                   adopt_repositories=('alpha',))
        with self.assertRaisesRegex(SyncError,'manual review'):
            reconcile(g,cfg,'jwt',True)
        self.assertEqual(g.events,[])
    def test_selected_unmanaged_blocks_all(self):
        g=FakeGitHub();g.selected={7,8};g.files['beta']=b'name: human\n'
        with self.assertRaisesRegex(SyncError,'manual review'):
            self.run_reconcile(g,True)
        self.assertFalse(g.events)
    def test_property_denial_leaves_file_for_retry(self):
        g=FakeGitHub();g.property_failure=True
        with self.assertRaises(ApiError):self.run_reconcile(g,True)
        self.assertEqual(g.events,[('file-write','alpha')]);self.assertNotIn('alpha',g.props)
        g.property_failure=False
        self.run_reconcile(g,True)
        self.assertEqual(g.props['alpha'],CFG.local_property)
    def test_registry_missing_ids_fail_closed(self):
        g=FakeGitHub();old=g.request
        def broken(method,path,token,body=None):
            val=old(method,path,token,body)
            if '/private-registries/' in path:val.pop('selected_repository_ids')
            return val
        g.request=broken
        with self.assertRaisesRegex(SyncError,'IDs absent'):self.run_reconcile(g,True)
        self.assertFalse(g.events)
    def test_marker_tamper_fails_closed(self):
        g=FakeGitHub();g.files['alpha']=managed_bytes(SRC)+b'# human edit\n'
        with self.assertRaisesRegex(SyncError,'marker invalid'):
            self.run_reconcile(g,True)
        self.assertFalse(g.events)
    def test_inventory_mismatch_fails(self):
        g=FakeGitHub();old=g.request
        def broken(method,path,token,body=None):
            val=old(method,path,token,body)
            if path.startswith('/installation/repositories?'):val['total_count']=4
            return val
        g.request=broken
        with self.assertRaisesRegex(SyncError,'short page'):self.run_reconcile(g,True)
        self.assertFalse(g.events)
    def large_org(self,unselected):
        g=FakeGitHub()
        for i in range(unselected):
            g.repos[f'extra-{i}']=1000+i
        g.main={k:'a'*40 for k in g.repos}
        return g
    def test_large_installation_only_limits_managed_repositories(self):
        g=self.large_org(2500)
        r=self.run_reconcile(g,True)
        self.assertEqual((r['installed_count'],r['selected_count']),(2503,1))
        self.assertEqual({n:t['status'] for n,t in r['targets'].items()},{'alpha':'DIRECT_WRITTEN'})
        g.calls=[]
        self.run_reconcile(g,True)
        self.assertLess(len(g.calls),ORPHAN_BATCH+100)
    def test_large_installation_removes_deselected_repository_in_next_run(self):
        g=self.large_org(2500);self.run_reconcile(g,True);g.selected.clear()
        with patch('scaler.reconcile.orphan_batch',return_value=(set(),1,1)):
            self.assertEqual(self.run_reconcile(g,True)['targets']['alpha']['status'],'DIRECT_REMOVED')
    def test_large_installation_recovers_orphan_within_one_pass(self):
        g=self.large_org(2500);g.selected.clear();g.files['extra-1234']=managed_bytes(SRC)
        removed=[]
        for run in range(6):
            with patch('scaler.reconcile.time.time',return_value=600*CFG.interval+run*CFG.interval):
                removed+=self.run_reconcile(g,True)['targets']
        self.assertEqual(removed,['extra-1234'])
        self.assertNotIn('extra-1234',g.files)
    def test_every_other_run_dropped_still_recovers_orphans(self):
        g=self.large_org(2500);g.selected.clear()
        orphans={f'extra-{i}' for i in range(0,2500,100)}
        g.files.update({n:managed_bytes(SRC) for n in orphans})
        for run in range(0,120,2):
            with patch('scaler.reconcile.time.time',return_value=run*CFG.interval):self.run_reconcile(g,True)
        self.assertFalse(orphans&set(g.files))
    def test_unselected_non_main_repository_is_not_read(self):
        g=FakeGitHub();g.files['beta']=managed_bytes(SRC)+b'# edited\n';g.default_branches['beta']='trunk'
        self.assertNotIn('beta',self.run_reconcile(g,True)['targets'])
    def test_unselected_invalid_file_error_names_repository(self):
        g=FakeGitHub();g.files['beta']=managed_bytes(SRC)+b'# edited\n'
        with self.assertRaisesRegex(SyncError,'beta: .*marker invalid'):self.run_reconcile(g,True)
        self.assertFalse(g.events)
    def test_repository_created_during_listing_is_retried(self):
        g=self.large_org(150);old=g.request
        def growing(method,path,token,body=None):
            if path.startswith('/installation/repositories?') and path.endswith('&page=2') and 'new' not in g.repos:
                g.repos['new']=9999;g.main['new']='a'*40
            return old(method,path,token,body)
        g.request=growing
        self.assertEqual(self.run_reconcile(g)['installed_count'],154)
    def test_paged_two_pages(self):
        class Pages:
            def request(self,method,path,token):
                page=int(path.rsplit('page=',1)[1])
                return {'total_count':101,'repositories':[{'id':i} for i in range(100)] if page==1 else [{'id':100}]}
        self.assertEqual(len(list(paged(Pages(),'/installation/repositories','token','repositories'))),101)

if __name__=='__main__':unittest.main()
