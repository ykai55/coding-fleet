import fcntl
import json
import os
import secrets
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException


def atomic_write(path: Path, data: bytes, mode=0o600, uid=None, gid=None):
    fd, name = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), mode)
            if uid is not None or gid is not None:
                os.fchown(stream.fileno(), -1 if uid is None else uid, -1 if gid is None else gid)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class State:
    def __init__(self, settings):
        self.root = settings.data_root
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.resolve() != self.root:
            raise ValueError('DATA_ROOT must not contain symlinks')
        for name in ('users', 'releases', 'controller', 'credentials'):
            path = self.root / name
            if path.is_symlink():
                raise ValueError('Managed directories must not be symlinks')
            path.mkdir(exist_ok=True, mode=0o700 if name == 'controller' else (0o750 if name == 'credentials' else 0o755))
            if name == 'credentials':
                os.chmod(path, 0o750)
                os.chown(path, 0, 1000)
        self.file = self.root / 'controller/state.json'
        self.process_lock = open(self.root / 'controller/lock', 'a')
        try:
            fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.process_lock.close()
            raise ValueError('Only one controller process may own DATA_ROOT') from None
        self.lock = threading.RLock()
        self.instance_locks = {}
        if self.file.exists():
            self.data = json.loads(self.file.read_text())
            if self.data['quota_mode'] != settings.quota_mode or self.data['release_volume'] != settings.source_release_volume:
                raise ValueError('Storage mode changed; explicit offline migration required')
        else:
            self.data = {'owner': secrets.token_hex(16), 'next_project_id': settings.project_id_start,
                         'quota_mode': settings.quota_mode, 'release_volume': settings.source_release_volume,
                         'instances': {}}
            self.save()

    def save(self):
        atomic_write(self.file, json.dumps(self.data, allow_nan=False).encode())

    @contextmanager
    def instance_lock(self, instance_id):
        with self.lock:
            lock = self.instance_locks.setdefault(instance_id, threading.RLock())
        if not lock.acquire(timeout=30):
            raise HTTPException(409, 'Instance is busy; retry after the current operation completes')
        try:
            yield
        finally:
            lock.release()

    def close(self):
        self.process_lock.close()
