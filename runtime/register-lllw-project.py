#!/usr/bin/env python3
import base64
import json
import os
import sys
import time
from pathlib import Path

path = Path.home() / "src" / "lllw"
config_dir = Path.home() / ".config" / "openchamber"
settings_path = config_dir / "settings.json"
project_id = "path_" + base64.urlsafe_b64encode(str(path).encode("utf-8")).decode("ascii").rstrip("=")

if not path.is_dir():
    print(f"lllw project: directory is missing: {path}", file=sys.stderr)
    raise SystemExit(1)

settings = {}
if settings_path.exists():
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"lllw project: cannot read {settings_path}: {error}", file=sys.stderr)
        raise SystemExit(1)
    if not isinstance(settings, dict):
        print(f"lllw project: {settings_path} is not an object", file=sys.stderr)
        raise SystemExit(1)

projects = settings.get("projects")
if not isinstance(projects, list):
    projects = []

if any(isinstance(project, dict) and project.get("path") == str(path) for project in projects):
    print("lllw project: already registered", file=sys.stderr)
    raise SystemExit(0)

now = int(time.time() * 1000)
fresh = len(projects) == 0
projects.append({
    "id": project_id,
    "path": str(path),
    "label": "lllw",
    "addedAt": now,
    "lastOpenedAt": now,
})
settings["projects"] = projects
if fresh:
    settings["activeProjectId"] = project_id
    settings["lastDirectory"] = str(path)

config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
temporary = config_dir / f"settings.json.tmp-{os.getpid()}-{now}"
descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
try:
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(settings, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, settings_path)
    os.chmod(settings_path, 0o600)
finally:
    if temporary.exists():
        temporary.unlink()

print("lllw project: registered", file=sys.stderr)
