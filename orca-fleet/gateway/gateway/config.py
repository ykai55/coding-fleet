import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

ID = re.compile(r"[0-9a-f]{32}\Z")
USERNAME = re.compile(r"[a-z0-9][a-z0-9-]{2,31}\Z")
HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?(?::[0-9]{1,5})?\Z")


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
    backend_port: int = 6778
    pair_port: int = 6791
    session_cookie_domain: str = ""

    @classmethod
    def from_env(cls):
        env_names = {
            "database": "DATABASE_PATH",
            "platform_origin": "PLATFORM_ORIGIN",
            "controller_url": "CONTROLLER_URL",
            "controller_token": "CONTROLLER_TOKEN",
            "admin_username": "ADMIN_USERNAME",
            "admin_password": "ADMIN_PASSWORD",
            "session_seconds": "SESSION_SECONDS",
            "upload_bytes": "UPLOAD_BYTES",
            "json_bytes": "JSON_BYTES",
            "max_proxy_connections": "MAX_PROXY_CONNECTIONS",
            "backend_port": "BACKEND_PORT",
            "pair_port": "PAIR_PORT",
            "session_cookie_domain": "SESSION_COOKIE_DOMAIN",
        }
        values = {}
        for name, field in cls.__dataclass_fields__.items():
            env = env_names.get(name, name.upper())
            if env in os.environ:
                values[name] = int(os.environ[env]) if isinstance(field.default, int) else os.environ[env]
        return cls(**values)

    def __post_init__(self):
        origin = urlsplit(self.platform_origin)
        if (
            origin.scheme not in {"http", "https"}
            or not origin.hostname
            or origin.username
            or origin.password
            or origin.path
            or origin.query
            or origin.fragment
            or origin.netloc != origin.netloc.lower()
            or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]+)?", origin.netloc)
        ):
            raise ValueError("PLATFORM_ORIGIN must be a canonical HTTP(S) origin without a trailing slash")
        if min(
            self.session_seconds,
            self.upload_bytes,
            self.json_bytes,
            self.max_proxy_connections,
            self.backend_port,
            self.pair_port,
        ) <= 0:
            raise ValueError("Limits must be positive")
        self.scheme = origin.scheme
        self.authority = origin.netloc
        self.hostname = origin.hostname
        self.port = origin.port
        self.secure = origin.scheme == "https"
        self.platform_origin = f"{self.scheme}://{self.authority}"
        self.session_cookie_domain = (self.session_cookie_domain or "").strip().lower()
        if self.session_cookie_domain:
            value = self.session_cookie_domain.lstrip(".")
            if not value or not (self.hostname == value or self.hostname.endswith("." + value)):
                raise ValueError("SESSION_COOKIE_DOMAIN must be the platform domain or a parent domain")
            if self.session_cookie_domain.startswith("."):
                pass
            else:
                self.session_cookie_domain = "." + self.session_cookie_domain
        host_cookie_safe = self.secure and not self.session_cookie_domain
        self.cookie = "__Host-orca_session" if host_cookie_safe else "orca_session"
        self.login_cookie = "__Host-orca_login" if host_cookie_safe else "orca_login"

    def route_host(self, host):
        if not isinstance(host, str):
            raise ValueError("Invalid host")
        host = host.strip().lower()
        if not HOST.fullmatch(host) or not host or "/" in host or "@" in host:
            raise ValueError("Unknown host")
        parsed = urlsplit("//" + host)
        try:
            port = parsed.port
        except ValueError:
            raise ValueError("Unknown host") from None
        if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            raise ValueError("Unknown host")
        if port != self.port:
            raise ValueError("Unknown host")
        name = parsed.hostname or ""
        if name == self.hostname:
            return "platform", None, self.authority
        suffix = "." + self.hostname
        if name.endswith(suffix):
            label = name[: -len(suffix)]
            if USERNAME.fullmatch(label):
                return "user", label, self.user_authority(label)
        raise ValueError("Unknown host")

    def user_authority(self, username):
        return f"{username}.{self.hostname}" + (f":{self.port}" if self.port else "")

    def user_origin(self, username):
        return f"{self.scheme}://{self.user_authority(username)}"

    def user_url(self, username, path="/"):
        return self.user_origin(username) + path
