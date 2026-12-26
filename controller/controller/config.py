import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    token: str
    data_root: Path = Path('/srv/coding-fleet')
    quota_mode: str = 'xfs'
    image: str = 'coding-fleet-runtime:1.0'
    gateway: str = 'coding-fleet-gateway'
    controller_container: str = 'coding-fleet-controller'
    source_release_volume: str = ''
    source_credential_volume: str = ''
    project_id_start: int = 10000
    project_id_end: int = 999999
    inode_limit: int = 0
    docker_timeout: int = 30
    codex_broker_url: str = ''

    def __post_init__(self):
        if not self.token.strip() or self.token != self.token.strip():
            raise ValueError('CONTROLLER_TOKEN must be a nonempty opaque secret without surrounding whitespace')
        if self.quota_mode not in {'xfs', 'development'}:
            raise ValueError('QUOTA_MODE must be xfs or development')
        if not re.fullmatch(r'/[A-Za-z0-9_./-]+', str(self.data_root)) or '..' in self.data_root.parts:
            raise ValueError('DATA_ROOT must be an absolute path without whitespace or traversal')
        if not 1 <= self.project_id_start <= self.project_id_end <= 4294967294:
            raise ValueError('Reserve a nonzero XFS project ID range')
        if self.inode_limit < 0 or not 1 <= self.docker_timeout <= 120:
            raise ValueError('Invalid inode limit or Docker timeout')
        if (self.source_release_volume or self.source_credential_volume) and self.quota_mode != 'development':
            raise ValueError('SOURCE_RELEASE_VOLUME and SOURCE_CREDENTIAL_VOLUME are development-only')
        if not self.gateway or not self.image:
            raise ValueError('GATEWAY_CONTAINER and INSTANCE_IMAGE must be nonempty')

    @classmethod
    def from_env(cls):
        return cls(
            token=os.environ.get('CONTROLLER_TOKEN', ''),
            data_root=Path(os.environ.get('DATA_ROOT', '/srv/coding-fleet')),
            quota_mode=os.environ.get('QUOTA_MODE', 'xfs'),
            image=os.environ.get('INSTANCE_IMAGE', 'coding-fleet-runtime:1.0'),
            gateway=os.environ.get('GATEWAY_CONTAINER', 'coding-fleet-gateway'),
            controller_container=os.environ.get('CONTROLLER_CONTAINER', os.environ.get('HOSTNAME', 'coding-fleet-controller')),
            source_release_volume=os.environ.get('SOURCE_RELEASE_VOLUME', ''),
            source_credential_volume=os.environ.get('SOURCE_CREDENTIAL_VOLUME', ''),
            project_id_start=int(os.environ.get('PROJECT_ID_START', '10000')),
            project_id_end=int(os.environ.get('PROJECT_ID_END', '999999')),
            inode_limit=int(os.environ.get('INSTANCE_INODE_LIMIT', '0')),
            docker_timeout=int(os.environ.get('DOCKER_TIMEOUT', '30')),
            codex_broker_url=os.environ.get('CODEX_BROKER_URL', ''),
        )
