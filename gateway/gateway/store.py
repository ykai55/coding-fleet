import hashlib
import os
import re
import secrets
import sqlite3
import time
import uuid
from pathlib import Path

from argon2 import PasswordHasher

PASSWORDS = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Store:
    """Single-process SQLite authority; all DB calls run on the event-loop thread."""

    def __init__(self, settings):
        os.umask(0o077)
        Path(settings.database).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(settings.database, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS users (
              id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
              admin INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0,
              created_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
              hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
              csrf TEXT NOT NULL, host TEXT NOT NULL, expires REAL NOT NULL,
              family TEXT, parent_hash TEXT);
            CREATE INDEX IF NOT EXISTS session_user ON sessions(user_id);
            CREATE TABLE IF NOT EXISTS challenges (hash TEXT PRIMARY KEY, host TEXT, expires REAL);
            CREATE TABLE IF NOT EXISTS attempts (key TEXT PRIMARY KEY, count INTEGER, expires REAL);
        """)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(sessions)")}
        if "family" not in columns:
            self.db.execute("ALTER TABLE sessions ADD COLUMN family TEXT")
        if "parent_hash" not in columns:
            self.db.execute("ALTER TABLE sessions ADD COLUMN parent_hash TEXT")
        self.db.execute("UPDATE sessions SET family=hash WHERE family IS NULL")
        # The former cross-origin handoff cannot participate in same-origin auth.
        self.db.execute("DROP TABLE IF EXISTS handoffs")
        self.db.execute("DROP TABLE IF EXISTS tickets")
        if not self.db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            if not settings.admin_password or len(settings.admin_password) < 12:
                raise ValueError("Bootstrap ADMIN_PASSWORD must have at least 12 characters")
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}", settings.admin_username):
                raise ValueError("Invalid ADMIN_USERNAME")
            self.create_user(settings.admin_username.casefold(), PASSWORDS.hash(settings.admin_password), True)

    def create_user(self, username, password_hash, admin=False):
        uid = uuid.uuid4().hex
        self.db.execute("INSERT INTO users VALUES (?,?,?,?,0,?)", (uid, username, password_hash, int(admin), time.time()))
        return self.user(uid)

    def user(self, uid):
        row = self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return dict(row) if row else None

    def by_username(self, username):
        row = self.db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(row) if row else None

    def session(self, token, host):
        if not token or len(token) > 128:
            return None
        now = time.time()
        row = self.db.execute("""SELECT users.*, sessions.hash AS session_hash,
            sessions.csrf, sessions.expires, sessions.family, sessions.parent_hash
            FROM sessions JOIN users ON users.id=sessions.user_id
            WHERE sessions.hash=? AND sessions.host=? AND sessions.expires>? AND users.disabled=0
              AND (sessions.parent_hash IS NULL OR EXISTS (
                SELECT 1 FROM sessions parent WHERE parent.hash=sessions.parent_hash
                  AND parent.user_id=sessions.user_id AND parent.expires>?))""",
            (digest(token), host, now, now)).fetchone()
        return dict(row) if row else None

    def new_session(self, uid, host, seconds, family=None, parent_hash=None):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        session_hash = digest(token)
        family = family or session_hash
        self.db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
        # Bound persistent sessions per account, oldest first.
        self.db.execute("""DELETE FROM sessions WHERE hash IN
            (SELECT hash FROM sessions WHERE user_id=? ORDER BY expires DESC LIMIT -1 OFFSET 19)""", (uid,))
        self.db.execute("INSERT INTO sessions(hash,user_id,csrf,host,expires,family,parent_hash) VALUES (?,?,?,?,?,?,?)",
                        (session_hash, uid, csrf, host, time.time() + seconds, family, parent_hash))
        return token

    def revoke(self, session_hash=None, uid=None, family=None):
        if uid:
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        elif family:
            self.db.execute("DELETE FROM sessions WHERE family=?", (family,))
        else:
            self.db.execute("DELETE FROM sessions WHERE hash=?", (session_hash,))

    def challenge(self, host):
        self.db.execute("DELETE FROM challenges WHERE expires<=?", (time.time(),))
        if self.db.execute("SELECT count(*) FROM challenges").fetchone()[0] >= 4096:
            return None
        token = secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO challenges VALUES (?,?,?)", (digest(token), host, time.time() + 600))
        return token

    def consume_challenge(self, token, host):
        return self.db.execute("DELETE FROM challenges WHERE hash=? AND host=? AND expires>? RETURNING hash",
                               (digest(token), host, time.time())).fetchone() is not None

    def rate_limit(self, key, maximum=15):
        now = time.time()
        self.db.execute("DELETE FROM attempts WHERE expires<=?", (now,))
        if self.db.execute("SELECT count(*) FROM attempts").fetchone()[0] >= 4096:
            return False
        self.db.execute("""INSERT INTO attempts VALUES (?,1,?) ON CONFLICT(key)
            DO UPDATE SET count=count+1""", (digest(key), now + 300))
        return self.db.execute("SELECT count FROM attempts WHERE key=?", (digest(key),)).fetchone()[0] <= maximum
