import asyncio
import base64
import fcntl
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path

import httpx
from fastapi import HTTPException


def claims(token):
    try:
        part = token.split('.')[1]
        value = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
        return value if isinstance(value, dict) else {}
    except (IndexError, ValueError, UnicodeError):
        return {}


class CodexBroker:
    def __init__(self, settings, client=None, clock=time.time):
        self.settings, self.clock = settings, clock
        os.umask(0o077)
        Path(settings.database).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock_file = open(settings.database + '.lock', 'a')
        fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.db = sqlite3.connect(settings.database, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            PRAGMA journal_mode=WAL;
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS accounts (
              id TEXT PRIMARY KEY, label TEXT NOT NULL, account_id TEXT NOT NULL,
              email TEXT, access TEXT NOT NULL, refresh TEXT NOT NULL, expires REAL NOT NULL,
              disabled INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'ready',
              models TEXT NOT NULL DEFAULT '{}', catalog_at REAL, catalog_error TEXT,
              updated_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS logins (
              id TEXT PRIMARY KEY, label TEXT NOT NULL, status TEXT NOT NULL,
              device_id TEXT NOT NULL, user_code TEXT NOT NULL, interval REAL NOT NULL,
              next_poll REAL NOT NULL, expires REAL NOT NULL, expected_account TEXT,
              account_id TEXT, error TEXT);
            CREATE TABLE IF NOT EXISTS bindings (
              id TEXT PRIMARY KEY, account_id TEXT NOT NULL, created_at REAL NOT NULL);
        ''')
        os.chmod(settings.database, 0o600)
        # A one-time authorization code may already have been consumed at crash time.
        self.db.execute("UPDATE logins SET status='failed',error='authorization_interrupted' WHERE status='exchanging'")
        self.db.execute("UPDATE accounts SET state='reauth' WHERE state='refreshing'")
        self.client = client or httpx.AsyncClient(trust_env=False, follow_redirects=False,
            headers={'User-Agent': 'coding-fleet/1.0 (OpenCode)'},
            timeout=httpx.Timeout(connect=10, read=300, write=60, pool=10),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16))
        self.account_locks = {}
        self.login_locks = {}
        self.streams = {}
        self.refresh_tasks = {}

    async def close(self):
        await asyncio.gather(*self.refresh_tasks.values(), return_exceptions=True)
        for responses in list(self.streams.values()):
            for response in list(responses):
                await response.aclose()
        await self.client.aclose()
        self.db.close()
        self.lock_file.close()

    def account(self, account_id):
        row = self.db.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'account_not_found')
        return dict(row)

    def active_id(self):
        row = self.db.execute("SELECT value FROM settings WHERE key='active' AND value<>''").fetchone()
        return row[0] if row else None

    def accounts(self):
        active = self.active_id()
        return {'active_id': active, 'logins': [self.login_view(row[0]) for row in self.db.execute(
            "SELECT id FROM logins WHERE status IN ('pending','exchanging') AND expires>? ORDER BY expires DESC LIMIT 8", (self.clock(),)).fetchall()], 'accounts': [
            {'id': row['id'], 'label': row['label'], 'email': row['email'],
             'status': 'disabled' if row['disabled'] else row['state'], 'active': row['id'] == active,
             'expires_at': row['expires'], 'updated_at': row['updated_at'],
             'model_count': len(json.loads(row['models'])), 'catalog_error': row['catalog_error']}
            for row in self.db.execute('SELECT * FROM accounts ORDER BY updated_at DESC')]}

    async def change_account(self, account_id, *, active=False, disabled=None, remove=False):
        async with self.account_locks.setdefault(account_id, asyncio.Lock()):
            row = self.account(account_id)
            if active and (row['disabled'] or row['state'] != 'ready'):
                raise HTTPException(409, 'account_not_ready')
            self.db.execute('BEGIN IMMEDIATE')
            try:
                if active:
                    self.db.execute("INSERT OR REPLACE INTO settings VALUES ('active',?)", (account_id,))
                if disabled is not None:
                    self.db.execute('UPDATE accounts SET disabled=?,updated_at=? WHERE id=?',
                                    (int(disabled), self.clock(), account_id))
                if remove:
                    self.db.execute('DELETE FROM accounts WHERE id=?', (account_id,))
                    self.db.execute("UPDATE logins SET status='cancelled' WHERE expected_account=? AND status IN ('pending','exchanging')", (account_id,))
                if remove or disabled:
                    self.db.execute("DELETE FROM settings WHERE key='active' AND value=?", (account_id,))
                self.db.execute('COMMIT')
            except BaseException:
                self.db.execute('ROLLBACK')
                raise
            if remove or disabled:
                for response in list(self.streams.get(account_id, ())):
                    await response.aclose()
        return self.accounts()

    async def json_request(self, method, url, **kwargs):
        # OAuth responses are bounded and errors never include the response body.
        async with self.client.stream(method, url, timeout=30, **kwargs) as response:
            if response.status_code >= 400 and not (url.endswith('/deviceauth/token') and response.status_code in (403, 404)):
                logging.getLogger('codex-broker').warning('Upstream %s rejected (HTTP %s)', url.rsplit('/', 1)[-1], response.status_code)
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 4 * 1024 * 1024:
                    raise HTTPException(502, 'upstream_response_too_large')
            try:
                value = json.loads(data)
            except (ValueError, UnicodeError):
                value = None
            return response.status_code, value

    def login_view(self, login_id):
        row = self.db.execute('SELECT * FROM logins WHERE id=?', (login_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'authorization_not_found')
        if row['status'] in ('pending', 'exchanging') and row['expires'] <= self.clock():
            self.db.execute("UPDATE logins SET status='expired',error='authorization_expired' WHERE id=?", (login_id,))
            return self.login_view(login_id)
        result = {'id': row['id'], 'status': row['status'], 'expires_at': row['expires'],
                  'interval': row['interval'], 'account_id': row['account_id'], 'error': row['error']}
        if row['status'] in ('pending', 'exchanging'):
            result.update(verification_url=self.settings.issuer + '/codex/device', user_code=row['user_code'])
        return result

    async def start_login(self, label, account_id=None):
        self.db.execute('DELETE FROM logins WHERE expires<?', (self.clock() - 86400,))
        if self.db.execute("SELECT count(*) FROM logins WHERE status IN ('pending','exchanging') AND expires>?", (self.clock(),)).fetchone()[0] >= 8:
            raise HTTPException(429, 'too_many_authorizations')
        if account_id:
            self.account(account_id)
        status, value = await self.json_request('POST', self.settings.issuer + '/api/accounts/deviceauth/usercode',
            json={'client_id': self.settings.client_id})
        if status != 200 or not isinstance(value, dict):
            raise HTTPException(502, 'device_authorization_unavailable')
        device_id, user_code = value.get('device_auth_id'), value.get('user_code', value.get('usercode'))
        if not all(isinstance(item, str) and 0 < len(item) <= 1024 for item in (device_id, user_code)):
            raise HTTPException(502, 'invalid_device_authorization')
        try:
            interval = max(1, min(900, int(value.get('interval', 5)) or 5)) + 3
        except (TypeError, ValueError):
            interval = 8
        login_id = uuid.uuid4().hex
        self.db.execute('INSERT INTO logins VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            (login_id, label, 'pending', device_id, user_code, interval, self.clock(),
             self.clock() + 900, account_id, None, None))
        return self.login_view(login_id)

    def cancel_login(self, login_id):
        self.login_view(login_id)
        self.db.execute("UPDATE logins SET status='cancelled' WHERE id=? AND status IN ('pending','exchanging')", (login_id,))
        return self.login_view(login_id)

    def token_fields(self, tokens, previous=None):
        if not isinstance(tokens, dict) or not isinstance(tokens.get('access_token'), str):
            raise HTTPException(502, 'invalid_token_response')
        access = tokens['access_token']
        refresh = tokens.get('refresh_token') or (previous or {}).get('refresh')
        if not access or len(access) > 131072 or not isinstance(refresh, str) or not refresh or len(refresh) > 131072:
            raise HTTPException(502, 'invalid_token_response')
        identity = claims(tokens.get('id_token', ''))
        access_claims = claims(access)
        account_id = None
        for data in (identity, access_claims):
            auth = data.get('https://api.openai.com/auth', {})
            account_id = data.get('chatgpt_account_id') or (auth.get('chatgpt_account_id') if isinstance(auth, dict) else None)
            if account_id:
                break
        account_id = account_id or (previous or {}).get('account_id')
        if not isinstance(account_id, str) or not account_id or len(account_id) > 256:
            raise HTTPException(502, 'account_identity_missing')
        if previous and previous['account_id'] != account_id:
            raise HTTPException(409, 'account_identity_changed')
        try:
            expires = self.clock() + float(tokens['expires_in']) if 'expires_in' in tokens else float(access_claims.get('exp', self.clock() + 3600))
        except (ValueError, TypeError):
            raise HTTPException(502, 'invalid_token_expiry') from None
        if not self.clock() < expires < self.clock() + 366 * 86400:
            raise HTTPException(502, 'invalid_token_expiry')
        email = identity.get('email') or (previous or {}).get('email')
        return access, refresh, expires, account_id, email if isinstance(email, str) and len(email) <= 320 else None

    async def poll_login(self, login_id):
        async with self.login_locks.setdefault(login_id, asyncio.Lock()):
            view = self.login_view(login_id)
            row = dict(self.db.execute('SELECT * FROM logins WHERE id=?', (login_id,)).fetchone())
            if view['status'] != 'pending' or row['next_poll'] > self.clock():
                return view
            self.db.execute('UPDATE logins SET next_poll=? WHERE id=?', (self.clock() + row['interval'], login_id))
            status, value = await self.json_request('POST', self.settings.issuer + '/api/accounts/deviceauth/token',
                json={'device_auth_id': row['device_id'], 'user_code': row['user_code']})
            if self.login_view(login_id)['status'] != 'pending':
                return self.login_view(login_id)
            if status in (403, 404):
                return self.login_view(login_id)
            if status != 200 or not isinstance(value, dict) or not all(isinstance(value.get(key), str) and value[key] for key in ('authorization_code', 'code_verifier')):
                self.db.execute("UPDATE logins SET status='failed',error='authorization_rejected' WHERE id=?", (login_id,))
                return self.login_view(login_id)
            self.db.execute("UPDATE logins SET status='exchanging' WHERE id=?", (login_id,))
            try:
                status, tokens = await self.json_request('POST', self.settings.issuer + '/oauth/token', data={
                    'grant_type': 'authorization_code', 'client_id': self.settings.client_id,
                    'code': value['authorization_code'], 'code_verifier': value['code_verifier'],
                    'redirect_uri': self.settings.issuer + '/deviceauth/callback'})
                if status != 200:
                    raise HTTPException(502, 'authorization_exchange_failed')
                account_id = row['expected_account'] or uuid.uuid4().hex
                async with self.account_locks.setdefault(account_id, asyncio.Lock()):
                    if self.login_view(login_id)['status'] != 'exchanging':
                        return self.login_view(login_id)
                    previous = self.account(account_id) if row['expected_account'] else None
                    access, refresh, expires, cloud_id, email = self.token_fields(tokens, previous)
                    self.db.execute('BEGIN IMMEDIATE')
                    try:
                        if previous:
                            self.db.execute("UPDATE accounts SET label=?,access=?,refresh=?,expires=?,email=?,state='ready',updated_at=? WHERE id=?",
                                (row['label'], access, refresh, expires, email, self.clock(), account_id))
                        else:
                            self.db.execute('INSERT INTO accounts(id,label,account_id,email,access,refresh,expires,updated_at) VALUES (?,?,?,?,?,?,?,?)',
                                (account_id, row['label'], cloud_id, email, access, refresh, expires, self.clock()))
                        self.db.execute("UPDATE logins SET status='connected',account_id=? WHERE id=?", (account_id, login_id))
                        if not self.active_id():
                            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('active',?)", (account_id,))
                        self.db.execute('COMMIT')
                    except BaseException:
                        self.db.execute('ROLLBACK')
                        raise
            except (httpx.HTTPError, HTTPException):
                self.db.execute("UPDATE logins SET status='failed',error='authorization_exchange_failed' WHERE id=? AND status='exchanging'", (login_id,))
                return self.login_view(login_id)
        try:
            await self.refresh_catalog(account_id)
        except (httpx.HTTPError, HTTPException):
            pass  # Account is connected; catalog_error remains visible separately.
        return self.login_view(login_id)

    async def credentials(self, account_id):
        row = self.account(account_id)
        if row['disabled']:
            raise HTTPException(403, 'account_disabled')
        if row['state'] == 'reauth':
            raise HTTPException(503, 'reauthorization_required')
        if row['expires'] > self.clock() + 120:
            return row
        task = self.refresh_tasks.get(account_id)
        if task is None:
            task = asyncio.create_task(self.refresh_credentials(account_id))
            self.refresh_tasks[account_id] = task
            def finished(done):
                if self.refresh_tasks.get(account_id) is done:
                    self.refresh_tasks.pop(account_id, None)
                if not done.cancelled():
                    done.exception()
            task.add_done_callback(finished)
        # A model client disconnect must not discard a rotated refresh token.
        return await asyncio.shield(task)

    async def refresh_credentials(self, account_id):
        async with self.account_locks.setdefault(account_id, asyncio.Lock()):
            row = self.account(account_id)
            if row['disabled']:
                raise HTTPException(403, 'account_disabled')
            if row['state'] == 'reauth':
                raise HTTPException(503, 'reauthorization_required')
            if row['expires'] <= self.clock() + 120:
                self.db.execute("UPDATE accounts SET state='refreshing' WHERE id=?", (account_id,))
                try:
                    status, value = await self.json_request('POST', self.settings.issuer + '/oauth/token', data={
                        'grant_type': 'refresh_token', 'refresh_token': row['refresh'], 'client_id': self.settings.client_id})
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    self.db.execute("UPDATE accounts SET state='ready' WHERE id=?", (account_id,))
                    raise
                except (httpx.HTTPError, HTTPException):
                    self.db.execute("UPDATE accounts SET state='reauth' WHERE id=?", (account_id,))
                    raise
                if status != 200:
                    if status in (401, 403) or (isinstance(value, dict) and value.get('error') == 'invalid_grant'):
                        self.db.execute("UPDATE accounts SET state='reauth' WHERE id=?", (account_id,))
                        raise HTTPException(503, 'reauthorization_required')
                    self.db.execute("UPDATE accounts SET state='ready' WHERE id=?", (account_id,))
                    raise HTTPException(503, 'token_refresh_unavailable')
                try:
                    access, refresh, expires, cloud_id, email = self.token_fields(value, row)
                except HTTPException:
                    self.db.execute("UPDATE accounts SET state='reauth' WHERE id=?", (account_id,))
                    raise
                self.db.execute("UPDATE accounts SET access=?,refresh=?,expires=?,email=?,state='ready',updated_at=? WHERE id=?",
                    (access, refresh, expires, email, self.clock(), account_id))
                row = self.account(account_id)
            return row

    def upstream_headers(self, row, session=None):
        headers = {'Authorization': 'Bearer ' + row['access'], 'chatgpt-account-id': row['account_id'],
                   'originator': 'opencode', 'User-Agent': 'coding-fleet/1.0 (OpenCode)',
                   'Accept-Encoding': 'identity'}
        if session:
            headers['session-id'] = session
        return headers

    async def refresh_catalog(self, account_id):
        try:
            row = await self.credentials(account_id)
            status, value = await self.json_request('GET', self.settings.upstream + '/models',
                params={'client_version': self.settings.client_version}, headers=self.upstream_headers(row))
            if status != 200 or not isinstance(value, dict) or not isinstance(value.get('models'), list):
                raise HTTPException(503, 'model_catalog_unavailable')
            models = {}
            for model in value['models'][:512]:
                if not isinstance(model, dict) or model.get('visibility', 'list') not in ('list', 'visible'):
                    continue
                slug = model.get('slug')
                if not isinstance(slug, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}', slug):
                    continue
                item = {'name': str(model.get('display_name') or slug)[:200],
                        'capabilities': {'tools': True, 'input': ['text'], 'output': ['text']}}
                modalities = model.get('input_modalities', [])
                if isinstance(modalities, list) and 'image' in modalities:
                    item['capabilities']['input'].append('image')
                context = model.get('context_window') or model.get('max_context_window')
                if isinstance(context, int) and 0 < context <= 10000000:
                    item['limit'] = {'context': context, 'output': min(context, 32768)}
                levels = model.get('supported_reasoning_levels', [])
                if isinstance(levels, list):
                    variants = [{'id': level['effort'], 'settings': {'reasoningEffort': level['effort']}} for level in levels
                                if isinstance(level, dict) and level.get('effort') in ('none', 'minimal', 'low', 'medium', 'high', 'xhigh')]
                    if variants:
                        item['variants'] = variants
                models[slug] = item
            if not models:
                raise HTTPException(503, 'model_catalog_empty')
            # Updating a deleted account cannot recreate it.
            self.db.execute('UPDATE accounts SET models=?,catalog_at=?,catalog_error=NULL WHERE id=?',
                            (json.dumps(models), self.clock(), account_id))
        except (httpx.HTTPError, HTTPException):
            self.db.execute("UPDATE accounts SET catalog_error='model_catalog_unavailable' WHERE id=?", (account_id,))
            raise
        return self.catalog()

    def catalog(self):
        active = self.active_id()
        if not active:
            return {'enabled': False, 'models': {}, 'stale': False, 'status': 'not_connected'}
        row = self.account(active)
        models = json.loads(row['models'])
        return {'enabled': not row['disabled'] and bool(models), 'models': models,
                'stale': bool(row['catalog_error']) or row['catalog_at'] is None or self.clock() - row['catalog_at'] > 86400,
                'status': 'disabled' if row['disabled'] else row['state']}

    def select_account(self, user_id, session):
        binding = hashlib.sha256((user_id + '\0' + session).encode()).hexdigest() if session else None
        previous = self.db.execute('SELECT account_id FROM bindings WHERE id=?', (binding,)).fetchone() if binding else None
        account_id = previous[0] if previous else self.active_id()
        if not account_id:
            raise HTTPException(503, 'codex_not_connected')
        try:
            row = self.account(account_id)
        except HTTPException:
            raise HTTPException(409, 'session_account_removed') from None
        if row['disabled']:
            raise HTTPException(403, 'session_account_disabled')
        if binding and not previous:
            self.db.execute('INSERT INTO bindings VALUES (?,?,?)', (binding, account_id, self.clock()))
        return account_id

    async def open_response(self, user_id, session, payload):
        if not isinstance(payload, dict) or payload.get('stream') is not True or not isinstance(payload.get('model'), str):
            raise HTTPException(422, 'streaming_responses_required')
        if not isinstance(payload.get('input'), (str, list)):
            raise HTTPException(422, 'responses_input_required')
        account_id = self.select_account(user_id, session)
        row = await self.credentials(account_id)
        models = json.loads(row['models'])
        if payload['model'] not in models:
            raise HTTPException(403, 'model_not_available_for_account')
        payload = dict(payload)
        payload['store'] = False
        payload.setdefault('instructions', '')
        payload.pop('max_output_tokens', None)
        # No endpoint, authorization or account headers come from the client.
        headers = self.upstream_headers(row, session)
        headers['Accept'] = 'text/event-stream'
        request = self.client.build_request('POST', self.settings.upstream + '/responses', json=payload, headers=headers)
        response = await self.client.send(request, stream=True)
        if response.status_code != 200:
            status = response.status_code
            await response.aclose()
            if status == 401:
                self.db.execute("UPDATE accounts SET state='reauth' WHERE id=? AND access=?", (account_id, row['access']))
            if status == 429:
                self.db.execute("UPDATE accounts SET catalog_error='quota_exhausted' WHERE id=?", (account_id,))
            raise HTTPException(status if status in (400, 401, 403, 429) else 502,
                                {401: 'reauthorization_required', 429: 'codex_quota_exhausted'}.get(status, 'codex_request_rejected'))
        if 'text/event-stream' not in response.headers.get('content-type', ''):
            await response.aclose()
            raise HTTPException(502, 'invalid_codex_stream')
        # A removal or disable during the upstream handshake invalidates admission.
        try:
            current = self.account(account_id)
            if current['disabled']:
                raise HTTPException(403, 'account_disabled')
        except HTTPException:
            await response.aclose()
            raise
        self.streams.setdefault(account_id, set()).add(response)
        self.db.execute("UPDATE accounts SET catalog_error=NULL WHERE id=? AND catalog_error='quota_exhausted'", (account_id,))
        return account_id, response

    async def stream(self, account_id, response):
        try:
            async for chunk in response.aiter_raw():
                yield chunk
        except (httpx.HTTPError, httpx.StreamError):
            yield b'event: error\ndata: {"type":"error","code":"upstream_disconnected","message":"Codex stream disconnected"}\n\n'
        finally:
            self.streams.get(account_id, set()).discard(response)
            await response.aclose()
