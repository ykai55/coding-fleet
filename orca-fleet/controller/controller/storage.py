import fcntl
import json
import os
import secrets
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException


def atomic_write(path: Path, data: bytes, mode=0o600):
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class State:
    def __init__(self, settings):
        self.root = settings.data_root
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.resolve() != self.root:
            raise ValueError("DATA_ROOT must not contain symlinks")
        self.controller_dir = self.root / "controller"
        if self.controller_dir.is_symlink():
            raise ValueError("Managed directory must not be a symlink")
        self.controller_dir.mkdir(exist_ok=True, mode=0o700)
        os.chmod(self.controller_dir, 0o700)
        self.file = self.controller_dir / "state.json"
        self.process_lock = open(self.controller_dir / "lock", "a")
        try:
            fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.process_lock.close()
            raise ValueError("Only one controller process may own DATA_ROOT") from None
        self.lock = threading.RLock()
        self.instance_locks = {}
        if self.file.exists():
            self.data = json.loads(self.file.read_text())
            if self.data.get("quota_mode") != settings.quota_mode:
                raise ValueError("Storage mode changed; explicit offline migration required")
            self.data.setdefault("instances", {})
        else:
            self.data = {"owner": secrets.token_hex(16), "quota_mode": settings.quota_mode, "instances": {}}
            self.save()

    def save(self):
        atomic_write(self.file, json.dumps(self.data, allow_nan=False).encode())

    @contextmanager
    def instance_lock(self, instance_id):
        with self.lock:
            lock = self.instance_locks.setdefault(instance_id, threading.RLock())
        if not lock.acquire(timeout=30):
            raise HTTPException(409, "Instance is busy; retry after the current operation completes")
        try:
            yield
        finally:
            lock.release()

    def close(self):
        self.process_lock.close()
