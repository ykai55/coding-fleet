import base64
import binascii
import json
import re
import unicodedata
from pathlib import PurePosixPath
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

INSTANCE_ID = r'^[0-9a-f]{32}$'
RELEASE_ID = r'^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$'
PROVIDER_ID = r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$'
MIB = 1024 * 1024
RESERVED = {
    'HOME', 'USER', 'LOGNAME', 'PATH', 'SHELL', 'PORT', 'HOST', 'CONFIG_DIR', 'TMPDIR',
    'NODE_OPTIONS', 'BUN_OPTIONS', 'LD_PRELOAD', 'LD_LIBRARY_PATH',
    'OPENCODE_CONFIG', 'OPENCODE_CONFIG_CONTENT', 'OPENCODE_CONFIG_DIR',
    'OPENCODE_SERVER_PASSWORD', 'OPENCODE_SERVER_USERNAME', 'OPENCODE_PORT',
    'OPENCODE_HOST', 'OPENCODE_BIN_PATH', 'OPENCODE_DISABLE_DEFAULT_PLUGINS',
    'OPENCODE_DISABLE_AUTOUPDATE',
}


class InstanceSpec(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cpu: float = Field(default=2, ge=0.1, le=128, allow_inf_nan=False)
    memory_mb: int = Field(default=2048, ge=128, le=1048576, strict=True)
    disk_gb: int = Field(default=20, ge=1, le=1048576, strict=True)
    env: dict[str, str] = Field(default_factory=dict)

    @field_validator('env')
    @classmethod
    def valid_env(cls, env):
        if len(env) > 128 or len(json.dumps(env).encode()) > 65536:
            raise ValueError('Environment exceeds 128 keys or 64 KiB')
        for key, value in env.items():
            if not re.fullmatch(r'[A-Z_][A-Z0-9_]{0,127}', key):
                raise ValueError('Invalid environment key')
            if key in RESERVED or key.startswith(('OPENCHAMBER_', 'CODING_FLEET_', 'PLATFORM_', 'CONTROLLER_', 'XDG_')):
                raise ValueError('Reserved framework environment key')
            if '\x00' in value or len(value.encode()) > 8192:
                raise ValueError('Environment value exceeds 8 KiB or contains NUL')
        return env


class BinaryFile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    base64: str
    mode: Literal[420, 493]

    @field_validator('base64')
    @classmethod
    def strict_base64(cls, value):
        try:
            decoded = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError('Invalid base64') from None
        if base64.b64encode(decoded).decode() != value:
            raise ValueError('Base64 must be canonical')
        return value


FileValue = str | BinaryFile


def file_bytes(value):
    return value.encode() if isinstance(value, str) else base64.b64decode(value.base64, validate=True)


def normalized_skill_path(value):
    normalized = unicodedata.normalize('NFC', value)
    parts = normalized.split('/')
    if (not normalized or len(normalized.encode()) > 1024 or PurePosixPath(normalized).is_absolute()
            or re.match(r'^[A-Za-z]:/', normalized) or '\\' in normalized
            or any(part in {'', '.', '..'} for part in parts)
            or any(ord(char) < 32 or ord(char) == 127 for char in normalized)):
        raise ValueError('Invalid skill path')
    return normalized


def skill_metadata(name, files):
    raw = file_bytes(files['SKILL.md'])
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError('SKILL.md must be UTF-8 text') from None
    match = re.match(r'\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)', text, re.S)
    if not match:
        raise ValueError('SKILL.md requires YAML frontmatter')
    try:
        tokens = list(yaml.scan(match[1]))
        if any(isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken)) for token in tokens):
            raise ValueError('YAML aliases and anchors are not supported')
        node = yaml.compose(match[1])
        if isinstance(node, yaml.MappingNode):
            keys = [key.value for key, value in node.value]
            if len(set(keys)) != len(keys):
                raise ValueError('Duplicate frontmatter keys')
        meta = yaml.safe_load(match[1])
    except yaml.YAMLError:
        raise ValueError('Invalid skill frontmatter') from None
    if not isinstance(meta, dict) or (name is not None and meta.get('name') != name):
        raise ValueError('Skill frontmatter name must match skill key')
    if 'description' in meta and not isinstance(meta['description'], str):
        raise ValueError('Skill description must be text')
    return meta


def validate_skill(name, files, maximum_files=512):
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) or len(name) > 64:
        raise ValueError('Invalid skill name')
    if 'SKILL.md' not in files or len(files) > maximum_files:
        raise ValueError(f'Skill requires SKILL.md; maximum {maximum_files} files')
    normalized = set()
    total = 0
    for file, value in files.items():
        path = normalized_skill_path(file)
        if path != file or path in normalized:
            raise ValueError('Duplicate or non-normalized skill path')
        normalized.add(path)
        parts = path.split('/')
        if any('/'.join(parts[:i]) in files for i in range(1, len(parts))):
            raise ValueError('Skill file/directory conflict')
        if path != 'SKILL.md' and parts[-1] == 'SKILL.md':
            raise ValueError('Nested skill definitions are not supported')
        size = len(file_bytes(value))
        if size > 4 * MIB:
            raise ValueError('Skill file exceeds 4 MiB')
        total += size
    if total > 16 * MIB:
        raise ValueError('Skill exceeds 16 MiB')
    skill_metadata(name, files)
    return total


class ReleaseSpec(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=RELEASE_ID)
    config: dict = Field(default_factory=dict)
    rules: dict[str, str] = Field(default_factory=dict)
    skills: dict[str, dict[str, FileValue]] = Field(default_factory=dict)

    @model_validator(mode='after')
    def validate_release(self):
        pending = [(self.model_dump(), 0)]
        while pending:
            value, depth = pending.pop()
            if depth > 32:
                raise ValueError('Release nesting exceeds 32 levels')
            if isinstance(value, dict):
                if {'__proto__', 'constructor', 'prototype'}.intersection(value):
                    raise ValueError('Unsafe object key')
                pending.extend((item, depth + 1) for item in value.values())
            elif isinstance(value, list):
                pending.extend((item, depth + 1) for item in value)
        if self.id == 'current':
            raise ValueError('Reserved release ID')
        if len(json.dumps(self.model_dump(), allow_nan=False).encode()) > 32 * MIB:
            raise ValueError('Release exceeds 32 MiB')
        if len(self.rules) > 256 or len(self.skills) > 128:
            raise ValueError('Too many rules or skills')
        for key, body in self.rules.items():
            if not re.fullmatch(RELEASE_ID, key) or len(body.encode()) > 262144 or '\x00' in body:
                raise ValueError('Invalid rule ID or body')
        decoded = sum(validate_skill(name, files) for name, files in self.skills.items())
        if decoded > 24 * MIB:
            raise ValueError('Decoded skills exceed 24 MiB')
        return self


class DraftPut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=0, strict=True)
    release: ReleaseSpec


class DraftPublish(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=0, strict=True)
    id: str = Field(pattern=RELEASE_ID)
    activate: bool = False

    @field_validator('id')
    @classmethod
    def published_id(cls, value):
        if value in {'current', 'draft'}:
            raise ValueError('Published releases require a unique non-draft ID')
        return value


class CredentialPut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str = Field(min_length=1, max_length=65536)

    @field_validator('key')
    @classmethod
    def valid_key(cls, value):
        if not value.strip() or '\x00' in value:
            raise ValueError('Credential key must be nonempty')
        return value


class SkillImport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    format: Literal['zip', 'directory']
    data: str | None = None
    files: dict[str, FileValue] | None = None

    @model_validator(mode='after')
    def matching_body(self):
        if self.format == 'zip' and (self.data is None or self.files is not None):
            raise ValueError('ZIP import requires only data')
        if self.format == 'directory' and (self.files is None or self.data is not None):
            raise ValueError('Directory import requires only files')
        return self
