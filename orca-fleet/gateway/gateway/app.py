import asyncio
import contextlib
import json
import math
import re
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from argon2.exceptions import VerificationError
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from .config import ID, USERNAME, Settings
from .controller import Controller, public_record
from .proxy import Proxy
from .security import Boundary, one_cookie, valid_csrf
from .store import PASSWORDS, Store

SPA_PAGES = {"accounts"}
SPA_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; "
    "base-uri 'none'; frame-ancestors 'none'; object-src 'none'"
)
LOGIN_CSRF_PLACEHOLDER = "__FLEET_LOGIN_CSRF__"
RESERVED_ENV_PREFIXES = ("ORCA_", "FLEET_", "PLATFORM_", "CONTROLLER_", "XDG_")
RESERVED_ENV_KEYS = {
    "HOME", "USER", "LOGNAME", "SHELL", "PATH", "PORT", "HOST", "TMPDIR", "LANG", "LC_ALL",
    "NODE_OPTIONS", "LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH", "SSL_CERT_FILE", "SSL_CERT_DIR",
}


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


def validate_quotas(data):
    if set(data) - {"cpu", "memory_mb", "disk_gb", "env"}:
        raise HTTPException(422, "存在不支持的实例参数")
    for key, low, high in (("cpu", 0.1, 128), ("memory_mb", 128, 1048576), ("disk_gb", 1, 1048576)):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise HTTPException(422, "实例配额超出允许范围")
        if key != "cpu" and not isinstance(value, int):
            raise HTTPException(422, "内存和磁盘配额须为整数")
    result = {key: data[key] for key in ("cpu", "memory_mb", "disk_gb")}
    if "env" in data:
        env = data["env"]
        if not isinstance(env, dict) or len(env) > 128 or len(json.dumps(env).encode("utf-8")) > 65536:
            raise HTTPException(422, "环境变量须为 JSON 对象，最多 128 项、64 KiB")
        clean = {}
        for key, value in env.items():
            if (
                not isinstance(key, str)
                or not re.fullmatch(r"[A-Z_][A-Z0-9_]{0,127}", key)
                or not isinstance(value, str)
                or len(value.encode("utf-8")) > 8192
                or "\x00" in value
                or key.startswith(RESERVED_ENV_PREFIXES)
                or key in RESERVED_ENV_KEYS
            ):
                raise HTTPException(422, "环境变量名称、值无效或属于运行时保留变量")
            clean[key] = value
        result["env"] = clean
    return result


def create_app(settings=None, controller=None, admin_dist=None):
    settings = settings or Settings.from_env()
    admin_dist = Path(admin_dist or "/app/admin-dist").resolve()

    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(settings)
        app.state.controller = controller or Controller(settings)
        app.state.proxy = Proxy(settings, app.state.controller)
        app.state.password_slots = asyncio.Semaphore(2)
        app.state.user_locks = {}
        app.state.stats_cache = {}
        app.state.stats_locks = {}
        app.state.dummy_hash = await asyncio.to_thread(PASSWORDS.hash, "dummy-account-password")
        try:
            yield
        finally:
            await app.state.proxy.client.aclose()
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

    def cookie_kwargs(max_age=None, httponly=True, samesite="lax", session=True):
        kwargs = {"path": "/", "secure": settings.secure, "httponly": httponly, "samesite": samesite}
        if max_age is not None:
            kwargs["max_age"] = max_age
        if session and settings.session_cookie_domain:
            kwargs["domain"] = settings.session_cookie_domain
        return kwargs

    def set_session_cookie(response, token):
        response.set_cookie(settings.cookie, token, **cookie_kwargs(max_age=settings.session_seconds))

    def clear_session_cookie(response):
        response.delete_cookie(settings.cookie, **cookie_kwargs())

    def account(request, admin=False, write=False):
        user = app.state.store.session(one_cookie(request.headers, settings.cookie), settings.authority)
        if not user:
            raise HTTPException(401, "请先登录")
        if admin and not user["admin"]:
            raise HTTPException(403, "请在平台管理入口使用管理员账号操作")
        if write and not valid_csrf(user, request.headers.get("x-csrf-token")):
            raise HTTPException(403, "请求校验失败，请刷新页面")
        return user

    def user_public(user):
        return {
            **{key: user[key] for key in ("id", "username", "admin", "disabled", "created_at")},
            "server_address": settings.user_origin(user["username"]),
            "instance_url": settings.user_url(user["username"], "/"),
            "pair_url": settings.user_url(user["username"], "/pair"),
        }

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

    def own_destination(user, request):
        if request.state.host_kind == "user" and user["username"] == request.state.host_user:
            return "/"
        return "/fleet/"

    async def own_instance_running(user):
        try:
            record = await app.state.controller.call("GET", f"/v1/instances/{user['id']}")
        except HTTPException as error:
            if error.status_code == 404:
                return False
            raise
        return record.get("status") == "running"

    @app.get("/fleet/health")
    async def platform_health():
        return {"status": "ok"}

    @app.get("/fleet/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if request.state.account:
            return RedirectResponse(own_destination(account(request), request), 303)
        challenge = app.state.store.challenge(request.state.public_host)
        if challenge is None:
            raise HTTPException(429, "登录请求过多，请稍后重试")
        response = spa_shell(challenge)
        response.set_cookie(settings.login_cookie, challenge, **cookie_kwargs(max_age=600, samesite="strict", session=False))
        return response

    @app.get("/fleet/api/login-challenge")
    async def login_challenge(request: Request):
        challenge = app.state.store.challenge(request.state.public_host)
        if challenge is None:
            raise HTTPException(429, "登录请求过多，请稍后重试")
        response = JSONResponse({"csrf": challenge})
        response.set_cookie(settings.login_cookie, challenge, **cookie_kwargs(max_age=600, samesite="strict", session=False))
        return response

    @app.post("/fleet/login")
    async def login(request: Request):
        data = await body_json(request, 4096)
        challenge = one_cookie(request.headers, settings.login_cookie)
        supplied = data.get("csrf")
        if (
            not isinstance(supplied, str)
            or not challenge
            or supplied != challenge
            or not app.state.store.consume_challenge(challenge, request.state.public_host)
        ):
            raise HTTPException(403, "登录校验失败，请刷新登录页")
        username, password = data.get("username", ""), data.get("password", "")
        if not isinstance(username, str) or not isinstance(password, str) or len(username) > 64 or len(password) > 256:
            raise HTTPException(401, "账号或密码错误")
        ip = request.client.host if request.client else "unknown"
        if not app.state.store.rate_limit("ip:" + ip, 60) or not app.state.store.rate_limit("user:" + username.strip().lower(), 15):
            raise HTTPException(429, "登录尝试过多，请五分钟后重试")
        user = app.state.store.by_username(username.strip().lower())
        encoded = user["password_hash"] if user else app.state.dummy_hash
        try:
            async with app.state.password_slots:
                valid = await asyncio.to_thread(PASSWORDS.verify, encoded, password)
        except VerificationError:
            valid = False
        fresh = app.state.store.user(user["id"]) if user else None
        if not valid or not fresh or fresh["disabled"] or fresh["password_hash"] != encoded:
            raise HTTPException(401, "账号或密码错误")
        if request.state.account:
            app.state.store.revoke(family=request.state.account["family"])
        token = app.state.store.new_session(fresh["id"], settings.authority, settings.session_seconds)
        response = JSONResponse(
            {"redirect": own_destination(fresh, request), "account_id": fresh["id"]},
            headers={"Clear-Site-Data": '"cache", "storage"'},
        )
        set_session_cookie(response, token)
        response.delete_cookie(settings.login_cookie, **cookie_kwargs(httponly=True, samesite="strict", session=False))
        response.delete_cookie("orca_paired", path="/", secure=settings.secure, httponly=True, samesite="lax")
        return response

    @app.post("/fleet/logout")
    async def logout(request: Request):
        user = account(request, write=True)
        app.state.store.revoke(family=user["family"])
        response = JSONResponse({"redirect": "/fleet/login"}, headers={"Clear-Site-Data": '"cache", "storage"'})
        clear_session_cookie(response)
        response.delete_cookie("orca_paired", path="/", secure=settings.secure, httponly=True, samesite="lax")
        return response

    @app.get("/fleet/assets/{asset_path:path}")
    async def spa_asset(asset_path: str):
        return safe_asset(asset_path)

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

    @app.get("/fleet/{spa_page}")
    async def spa_page(request: Request, spa_page: str):
        if spa_page not in SPA_PAGES:
            raise HTTPException(404, "页面不存在")
        if not request.state.account:
            return RedirectResponse("/fleet/login", 303)
        account(request)
        return spa_shell()

    @app.get("/fleet/api/me")
    async def me(request: Request):
        user = account(request)
        return {**user_public(user), "csrf": user["csrf"]}

    @app.get("/fleet/api/system")
    async def system(request: Request):
        account(request)
        result = await app.state.controller.call("GET", "/v1/system")
        return {key: result.get(key) for key in ("quota_mode", "quota_enforced", "ready")}

    @app.get("/fleet/api/users")
    async def users(request: Request):
        account(request, admin=True)
        return [
            user_public(dict(row))
            for row in app.state.store.db.execute("SELECT * FROM users ORDER BY created_at")
        ]

    @app.post("/fleet/api/users", status_code=201)
    async def create_user(request: Request):
        account(request, admin=True, write=True)
        data = await body_json(request, 8192)
        username = data.get("username", "")
        if not isinstance(username, str):
            raise HTTPException(422, "用户名须为 3 至 32 位小写字母、数字或横线")
        username = username.strip().lower()
        if not USERNAME.fullmatch(username):
            raise HTTPException(422, "用户名须为 3 至 32 位小写字母、数字或横线，且以字母或数字开头")
        if not isinstance(data.get("admin", False), bool):
            raise HTTPException(422, "管理员标记须为布尔值")
        encoded = await hash_password(password_value(data))
        account(request, admin=True, write=True)
        try:
            user = app.state.store.create_user(username, encoded, data.get("admin", False))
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
        found = target(request, uid, admin=True, write=True)
        data = validate_quotas(await body_json(request, settings.json_bytes))
        payload = {
            "cpu": data["cpu"],
            "memory_mb": data["memory_mb"],
            "disk_gb": data["disk_gb"],
            "pairing_address": settings.user_origin(found["username"]),
        }
        if "env" in data:
            payload["env"] = data["env"]
        async with app.state.user_locks.setdefault(uid, asyncio.Lock()):
            result = await app.state.controller.call("PUT", f"/v1/instances/{uid}", payload)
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
            safe["status"] = (
                result.get("status")
                if result.get("status") in {"running", "stopped", "missing", "error", "starting", "created"}
                else "unknown"
            )
            app.state.stats_cache[uid] = (time.monotonic(), safe)
            return safe

    @app.get("/fleet/api/instances/{uid}/pairing")
    async def pairing(request: Request, uid: str):
        found = target(request, uid)
        return await app.state.proxy.pair_info(uid, settings.user_origin(found["username"]))

    @app.get("/fleet/api/instances/{uid}/mobile-pairing")
    async def mobile_pairing(request: Request, uid: str):
        found = target(request, uid)
        return await app.state.proxy.mobile_pair_info(uid, settings.user_origin(found["username"]))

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
            return public_record(record)

    @app.get("/pair")
    async def user_pair(request: Request):
        if request.state.host_kind != "user":
            raise HTTPException(404, "页面不存在")
        user = account(request)
        host_user = request.state.host_user
        if user["username"] != host_user and not user["admin"]:
            raise HTTPException(403, "请使用对应账号的服务器地址")
        found = app.state.store.by_username(host_user)
        if not found:
            raise HTTPException(404, "账号不存在")
        if found["disabled"]:
            raise HTTPException(403, "账号已禁用")
        info = await app.state.proxy.pair_info(found["id"], settings.user_origin(host_user))
        response = RedirectResponse(info["webClientUrl"], 302)
        response.set_cookie("orca_paired", "1", max_age=31536000, path="/", secure=settings.secure, httponly=True, samesite="lax")
        return response

    def set_proxy_target(state):
        is_dict = isinstance(state, dict)
        host_user = state["host_user"] if is_dict else state.host_user
        found = app.state.store.by_username(host_user)
        if not found:
            raise HTTPException(404, "账号不存在")
        if found["disabled"]:
            raise HTTPException(403, "账号已禁用")
        if is_dict:
            state["proxy_uid"] = found["id"]
            state["expected_origin"] = settings.user_origin(found["username"])
        else:
            state.proxy_uid = found["id"]
            state.expected_origin = settings.user_origin(found["username"])
        return found

    @app.api_route("/", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    async def root(request: Request):
        if request.state.host_kind == "platform":
            if request.method in {"GET", "HEAD"}:
                if not request.state.account:
                    return RedirectResponse("/fleet/login", 303)
                return RedirectResponse("/fleet/", 303)
            raise HTTPException(404, "页面不存在")
        set_proxy_target(request.state)
        return await app.state.proxy.http(request)

    @app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    async def proxy_http(request: Request, path: str):
        if path == "fleet" or path.startswith("fleet/"):
            raise HTTPException(404, "页面不存在")
        if request.state.host_kind == "platform":
            raise HTTPException(404, "页面不存在")
        set_proxy_target(request.state)
        return await app.state.proxy.http(request)

    @app.websocket("/{path:path}")
    async def proxy_ws(websocket: WebSocket, path: str):
        try:
            if websocket.scope["state"].get("host_kind") != "user":
                await websocket.close(code=4404)
                return
            set_proxy_target(websocket.scope["state"])
            await app.state.proxy.websocket(websocket)
        except (HTTPException, httpx.HTTPError, OSError, TimeoutError):
            with contextlib.suppress(RuntimeError):
                await websocket.close(code=1013)

    return app
