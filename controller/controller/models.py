import json
import re
from pathlib import PurePosixPath

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

INSTANCE_ID = r'^[0-9a-f]{32}$'
RELEASE_ID = r'^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$'
RESERVED = {
    'HOME', 'USER', 'LOGNAME', 'PATH', 'SHELL', 'PORT', 'HOST', 'CONFIG_DIR',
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


class ReleaseSpec(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=RELEASE_ID)
    config: dict = Field(default_factory=dict)
    rules: dict[str, str] = Field(default_factory=dict)
    skills: dict[str, dict[str, str]] = Field(default_factory=dict)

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
        if len(json.dumps(self.model_dump(), allow_nan=False).encode()) > 2 * 1024 * 1024:
            raise ValueError('Release exceeds 2 MiB')
        if len(self.rules) > 256 or len(self.skills) > 128:
            raise ValueError('Too many rules or skills')
        for key, body in self.rules.items():
            if not re.fullmatch(RELEASE_ID, key) or len(body.encode()) > 262144 or '\x00' in body:
                raise ValueError('Invalid rule ID or body')
        for name, files in self.skills.items():
            if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) or len(name) > 64:
                raise ValueError('Invalid skill name')
            if 'SKILL.md' not in files or len(files) > 128:
                raise ValueError('Skill requires SKILL.md; maximum 128 files')
            for path, body in files.items():
                parts = path.split('/')
                if (len(path) > 240 or PurePosixPath(path).is_absolute()
                        or any(p in {'', '.', '..'} for p in parts)
                        or not re.fullmatch(r'[A-Za-z0-9_./-]+', path)
                        or len(body.encode()) > 262144 or '\x00' in body):
                    raise ValueError('Invalid skill path or body')
                if any('/'.join(parts[:i]) in files for i in range(1, len(parts))):
                    raise ValueError('Skill file/directory conflict')
                if path != 'SKILL.md' and parts[-1] == 'SKILL.md':
                    raise ValueError('Nested skill definitions are not supported')
            text = files['SKILL.md']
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
            if not isinstance(meta, dict) or meta.get('name') != name:
                raise ValueError('Skill frontmatter name must match skill key')
            if 'description' in meta and not isinstance(meta['description'], str):
                raise ValueError('Skill description must be text')
        return self
