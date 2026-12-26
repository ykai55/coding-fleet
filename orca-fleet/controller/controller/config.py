import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    token: str = ""
    data_root: str = "/srv/orca-fleet"
    image: str = "orca-fleet-runtime:1.4.322"
    gateway_container: str = "orca-fleet-gateway"
    controller_container: str = "orca-fleet-controller"
    quota_mode: str = "development"
    docker_timeout: int = 30
    backend_port: int = 6778
    pair_port: int = 6791

    @classmethod
    def from_env(cls):
        env_names = {
            "token": "CONTROLLER_TOKEN",
            "data_root": "DATA_ROOT",
            "image": "INSTANCE_IMAGE",
            "gateway_container": "GATEWAY_CONTAINER",
            "controller_container": "CONTROLLER_CONTAINER",
            "quota_mode": "QUOTA_MODE",
            "docker_timeout": "DOCKER_TIMEOUT",
            "backend_port": "BACKEND_PORT",
            "pair_port": "PAIR_PORT",
        }
        values = {}
        for name, field in cls.__dataclass_fields__.items():
            env = env_names.get(name, name.upper())
            if env in os.environ:
                values[name] = int(os.environ[env]) if isinstance(field.default, int) else os.environ[env]
        return cls(**values)

    def __post_init__(self):
        if not self.token:
            raise ValueError("CONTROLLER_TOKEN is required")
        root = Path(self.data_root)
        if not root.is_absolute() or any(part in {"", ".", ".."} for part in root.parts[1:]):
            raise ValueError("DATA_ROOT must be a clean absolute path")
        if self.quota_mode != "development":
            raise ValueError("Only QUOTA_MODE=development is supported by this runtime build")
        if not (1 <= self.docker_timeout <= 120):
            raise ValueError("DOCKER_TIMEOUT must be between 1 and 120 seconds")
        if not self.image or not self.gateway_container or not self.controller_container:
            raise ValueError("INSTANCE_IMAGE, GATEWAY_CONTAINER and CONTROLLER_CONTAINER are required")
        if not (0 < self.backend_port < 65536 and 0 < self.pair_port < 65536):
            raise ValueError("Backend and pair ports must be valid TCP ports")
        self.data_root = root
