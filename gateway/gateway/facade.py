import base64
import binascii
import io
import json
import re
import unicodedata
import zipfile
from pathlib import PurePosixPath

from fastapi import HTTPException


MIB = 1024 * 1024
BULK_BYTES = 32 * MIB
RELEASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
PROVIDER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")


def field_error(field, message):
    raise HTTPException(422, [{"loc": ["body", field], "msg": message, "type": "value_error"}])


def _file_bytes(field, value):
    if isinstance(value, str):
        return value.encode("utf-8")
    if not isinstance(value, dict) or set(value) != {"base64", "mode"}:
        field_error(field, "文件须为文本或包含 base64 和 mode 的对象")
    if value.get("mode") not in {420, 493} or not isinstance(value.get("base64"), str):
        field_error(field, "文件 mode 仅支持 420 或 493，base64 须为字符串")
    try:
        decoded = base64.b64decode(value["base64"], validate=True)
    except (ValueError, binascii.Error):
        field_error(field, "文件 base64 编码无效")
    if base64.b64encode(decoded).decode() != value["base64"]:
        field_error(field, "文件 base64 编码须为规范格式")
    return decoded


def _safe_path(field, value, require_normalized=True):
    if not isinstance(value, str):
        field_error(field, "文件路径须为字符串")
    normalized = unicodedata.normalize("NFC", value)
    parts = normalized.split("/")
    if (not normalized or (require_normalized and normalized != value) or len(normalized.encode()) > 1024
            or PurePosixPath(normalized).is_absolute() or "\\" in normalized
            or any(part in {"", ".", ".."} for part in parts)
            or any(ord(char) < 32 or ord(char) == 127 for char in normalized)):
        field_error(field, "文件路径无效，不能包含绝对路径、反向斜线或路径穿越")
    return normalized


def _validate_files(field, files, release=False):
    if not isinstance(files, dict) or not files or len(files) > 512:
        field_error(field, "文件集合须为非空对象且最多包含 512 个文件")
    normalized, total = set(), 0
    for path, value in files.items():
        path = _safe_path(field, path)
        if path in normalized:
            field_error(field, "存在重复的规范化文件路径")
        normalized.add(path)
        size = len(_file_bytes(field, value))
        if size > 4 * MIB:
            field_error(field, "单个文件不能超过 4 MiB")
        total += size
    for path in normalized:
        parts = path.split("/")
        if any("/".join(parts[:index]) in normalized for index in range(1, len(parts))):
            field_error(field, "文件路径与目录发生冲突")
    if total > 16 * MIB:
        field_error(field, "单个技能解码后不能超过 16 MiB")
    if release:
        if "SKILL.md" not in normalized or any(path != "SKILL.md" and path.endswith("/SKILL.md") for path in normalized):
            field_error(field, "技能须在根目录包含唯一的 SKILL.md")
        try:
            _file_bytes(field, files["SKILL.md"]).decode("utf-8")
        except UnicodeDecodeError:
            field_error(field, "SKILL.md 须为 UTF-8 文本")
    return total


def release_payload(data, allow_draft=False):
    if set(data) != {"id", "config", "rules", "skills"}:
        field_error("release", "公共版本仅支持 id、config、rules 和 skills")
    release_id = data.get("id")
    if (not isinstance(release_id, str) or not RELEASE_ID.fullmatch(release_id)
            or release_id == "current" or (release_id == "draft" and not allow_draft)):
        field_error("id", "版本名称无效")
    if not isinstance(data.get("config"), dict):
        field_error("config", "config 须为 JSON 对象")
    pending = [(data, 0)]
    for field, settings in [("provider", "options"), ("providers", "settings")]:
        providers = data["config"].get(field)
        if not isinstance(providers, dict):
            continue
        for provider in providers.values():
            if not isinstance(provider, dict) or not isinstance(provider.get(settings), dict):
                continue
            options = provider[settings]
            if "apiKey" not in options:
                continue
            value = options["apiKey"]
            if not isinstance(value, str) or not re.fullmatch(r"\{(?:env|file):[^{}]+\}", value):
                field_error("config", "Provider API 凭据须使用 {env:NAME}、{file:path} 引用或平台凭据管理器")
    while pending:
        value, depth = pending.pop()
        if depth > 32:
            field_error("release", "公共版本嵌套不能超过 32 层")
        if isinstance(value, dict):
            if {"__proto__", "constructor", "prototype"}.intersection(value):
                field_error("release", "公共版本包含不安全的对象字段")
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
    rules, skills = data.get("rules"), data.get("skills")
    if not isinstance(rules, dict) or len(rules) > 256:
        field_error("rules", "rules 须为对象且最多包含 256 项")
    for name, body in rules.items():
        if not isinstance(name, str) or not RELEASE_ID.fullmatch(name) or not isinstance(body, str) or "\x00" in body or len(body.encode()) > 256 * 1024:
            field_error("rules", "规则名称或内容无效，单项不能超过 256 KiB")
    if not isinstance(skills, dict) or len(skills) > 128:
        field_error("skills", "skills 须为对象且最多包含 128 项")
    decoded = 0
    for name, files in skills.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or len(name) > 64:
            field_error("skills", "技能名称无效")
        decoded += _validate_files("skills", files, release=True)
    if decoded > 24 * MIB:
        field_error("skills", "全部技能解码后不能超过 24 MiB")
    try:
        encoded = json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, UnicodeError, RecursionError):
        field_error("release", "公共版本 JSON 无效")
    if len(encoded) > BULK_BYTES:
        field_error("release", "公共版本不能超过 32 MiB")
    return data


def draft_payload(data):
    if set(data) != {"revision", "release"}:
        field_error("draft", "草稿仅支持 revision 和 release")
    if isinstance(data.get("revision"), bool) or not isinstance(data.get("revision"), int) or data["revision"] < 0:
        field_error("revision", "revision 须为非负整数")
    if not isinstance(data.get("release"), dict):
        field_error("release", "release 须为 JSON 对象")
    release_payload(data["release"], allow_draft=True)
    return data


def draft_publish_payload(data):
    if set(data) - {"revision", "id", "activate"} or not {"revision", "id"}.issubset(data):
        field_error("publish", "草稿发布仅支持 revision、id 和可选 activate")
    revision = data.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        field_error("revision", "revision 须为非负整数")
    release_id = data.get("id")
    if (not isinstance(release_id, str) or not RELEASE_ID.fullmatch(release_id)
            or release_id in {"current", "draft"}):
        field_error("id", "发布版本名称无效")
    activate = data.get("activate", False)
    if not isinstance(activate, bool):
        field_error("activate", "activate 须为布尔值")
    return {"revision": revision, "id": release_id, "activate": activate}


def draft_publish_result(value, expected_id):
    if not isinstance(value, dict) or value.get("id") != expected_id:
        raise HTTPException(502, "实例控制服务返回无效发布结果")
    result = {"id": expected_id}
    if "current" in value:
        current = value["current"]
        if not isinstance(current, str) or not RELEASE_ID.fullmatch(current):
            raise HTTPException(502, "实例控制服务返回无效发布结果")
        result["current"] = current
    return result


def skill_import_payload(data):
    if data.get("format") == "zip" and set(data) == {"format", "data"} and isinstance(data.get("data"), str):
        try:
            archive = base64.b64decode(data["data"], validate=True)
        except (ValueError, binascii.Error):
            field_error("data", "ZIP base64 编码无效")
        if len(archive) > 16 * MIB or base64.b64encode(archive).decode() != data["data"]:
            field_error("data", "ZIP 编码须为规范格式且压缩包不能超过 16 MiB")
        try:
            with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
                files, directories, total = {}, set(), 0
                for info in zipped.infolist():
                    path = info.filename.rstrip("/") if info.is_dir() else info.filename
                    normalized = _safe_path("data", path, require_normalized=False)
                    kind = (info.external_attr >> 16) & 0o170000
                    if info.is_dir():
                        if kind not in {0, 0o040000}:
                            field_error("data", "ZIP 不能包含伪装成目录的特殊文件")
                        directories.add(normalized)
                        continue
                    if info.flag_bits & 1:
                        field_error("data", "ZIP 不能包含加密文件")
                    if kind not in {0, 0o100000}:
                        field_error("data", "ZIP 不能包含符号链接或特殊设备")
                    if normalized in files:
                        field_error("data", "ZIP 存在重复文件路径")
                    if info.file_size > 4 * MIB:
                        field_error("data", "ZIP 单个文件不能超过 4 MiB")
                    size = 0
                    with zipped.open(info) as source:
                        while chunk := source.read(65536):
                            size += len(chunk)
                            if size > 4 * MIB or total + size > 16 * MIB:
                                field_error("data", "ZIP 文件或解码后总大小超过限制")
                    total += size
                    files[normalized] = ""
                if len(files) > 512 or total > 16 * MIB:
                    field_error("data", "ZIP 最多 512 个文件，解码后不能超过 16 MiB")
                if directories.intersection(files):
                    field_error("data", "ZIP 文件路径与目录发生冲突")
                _validate_import_layout("data", set(files))
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            field_error("data", "ZIP 文件无效或使用了不支持的压缩方式")
        return data
    if data.get("format") == "directory" and set(data) == {"format", "files"}:
        files = data.get("files")
        if not isinstance(files, dict):
            field_error("files", "files 须为 JSON 对象")
        normalized = {}
        for path, value in files.items():
            path = _safe_path("files", path, require_normalized=False)
            if path in normalized:
                field_error("files", "存在重复的规范化文件路径")
            normalized[path] = value
        data["files"] = normalized
        _validate_files("files", normalized)
        _validate_import_layout("files", set(normalized))
        return data
    field_error("format", "导入须使用 zip/data 或 directory/files 的唯一组合")


def _validate_import_layout(field, paths):
    for path in paths:
        parts = path.split("/")
        if any("/".join(parts[:index]) in paths for index in range(1, len(parts))):
            field_error(field, "文件路径与目录发生冲突")
    definitions = [path for path in paths if path == "SKILL.md" or path.endswith("/SKILL.md")]
    if len(definitions) != 1:
        field_error(field, "导入内容须包含且仅包含一个 SKILL.md")
    definition = definitions[0]
    if definition != "SKILL.md":
        root = definition.removesuffix("/SKILL.md") + "/"
        if any(not path.startswith(root) for path in paths):
            field_error(field, "包装目录外不能包含其他文件")


def credential_payload(data):
    if set(data) != {"key"} or not isinstance(data.get("key"), str):
        field_error("key", "凭据请求仅支持字符串 key")
    if not data["key"].strip() or "\x00" in data["key"] or len(data["key"]) > 65536:
        field_error("key", "API key 须非空、不含 NUL 且不超过 65536 个字符")
    return data


def provider_id(value):
    if not PROVIDER_ID.fullmatch(value):
        raise HTTPException(422, "provider 名称无效")
    return value


def credential_metadata(value, configured=True):
    if (not isinstance(value, dict) or not isinstance(value.get("provider"), str)
            or not PROVIDER_ID.fullmatch(value["provider"])):
        raise HTTPException(502, "实例控制服务返回无效凭据元数据")
    result = {"provider": value["provider"], "configured": bool(configured)}
    if configured:
        if value.get("configured") is not True or not isinstance(value.get("updated_at"), (int, float, str)):
            raise HTTPException(502, "实例控制服务返回无效凭据元数据")
        result["configured"] = True
        result["updated_at"] = value["updated_at"]
    return result


def skill_import_result(value):
    if (not isinstance(value, dict) or set(value) != {"name", "files", "file_count", "total_bytes"}
            or not isinstance(value.get("name"), str)
            or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value["name"])
            or len(value["name"]) > 64 or type(value.get("file_count")) is not int
            or type(value.get("total_bytes")) is not int):
        raise HTTPException(502, "实例控制服务返回无效技能")
    try:
        total = _validate_files("files", value.get("files"), release=True)
    except HTTPException:
        raise HTTPException(502, "实例控制服务返回无效技能") from None
    if value["file_count"] != len(value["files"]) or value["total_bytes"] != total:
        raise HTTPException(502, "实例控制服务返回无效技能")
    return value
