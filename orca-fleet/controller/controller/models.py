import json
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

INSTANCE_ID = re.compile(r"[0-9a-f]{32}\Z")
ENV_KEY = re.compile(r"[A-Z_][A-Z0-9_]{0,127}\Z")
PAIRING_ADDRESS = re.compile(r"https?://[a-z0-9](?:[a-z0-9.-]{0,252}[a-z0-9])?(?::[0-9]{1,5})?\Z")
RESERVED_ENV_PREFIXES = ("ORCA_", "FLEET_", "PLATFORM_", "CONTROLLER_", "XDG_")
RESERVED_ENV_KEYS = {
    "HOME", "USER", "LOGNAME", "SHELL", "PATH", "PORT", "HOST", "TMPDIR", "LANG", "LC_ALL",
    "NODE_OPTIONS", "LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH", "SSL_CERT_FILE", "SSL_CERT_DIR",
}


class InstanceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cpu: float = Field(ge=0.1, le=128)
    memory_mb: int = Field(ge=128, le=1048576)
    disk_gb: int = Field(ge=1, le=1048576)
    pairing_address: str
    env: dict[str, str] | None = None

    @field_validator("cpu", mode="before")
    @classmethod
    def reject_bool_cpu(cls, value):
        if isinstance(value, bool):
            raise ValueError("cpu must be a number")
        return value

    @field_validator("pairing_address")
    @classmethod
    def validate_pairing_address(cls, value):
        if not isinstance(value, str) or len(value) > 300 or not PAIRING_ADDRESS.fullmatch(value):
            raise ValueError("pairing_address must be an http(s) origin without a path")
        return value

    @field_validator("env")
    @classmethod
    def validate_env(cls, value):
        if value is None:
            return None
        if not isinstance(value, dict) or len(value) > 128:
            raise ValueError("env must be an object with at most 128 entries")
        if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > 65536:
            raise ValueError("env exceeds 64 KiB")
        for key, item in value.items():
            if (not isinstance(key, str) or not ENV_KEY.fullmatch(key) or not isinstance(item, str)
                    or len(item.encode("utf-8")) > 8192 or "\x00" in item
                    or key in RESERVED_ENV_KEYS or key.startswith(RESERVED_ENV_PREFIXES)):
                raise ValueError("invalid or reserved environment variable")
        return value
