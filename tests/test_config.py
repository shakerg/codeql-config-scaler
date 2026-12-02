import os
import tempfile
import unittest
from unittest.mock import patch
from scaler.config import Config
from scaler.github import SyncError,app_jwt

class Tests(unittest.TestCase):
    def test_config_required_and_bounds(self):
        env={'GITHUB_ORG':'acme','SOURCE_REPO':'codeql-source','GIT_SOURCE_REGISTRY':'CODEQL_SOURCE',
             'GITHUB_APP_ID':'42','GITHUB_INSTALLATION_ID':'123','GITHUB_APP_KEY_PATH':'/secrets/app.pem'}
        with patch.dict(os.environ,env,clear=True):
            c=Config.from_env();self.assertEqual(c.interval,1800);self.assertEqual(c.local_property,'./.github/codeql/config.yml')
        with patch.dict(os.environ,{'GITHUB_ORG':'bad/name'},clear=True):
            with self.assertRaises(SyncError):Config.from_env()
        with self.assertRaises(SyncError):Config('bad/name','src','reg','42','1','key').validate()
    def test_key_permissions_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=os.path.join(t,'app.pem')
            with open(p,'wb') as f:f.write(b'not-a-key')
            os.chmod(p,0o644)
            with self.assertRaisesRegex(SyncError,'0600'):app_jwt('42',p)

if __name__=='__main__':unittest.main()
