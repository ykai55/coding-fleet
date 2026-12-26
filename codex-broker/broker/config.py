import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    token: str
    database: str = '/data/codex.sqlite'
    issuer: str = 'https://auth.openai.com'
    upstream: str = 'https://chatgpt.com/backend-api/codex'
    client_id: str = 'app_EMoamEEZ73f0CkXaXp7hrann'
    client_version: str = '0.163.0'
    request_bytes: int = 32 * 1024 * 1024
    concurrent_requests: int = 4

    def __post_init__(self):
        if not self.token or self.token.strip() != self.token:
            raise ValueError('Internal authentication token is required')

    @classmethod
    def from_env(cls):
        return cls(token=os.environ.get('CONTROLLER_TOKEN', ''),
                   database=os.environ.get('CODEX_DATABASE', '/data/codex.sqlite'))
