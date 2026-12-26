import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

ID = re.compile(r"[0-9a-f]{32}\Z")


@dataclass
class Settings:
    database: str = "/data/platform.sqlite"
    platform_origin: str = "http://localhost:8080"
    controller_url: str = "http://controller:8090"
    controller_token: str = ""
    admin_username: str = "admin"
    admin_password: str = ""
    session_seconds: int = 43200
    upload_bytes: int = 64 * 1024 * 1024
    json_bytes: int = 2 * 1024 * 1024
    max_proxy_connections: int = 128
    backend_port: int = 3000
    codex_broker_url: str = ''
    model_proxy_host: str = 'coding-fleet-gateway:8080'

    @classmethod
    def from_env(cls):
        return cls(**{name: (int(os.environ[env]) if isinstance(field.default, int) else os.environ[env])
                     for name, field in cls.__dataclass_fields__.items()
                     if (env := {"database": "DATABASE_PATH"}.get(name, name.upper())) in os.environ})

    def __post_init__(self):
        origin = urlsplit(self.platform_origin)
        if (origin.scheme not in {"http", "https"} or not origin.hostname or origin.username
                or origin.password or origin.path or origin.query or origin.fragment
                or origin.netloc != origin.netloc.lower() or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]+)?", origin.netloc)):
            raise ValueError("PLATFORM_ORIGIN must be a canonical HTTP(S) origin without a trailing slash")
        if min(self.session_seconds, self.upload_bytes, self.json_bytes, self.max_proxy_connections, self.backend_port) <= 0:
            raise ValueError("Limits must be positive")
        self.scheme = origin.scheme
        self.authority = origin.netloc
        self.secure = origin.scheme == "https"
        self.cookie = "__Host-platform_session" if self.secure else "platform_session"
        self.login_cookie = "__Host-platform_login" if self.secure else "platform_login"

    def route_host(self, host):
        if host != self.authority:
            raise ValueError("Unknown host")
        return None
