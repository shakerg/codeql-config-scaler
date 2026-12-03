"""Validated customer configuration. No repository names or credentials in image."""
import os
import re
from dataclasses import dataclass
from .github import SyncError

NAME = re.compile(r'[A-Za-z0-9_.-]{1,100}\Z')

@dataclass(frozen=True)
class Config:
    owner: str
    source_repo: str
    registry_name: str
    app_id: str
    installation_id: str
    key_path: str
    source_path: str = 'config.yml'
    target_path: str = '.github/codeql/config.yml'
    property_name: str = 'github-codeql-config-file'
    interval: int = 1800
    max_targets: int = 100
    adopt_repositories: tuple[str, ...] = ()

    @classmethod
    def from_env(cls):
        keys=('GITHUB_ORG','SOURCE_REPO','GIT_SOURCE_REGISTRY','GITHUB_APP_ID','GITHUB_INSTALLATION_ID','GITHUB_APP_KEY_PATH')
        missing=[k for k in keys if not os.getenv(k)]
        if missing:raise SyncError('missing configuration: '+', '.join(missing))
        cfg=cls(*(os.environ[k] for k in keys),interval=int(os.getenv('POLL_SECONDS','1800')),
                max_targets=int(os.getenv('MAX_TARGETS','100')),
                adopt_repositories=tuple(x.strip() for x in os.getenv('ADOPT_REPOSITORIES','').split(',') if x.strip()))
        cfg.validate()
        return cfg

    def validate(self):
        if any(not NAME.fullmatch(x) for x in (self.owner,self.source_repo,self.registry_name,self.property_name)):
            raise SyncError('invalid organization/repository/registry/property name')
        if not self.app_id.isdigit() or not self.installation_id.isdigit():
            raise SyncError('invalid App/installation ID')
        if not 300<=self.interval<=86400 or not 1<=self.max_targets<=1000:
            raise SyncError('poll interval or target limit out of range')
        if (len(self.adopt_repositories)!=len(set(self.adopt_repositories))
                or len(self.adopt_repositories)>self.max_targets
                or self.source_repo in self.adopt_repositories
                or any(not NAME.fullmatch(x) for x in self.adopt_repositories)):
            raise SyncError('invalid per-repository adoption allowlist')
        if self.source_path != 'config.yml' or self.target_path != '.github/codeql/config.yml':
            raise SyncError('this release supports only fixed config paths')

    @property
    def local_property(self):return './'+self.target_path
