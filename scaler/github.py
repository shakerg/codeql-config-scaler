"""Small, bounded GitHub REST client and installation-token minting."""
import base64
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

API = 'https://api.github.com'
MAX_RESPONSE = 3 * 1024 * 1024


class SyncError(Exception):
    pass


class ApiError(SyncError):
    def __init__(self, status, method, path):
        self.status = status
        super().__init__(f'GitHub API {status} on {method} {path.split("?")[0]}')


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def app_jwt(app_id, key_path):
    if not str(app_id).isdigit():
        raise SyncError('App ID must be numeric')
    key = Path(key_path)
    if not key.is_file() or key.is_symlink() or key.stat().st_mode & 0o077:
        raise SyncError('App private key must be a regular mode-0600 file')
    now = int(time.time())
    h = b64url(b'{"alg":"RS256","typ":"JWT"}')
    p = b64url(json.dumps({'iat':now-60,'exp':now+540,'iss':str(app_id)},separators=(',',':')).encode())
    unsigned = f'{h}.{p}'
    result = subprocess.run(['openssl','dgst','-sha256','-sign',str(key)],input=unsigned.encode(),capture_output=True,check=False)
    if result.returncode:
        raise SyncError('OpenSSL JWT signing failed')
    return f'{unsigned}.{b64url(result.stdout)}'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


class GitHub:
    def __init__(self, opener=None):
        self.opener = opener or urllib.request.build_opener(NoRedirect).open

    def request(self, method, path, token, body=None):
        if not path.startswith('/') or path.startswith('//') or '\n' in path:
            raise SyncError('invalid API path')
        data = json.dumps(body,separators=(',',':')).encode() if body is not None else None
        req = urllib.request.Request(API+path, data=data, method=method, headers={
            'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28',
            'Authorization':'Bearer '+token,'User-Agent':'codeql-config-scaler/0.1',
            **({'Content-Type':'application/json'} if data is not None else {})})
        try:
            with self.opener(req, timeout=20) as response:
                raw = response.read(MAX_RESPONSE+1)
                if len(raw) > MAX_RESPONSE:
                    raise SyncError('API response too large')
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            if error.code in (403,429):
                raise SyncError(f'GitHub API {error.code}; retry later, respecting rate limits') from None
            raise ApiError(error.code, method, path) from None
        except urllib.error.URLError:
            raise SyncError('GitHub API network error') from None


def repo_path(owner, name):
    if any(not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', n) for n in (owner,name)):
        raise SyncError('invalid repository owner/name')
    return f'/repos/{owner}/{name}'


def contents(gh, owner, name, path, token, ref='main'):
    from urllib.parse import urlencode
    return gh.request('GET', f'{repo_path(owner,name)}/contents/{path}?{urlencode({"ref":ref})}', token)


def decode_file(obj):
    if obj.get('type') != 'file' or obj.get('encoding') != 'base64':
        raise SyncError('expected base64 Contents file')
    try:
        data = base64.b64decode(obj['content'])
    except (ValueError, KeyError):
        raise SyncError('invalid Contents file') from None
    if not data or len(data)>1024*1024:
        raise SyncError('config must be nonempty and <=1 MiB')
    return data


def installation_token(gh, jwt, installation_id, owner, source, target=None, write=False):
    if not str(installation_id).isdigit():
        raise SyncError('installation ID must be numeric')
    inst=gh.request('GET',f'/app/installations/{installation_id}',jwt)
    if inst.get('account',{}).get('login','').lower()!=owner.lower():
        raise SyncError('installation owner mismatch')
    permissions={'contents':'write' if write else 'read',
                 'organization_private_registries':'read',
                 'organization_custom_properties':'write' if write else 'read'}
    body={'permissions':permissions}
    if target is not None:
        if target==source:raise SyncError('source cannot be target')
        body['repositories']=[source,target]
    result=gh.request('POST',f'/app/installations/{installation_id}/access_tokens',jwt,body)
    if any(result.get('permissions',{}).get(k)!=v for k,v in permissions.items()):
        raise SyncError('installation token permissions mismatch')
    if target is not None and {r.get('name') for r in result.get('repositories',[])}!={source,target}:
        raise SyncError('installation token repository scope mismatch')
    return result['token']
