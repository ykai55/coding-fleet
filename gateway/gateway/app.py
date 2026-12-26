import asyncio
import contextlib
import json
import math
import re
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from argon2.exceptions import VerificationError
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from .config import ID, Settings
from .controller import Controller, public_record
from .facade import (BULK_BYTES, RELEASE_ID, credential_metadata, credential_payload,
                     draft_payload, draft_publish_payload, draft_publish_result, provider_id,
                     release_payload, skill_import_payload, skill_import_result)
from .logging_config import install_logging_filters
from .proxy import Proxy
from .security import Boundary, one_cookie, valid_csrf
from .store import PASSWORDS, Store


SPA_PAGES = {"overview", "accounts", "models", "providers", "mcp", "rules", "prompts", "skills",
             "credentials", "releases"}
SPA_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
           "img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; "
           "base-uri 'none'; frame-ancestors 'none'; object-src 'none'")
LOGIN_CSRF_PLACEHOLDER = "__FLEET_LOGIN_CSRF__"


async def body_json(request, limit):
    data = bytearray()
    try:
        async with asyncio.timeout(30):
            async for chunk in request.stream():
                if len(data) + len(chunk) > limit:
                    raise HTTPException(413, "请求内容过大")
                data.extend(chunk)
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError()
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
        return value
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(400, "请输入有效的 JSON 对象") from None
    except TimeoutError:
        raise HTTPException(408, "请求超时") from None


def password_value(data):
    value = data.get("password")
    if not isinstance(value, str) or not 8 <= len(value) <= 256:
        raise HTTPException(422, "密码长度须为 8 至 256 个字符")
    return value


def quotas(data):
    if set(data) - {"cpu", "memory_mb", "disk_gb", "env"}:
        raise HTTPException(422, "存在不支持的实例参数")
    for key, low, high in (("cpu", .1, 128), ("memory_mb", 128, 1048576), ("disk_gb", 1, 1048576)):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise HTTPException(422, "实例配额超出允许范围")
        if key != "cpu" and not isinstance(value, int):
            raise HTTPException(422, "内存和磁盘配额须为整数")
    env = data.get("env", {})
    if not isinstance(env, dict) or len(env) > 128 or len(json.dumps(env).encode()) > 65536:
        raise HTTPException(422, "环境变量须为 JSON 对象，最多 128 项、64 KiB")
    for key, value in env.items():
        if (not re.fullmatch(r"[A-Z_][A-Z0-9_]{0,127}", key) or not isinstance(value, str)
                or len(value.encode()) > 8192 or "\x00" in value
                or key.startswith(("OPENCHAMBER_", "CODING_FLEET_", "PLATFORM_", "CONTROLLER_", "XDG_"))
                 or key in {"HOME", "USER", "LOGNAME", "SHELL", "PATH", "PORT", "HOST", "CONFIG_DIR", "TMPDIR",
                    "NODE_OPTIONS", "BUN_OPTIONS", "LD_PRELOAD", "LD_LIBRARY_PATH", "OPENCODE_CONFIG",
                    "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR", "OPENCODE_SERVER_PASSWORD",
                    "OPENCODE_SERVER_USERNAME", "OPENCODE_PORT", "OPENCODE_HOST", "OPENCODE_BIN_PATH",
                    "OPENCODE_DISABLE_DEFAULT_PLUGINS"}):
            raise HTTPException(422, "环境变量名称、值无效或属于运行时保留变量")
    return data


def create_app(settings=None, controller=None, admin_dist=None):
    install_logging_filters()
    settings = settings or Settings.from_env()
    admin_dist = Path(admin_dist or "/app/admin-dist").resolve()

    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(settings)
        app.state.controller = controller or Controller(settings)
        app.state.proxy = Proxy(settings, app.state.controller)
        from .codex import Codex
        app.state.codex = Codex(settings, app.state)
        app.state.password_slots = asyncio.Semaphore(2)
        app.state.user_locks = {}
        app.state.stats_cache = {}
        app.state.stats_locks = {}
        # Dummy hash makes missing usernames follow the same Argon2 verification path.
        app.state.dummy_hash = await asyncio.to_thread(PASSWORDS.hash, "dummy-account-password")
        try:
            yield
        finally:
            await app.state.proxy.client.aclose()
            await app.state.codex.client.aclose()
            if not controller:
                await app.state.controller.client.aclose()
            app.state.store.db.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(Boundary, settings=settings, state=app.state)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        return JSONResponse({"detail": "请求参数无效"}, 422)

    @app.exception_handler(httpx.HTTPError)
    async def backend_error(request, error):
        return JSONResponse({"detail": "实例暂不可用，请稍后重试"}, 503, headers={"Retry-After": "2"})

    def account(request, admin=False, write=False):
        user = app.state.store.session(one_cookie(request.headers, settings.cookie), request.state.public_host)
        if not user:
            raise HTTPException(401, "请先登录")
        if admin and not user["admin"]:
            raise HTTPException(403, "请在平台管理入口使用管理员账号操作")
        if write and not valid_csrf(user, request.headers.get("x-csrf-token")):
            raise HTTPException(403, "请求校验失败，请刷新页面")
        return user

    def user_public(user):
        return {key: user[key] for key in ("id", "username", "admin", "disabled", "created_at")}

    @app.get('/fleet/api/codex/accounts')
    async def codex_accounts(request: Request):
        account(request, admin=True)
        return app.state.codex.public(await app.state.codex.call('GET', '/v1/accounts'))

    @app.get('/fleet/api/codex/availability')
    async def codex_availability(request: Request):
        account(request)
        return app.state.codex.public(await app.state.codex.call('GET', '/v1/catalog'))

    @app.post('/fleet/api/codex/logins')
    async def codex_login(request: Request):
        account(request, admin=True, write=True)
        data = await body_json(request, 16384)
        if (not isinstance(data, dict) or set(data) - {'label', 'account_id'}
                or not isinstance(data.get('label'), str) or not 1 <= len(data['label'].strip()) <= 80
                or (data.get('account_id') is not None and (not isinstance(data['account_id'], str) or not ID.fullmatch(data['account_id'])))):
            raise HTTPException(422, '请输入账号名称')
        return app.state.codex.public(await app.state.codex.call('POST', '/v1/logins', data))

    @app.get('/fleet/api/codex/logins/{login_id}')
    async def codex_login_status(request: Request, login_id: str):
        account(request, admin=True)
        if not ID.fullmatch(login_id):
            raise HTTPException(404, '授权不存在')
        return app.state.codex.public(await app.state.codex.call('GET', '/v1/logins/' + login_id))

    @app.delete('/fleet/api/codex/logins/{login_id}')
    async def codex_cancel(request: Request, login_id: str):
        account(request, admin=True, write=True)
        if not ID.fullmatch(login_id):
            raise HTTPException(404, '授权不存在')
        return app.state.codex.public(await app.state.codex.call('DELETE', '/v1/logins/' + login_id))

    @app.patch('/fleet/api/codex/accounts/{account_id}')
    async def codex_account_change(request: Request, account_id: str):
        account(request, admin=True, write=True)
        data = await body_json(request, 16384)
        if (not ID.fullmatch(account_id) or not isinstance(data, dict) or not data
                or set(data) - {'active', 'disabled'} or any(type(value) is not bool for value in data.values())):
            raise HTTPException(422, '无效的账号操作')
        return app.state.codex.public(await app.state.codex.call('PATCH', '/v1/accounts/' + account_id, data))

    @app.delete('/fleet/api/codex/accounts/{account_id}')
    async def codex_account_remove(request: Request, account_id: str):
        account(request, admin=True, write=True)
        if not ID.fullmatch(account_id):
            raise HTTPException(404, '账号不存在')
        return app.state.codex.public(await app.state.codex.call('DELETE', '/v1/accounts/' + account_id))

    @app.post('/fleet/api/codex/accounts/{account_id}/models')
    async def codex_models_refresh(request: Request, account_id: str):
        account(request, admin=True, write=True)
        if not ID.fullmatch(account_id):
            raise HTTPException(404, '账号不存在')
        return app.state.codex.public(await app.state.codex.call('POST', '/v1/accounts/' + account_id + '/models'))

    def spa_shell(csrf=None):
        try:
            document = (admin_dist / "index.html").read_text("utf-8")
        except (OSError, UnicodeError):
            raise HTTPException(503, "管理前端构建产物不可用") from None
        if csrf is not None:
            if document.count(LOGIN_CSRF_PLACEHOLDER) != 1:
                raise HTTPException(503, "管理前端登录模板无效")
            document = document.replace(LOGIN_CSRF_PLACEHOLDER, csrf)
        return HTMLResponse(document, headers={"Content-Security-Policy": SPA_CSP})

    def safe_asset(asset_path):
        if not asset_path or any(part in {"", ".", ".."} for part in asset_path.split("/")):
            raise HTTPException(404, "资源不存在")
        try:
            target = (admin_dist / "assets" / asset_path).resolve(strict=True)
            target.relative_to(admin_dist / "assets")
        except (OSError, ValueError):
            raise HTTPException(404, "资源不存在") from None
        if not target.is_file():
            raise HTTPException(404, "资源不存在")
        cache = "public, max-age=31536000, immutable" if re.search(r"[.-][A-Za-z0-9_-]{8,}\.", target.name) else "no-store"
        return FileResponse(target, headers={"Cache-Control": cache})

    def controller_document(value, draft=False, allow_draft=False):
        if not isinstance(value, dict):
            raise HTTPException(502, "实例控制服务返回无效公共配置")
        try:
            return draft_payload(value) if draft else release_payload(value, allow_draft=allow_draft)
        except HTTPException:
            raise HTTPException(502, "实例控制服务返回无效公共配置") from None

    def target(request, uid, admin=False, write=False):
        user = account(request, admin=admin, write=write)
        if not ID.fullmatch(uid):
            raise HTTPException(404, "账号不存在")
        if user["id"] != uid and not user["admin"]:
            raise HTTPException(403, "无权操作此实例")
        found = app.state.store.user(uid)
        if not found:
            raise HTTPException(404, "账号不存在")
        return found

    async def hash_password(password):
        async with app.state.password_slots:
            return await asyncio.to_thread(PASSWORDS.hash, password)

    async def own_destination(user):
        try:
            record = await app.state.controller.call("GET", f"/v1/instances/{user['id']}")
        except HTTPException as error:
            return "/fleet/?notice=missing" if error.status_code == 404 else "/fleet/"
        if record.get("status") == "running":
            return "/"
        return "/fleet/?notice=stopped"

    @app.get("/fleet/health")
    async def platform_health():
        return {"status": "ok"}

    @app.get("/fleet/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if request.state.account:
            return RedirectResponse(await own_destination(account(request)), 303)
        challenge = app.state.store.challenge(request.state.public_host)
        if challenge is None:
            raise HTTPException(429, "登录请求过多，请稍后重试")
        response = spa_shell(challenge)
        response.set_cookie(settings.login_cookie, challenge, max_age=600, httponly=True,
                            secure=settings.secure, samesite="strict", path="/")
        return response

    @app.get("/fleet/api/login-challenge")
    async def login_challenge(request: Request):
        challenge = app.state.store.challenge(request.state.public_host)
        if challenge is None:
            raise HTTPException(429, "登录请求过多，请稍后重试")
        response = JSONResponse({"csrf": challenge})
        response.set_cookie(settings.login_cookie, challenge, max_age=600, httponly=True,
                            secure=settings.secure, samesite="strict", path="/")
        return response

    @app.post("/fleet/login")
    async def login(request: Request):
        data = await body_json(request, 4096)
        challenge = one_cookie(request.headers, settings.login_cookie)
        supplied = data.get("csrf")
        if not isinstance(supplied, str) or not challenge or supplied != challenge or not app.state.store.consume_challenge(challenge, request.state.public_host):
            raise HTTPException(403, "登录校验失败，请刷新登录页")
        username, password = data.get("username", ""), data.get("password", "")
        if not isinstance(username, str) or not isinstance(password, str) or len(username) > 64 or len(password) > 256:
            raise HTTPException(401, "账号或密码错误")
        ip = request.client.host if request.client else "unknown"
        if not app.state.store.rate_limit("ip:" + ip, 60) or not app.state.store.rate_limit("user:" + username.casefold(), 15):
            raise HTTPException(429, "登录尝试过多，请五分钟后重试")
        user = app.state.store.by_username(username.casefold())
        encoded = user["password_hash"] if user else app.state.dummy_hash
        try:
            async with app.state.password_slots:
                valid = await asyncio.to_thread(PASSWORDS.verify, encoded, password)
        except VerificationError:
            valid = False
        # Hash verification yields: recheck disable/reset state before issuing session.
        fresh = app.state.store.user(user["id"]) if user else None
        if not valid or not fresh or fresh["disabled"] or fresh["password_hash"] != encoded:
            raise HTTPException(401, "账号或密码错误")
        if request.state.account:
            app.state.store.revoke(family=request.state.account["family"])
        token = app.state.store.new_session(fresh["id"], request.state.public_host, settings.session_seconds)
        response = JSONResponse({"redirect": await own_destination(fresh), "account_id": fresh["id"]},
                                headers={"Clear-Site-Data": '"cache", "storage"'})
        response.set_cookie(settings.cookie, token, max_age=settings.session_seconds, httponly=True,
                            secure=settings.secure, samesite="lax", path="/")
        response.delete_cookie(settings.login_cookie, path="/", secure=settings.secure, httponly=True, samesite="strict")
        return response

    @app.post("/fleet/logout")
    async def logout(request: Request):
        user = account(request, write=True)
        app.state.store.revoke(family=user["family"])
        response = JSONResponse({"redirect": "/fleet/login"},
                                headers={"Clear-Site-Data": '"cache", "storage"'})
        response.delete_cookie(settings.cookie, path="/", secure=settings.secure, httponly=True, samesite="lax")
        return response

    @app.get("/fleet/assets/auth-transition.js")
    async def auth_transition():
        return Response(Path(__file__).with_name("auth-transition.js").read_text(), media_type="application/javascript")

    @app.get("/fleet/bridge.js")
    async def bridge():
        return Response(Path(__file__).with_name("bridge.js").read_text(), media_type="application/javascript")

    @app.get("/fleet/bridge.css")
    async def bridge_style():
        return Response(Path(__file__).with_name("bridge.css").read_text(), media_type="text/css")

    @app.get("/fleet/assets/{asset_path:path}")
    async def spa_asset(asset_path: str):
        return safe_asset(asset_path)

    @app.get("/fleet/api/session")
    async def session_status(request: Request):
        user = account(request)
        return {"authenticated": True, "account_id": user["id"]}

    @app.get("/fleet")
    @app.get("/fleet/")
    async def management(request: Request):
        if not request.state.account:
            return RedirectResponse("/fleet/login", 303)
        account(request)
        return spa_shell()

    @app.get("/fleet/api/me")
    async def me(request: Request):
        user = account(request)
        return {**user_public(user), "csrf": user["csrf"], "instance_url": settings.platform_origin + "/"}

    @app.get("/fleet/api/system")
    async def system(request: Request):
        account(request)
        result = await app.state.controller.call("GET", "/v1/system")
        return {key: result.get(key) for key in ("quota_mode", "quota_enforced", "ready")}

    @app.get("/fleet/api/users")
    async def users(request: Request):
        account(request, admin=True)
        return [user_public(dict(row)) for row in app.state.store.db.execute("SELECT * FROM users ORDER BY created_at")]

    @app.post("/fleet/api/users", status_code=201)
    async def create_user(request: Request):
        account(request, admin=True, write=True)
        data = await body_json(request, 8192)
        username = data.get("username", "")
        if not isinstance(username, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}", username):
            raise HTTPException(422, "用户名须为 3 至 64 位字母、数字、点、横线或下划线")
        if not isinstance(data.get("admin", False), bool):
            raise HTTPException(422, "管理员标记须为布尔值")
        encoded = await hash_password(password_value(data))
        account(request, admin=True, write=True)
        try:
            user = app.state.store.create_user(username.casefold(), encoded, data.get("admin", False))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "用户名已存在") from None
        return user_public(user)

    @app.post("/fleet/api/users/{uid}/disable")
    async def disable(request: Request, uid: str):
        target(request, uid, admin=True, write=True)
        if uid == request.state.account["id"]:
            raise HTTPException(409, "不能禁用当前管理员账号")
        async with app.state.user_locks.setdefault(uid, asyncio.Lock()):
            app.state.store.db.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
            app.state.store.revoke(uid=uid)
            app.state.proxy.cookies.pop(uid, None)
            try:
                await app.state.controller.call("POST", f"/v1/instances/{uid}/stop")
            except HTTPException as error:
                if error.status_code != 404:
                    raise HTTPException(503, "账号已禁用且会话已撤销；停止实例失败，请重试禁用以停止实例") from None
        return {"disabled": True, "stopped": True}

    @app.post("/fleet/api/users/{uid}/password")
    async def reset_password(request: Request, uid: str):
        target(request, uid, admin=True, write=True)
        data = await body_json(request, 4096)
        encoded = await hash_password(password_value(data))
        account(request, admin=True, write=True)
        app.state.store.db.execute("UPDATE users SET password_hash=? WHERE id=?", (encoded, uid))
        app.state.store.revoke(uid=uid)
        return {"reset": True}

    @app.get("/fleet/api/instances/{uid}")
    async def instance(request: Request, uid: str):
        target(request, uid)
        try:
            return public_record(await app.state.controller.call("GET", f"/v1/instances/{uid}"))
        except HTTPException as error:
            if error.status_code == 404:
                return {"id": uid, "status": "missing"}
            raise

    @app.put("/fleet/api/instances/{uid}")
    async def configure(request: Request, uid: str):
        target(request, uid, admin=True, write=True)
        data = quotas(await body_json(request, settings.json_bytes))
        async with app.state.user_locks.setdefault(uid, asyncio.Lock()):
            result = await app.state.controller.call("PUT", f"/v1/instances/{uid}", data)
            app.state.stats_cache.pop(uid, None)
            return public_record(result)

    @app.get("/fleet/api/instances/{uid}/stats")
    async def stats(request: Request, uid: str):
        target(request, uid)
        async with app.state.stats_locks.setdefault(uid, asyncio.Lock()):
            cached = app.state.stats_cache.get(uid)
            if cached and time.monotonic() - cached[0] < 10:
                return cached[1]
            try:
                result = await app.state.controller.call("GET", f"/v1/instances/{uid}/stats")
            except HTTPException as error:
                if error.status_code != 404:
                    raise
                result = {"status": "missing"}
            safe = {}
            for key in ("cpu_percent", "memory_bytes", "memory_limit_bytes", "disk_used_bytes", "disk_limit_bytes"):
                value = result.get(key)
                safe[key] = value if type(value) in {int, float} and math.isfinite(value) and value >= 0 else None
            safe["disk_enforced"] = result.get("disk_enforced") if type(result.get("disk_enforced")) is bool else None
            safe["status"] = result.get("status") if result.get("status") in {"running", "stopped", "missing", "error", "starting", "created"} else "unknown"
            app.state.stats_cache[uid] = (time.monotonic(), safe)
            return safe

    @app.post("/fleet/api/instances/{uid}/{action}")
    async def lifecycle(request: Request, uid: str, action: str):
        if action not in {"start", "stop", "restart", "rebuild"}:
            raise HTTPException(404, "操作不存在")
        target(request, uid, admin=action == "rebuild", write=True)
        async with app.state.user_locks.setdefault(uid, asyncio.Lock()):
            current = app.state.store.user(uid)
            if current["disabled"] and action != "stop":
                raise HTTPException(409, "账号已禁用")
            record = await app.state.controller.call("POST", f"/v1/instances/{uid}/{action}")
            app.state.stats_cache.pop(uid, None)
            if action in {"restart", "rebuild", "stop"}:
                app.state.proxy.cookies.pop(uid, None)
            return public_record(record)

    @app.get("/fleet/api/releases")
    async def releases(request: Request):
        account(request, admin=True)
        data = await app.state.controller.call("GET", "/v1/releases")
        return {"current": data.get("current"), "releases": [
            {k: item.get(k) for k in ("id", "created_at")} for item in data.get("releases", [])]}

    @app.post("/fleet/api/releases", status_code=201)
    async def publish(request: Request):
        account(request, admin=True, write=True)
        data = release_payload(await body_json(request, BULK_BYTES))
        await app.state.controller.call("POST", "/v1/releases", data, response_limit=BULK_BYTES)
        return {"id": data["id"]}

    @app.get("/fleet/api/releases/{release_id}")
    async def get_release(request: Request, release_id: str):
        account(request, admin=True)
        if not RELEASE_ID.fullmatch(release_id) or release_id == "current":
            raise HTTPException(422, "版本名称无效")
        result = await app.state.controller.call("GET", f"/v1/releases/{release_id}", response_limit=BULK_BYTES)
        return controller_document(result, allow_draft=release_id == "draft")

    @app.get("/fleet/api/draft")
    async def get_draft(request: Request):
        account(request, admin=True)
        result = await app.state.controller.call("GET", "/v1/draft", response_limit=BULK_BYTES)
        return controller_document(result, draft=True)

    @app.put("/fleet/api/draft")
    async def put_draft(request: Request):
        account(request, admin=True, write=True)
        data = draft_payload(await body_json(request, BULK_BYTES))
        result = await app.state.controller.call("PUT", "/v1/draft", data, response_limit=BULK_BYTES)
        return controller_document(result, draft=True)

    @app.post("/fleet/api/draft/publish")
    async def publish_draft(request: Request):
        account(request, admin=True, write=True)
        data = draft_publish_payload(await body_json(request, 8192))
        try:
            result = await app.state.controller.call("POST", "/v1/draft/publish", data)
        except HTTPException as error:
            if error.status_code == 409:
                raise HTTPException(409, "草稿版本冲突，请重新加载草稿并确认版本 ID 后再发布") from None
            raise
        return draft_publish_result(result, data["id"])

    @app.post("/fleet/api/skills/import")
    async def import_skill(request: Request):
        account(request, admin=True, write=True)
        data = skill_import_payload(await body_json(request, BULK_BYTES))
        result = await app.state.controller.call("POST", "/v1/skills/import", data, response_limit=BULK_BYTES)
        return skill_import_result(result)

    @app.get("/fleet/api/credentials")
    async def credentials(request: Request):
        account(request, admin=True)
        result = await app.state.controller.call("GET", "/v1/credentials")
        if not isinstance(result, dict) or type(result.get("revision")) is not int or not isinstance(result.get("credentials"), list):
            raise HTTPException(502, "实例控制服务返回无效凭据列表")
        return {"revision": result["revision"], "credentials": [credential_metadata(item) for item in result["credentials"]]}

    @app.put("/fleet/api/credentials/{provider}")
    async def put_credential(request: Request, provider: str):
        account(request, admin=True, write=True)
        provider = provider_id(provider)
        data = credential_payload(await body_json(request, settings.json_bytes))
        result = await app.state.controller.call("PUT", f"/v1/credentials/{provider}", data)
        return credential_metadata(result)

    @app.delete("/fleet/api/credentials/{provider}")
    async def delete_credential(request: Request, provider: str):
        account(request, admin=True, write=True)
        provider = provider_id(provider)
        result = await app.state.controller.call("DELETE", f"/v1/credentials/{provider}")
        metadata = credential_metadata(result, configured=False)
        if result.get("configured") is not False:
            raise HTTPException(502, "实例控制服务返回无效凭据元数据")
        return metadata

    @app.post("/fleet/api/releases/{release_id}/activate")
    async def activate(request: Request, release_id: str):
        account(request, admin=True, write=True)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", release_id) or release_id == "current":
            raise HTTPException(422, "版本名称无效")
        await app.state.controller.call("POST", f"/v1/releases/{release_id}/activate")
        return {"current": release_id}

    @app.get("/fleet/{spa_path:path}")
    async def spa_page(request: Request, spa_path: str):
        normalized = spa_path.rstrip("/")
        if normalized not in SPA_PAGES:
            raise HTTPException(404, "页面不存在")
        if not request.state.account:
            return RedirectResponse("/fleet/login", 303)
        account(request)
        return spa_shell()

    @app.get("/")
    async def root(request: Request):
        if not request.state.account:
            return RedirectResponse("/fleet/login", 303)
        destination = await own_destination(account(request))
        if destination == "/":
            return await app.state.proxy.http(request)
        return RedirectResponse(destination, 303)

    @app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    async def proxy_http(request: Request, path: str):
        if path == "fleet" or path.startswith("fleet/"):
            raise HTTPException(404, "页面不存在")
        return await app.state.proxy.http(request)

    @app.websocket("/{path:path}")
    async def proxy_ws(websocket: WebSocket, path: str):
        try:
            await app.state.proxy.websocket(websocket)
        except (HTTPException, httpx.HTTPError, OSError, TimeoutError):
            with contextlib.suppress(RuntimeError):
                await websocket.close(code=1013)

    return app
