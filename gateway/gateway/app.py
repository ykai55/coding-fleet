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
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .config import ID, Settings
from .controller import Controller, public_record
from .logging_config import install_logging_filters
from .proxy import Proxy
from .security import Boundary, one_cookie, valid_csrf
from .store import PASSWORDS, Store
from .ui import page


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
    if not isinstance(value, str) or not 12 <= len(value) <= 256:
        raise HTTPException(422, "密码长度须为 12 至 256 个字符")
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
                or key in {"HOME", "USER", "LOGNAME", "SHELL", "PATH", "PORT", "HOST", "CONFIG_DIR",
                    "NODE_OPTIONS", "BUN_OPTIONS", "LD_PRELOAD", "LD_LIBRARY_PATH", "OPENCODE_CONFIG",
                    "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR", "OPENCODE_SERVER_PASSWORD",
                    "OPENCODE_SERVER_USERNAME", "OPENCODE_PORT", "OPENCODE_HOST", "OPENCODE_BIN_PATH",
                    "OPENCODE_DISABLE_DEFAULT_PLUGINS"}):
            raise HTTPException(422, "环境变量名称、值无效或属于运行时保留变量")
    return data


def create_app(settings=None, controller=None):
    install_logging_filters()
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(settings)
        app.state.controller = controller or Controller(settings)
        app.state.proxy = Proxy(settings, app.state.controller)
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
            return "/_platform/?notice=missing" if error.status_code == 404 else "/_platform/"
        if record.get("status") == "running":
            return "/"
        return "/_platform/?notice=stopped"

    @app.get("/_platform/health")
    async def platform_health():
        return {"status": "ok"}

    @app.get("/_platform/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if request.state.account:
            return RedirectResponse(await own_destination(account(request)), 303)
        challenge = app.state.store.challenge(request.state.public_host)
        if challenge is None:
            raise HTTPException(429, "登录请求过多，请稍后重试")
        response = page(login=True, csrf=challenge)
        response.set_cookie(settings.login_cookie, challenge, max_age=600, httponly=True,
                            secure=settings.secure, samesite="strict", path="/")
        return response

    @app.post("/_platform/login")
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

    @app.post("/_platform/logout")
    async def logout(request: Request):
        user = account(request, write=True)
        app.state.store.revoke(family=user["family"])
        response = JSONResponse({"redirect": "/_platform/login"},
                                headers={"Clear-Site-Data": '"cache", "storage"'})
        response.delete_cookie(settings.cookie, path="/", secure=settings.secure, httponly=True, samesite="lax")
        return response

    @app.get("/_platform/assets/ui.js")
    async def script():
        return Response(Path(__file__).with_name("ui.js").read_text(), media_type="application/javascript")

    @app.get("/_platform/assets/ui.css")
    async def style():
        return Response(Path(__file__).with_name("ui.css").read_text(), media_type="text/css")

    @app.get("/_platform/assets/auth-transition.js")
    async def auth_transition():
        return Response(Path(__file__).with_name("auth-transition.js").read_text(), media_type="application/javascript")

    @app.get("/_platform/bridge.js")
    async def bridge():
        return Response(Path(__file__).with_name("bridge.js").read_text(), media_type="application/javascript")

    @app.get("/_platform/bridge.css")
    async def bridge_style():
        return Response(Path(__file__).with_name("bridge.css").read_text(), media_type="text/css")

    @app.get("/_platform/api/session")
    async def session_status(request: Request):
        user = account(request)
        return {"authenticated": True, "account_id": user["id"]}

    @app.get("/_platform")
    @app.get("/_platform/")
    async def management(request: Request):
        if not request.state.account:
            return RedirectResponse("/_platform/login", 303)
        user = account(request)
        return page(user=user_public(user), csrf=user["csrf"], setup=request.query_params.get("notice", ""),
                    admin=bool(user["admin"]), instance_url=settings.platform_origin + "/")

    @app.get("/_platform/api/me")
    async def me(request: Request):
        user = account(request)
        return {**user_public(user), "csrf": user["csrf"], "instance_url": settings.platform_origin + "/"}

    @app.get("/_platform/api/system")
    async def system(request: Request):
        account(request)
        result = await app.state.controller.call("GET", "/v1/system")
        return {key: result.get(key) for key in ("quota_mode", "quota_enforced", "ready")}

    @app.get("/_platform/api/users")
    async def users(request: Request):
        account(request, admin=True)
        return [user_public(dict(row)) for row in app.state.store.db.execute("SELECT * FROM users ORDER BY created_at")]

    @app.post("/_platform/api/users", status_code=201)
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

    @app.post("/_platform/api/users/{uid}/disable")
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

    @app.post("/_platform/api/users/{uid}/password")
    async def reset_password(request: Request, uid: str):
        target(request, uid, admin=True, write=True)
        data = await body_json(request, 4096)
        encoded = await hash_password(password_value(data))
        account(request, admin=True, write=True)
        app.state.store.db.execute("UPDATE users SET password_hash=? WHERE id=?", (encoded, uid))
        app.state.store.revoke(uid=uid)
        return {"reset": True}

    @app.get("/_platform/api/instances/{uid}")
    async def instance(request: Request, uid: str):
        target(request, uid)
        try:
            return public_record(await app.state.controller.call("GET", f"/v1/instances/{uid}"))
        except HTTPException as error:
            if error.status_code == 404:
                return {"id": uid, "status": "missing"}
            raise

    @app.put("/_platform/api/instances/{uid}")
    async def configure(request: Request, uid: str):
        target(request, uid, admin=True, write=True)
        data = quotas(await body_json(request, settings.json_bytes))
        async with app.state.user_locks.setdefault(uid, asyncio.Lock()):
            result = await app.state.controller.call("PUT", f"/v1/instances/{uid}", data)
            app.state.stats_cache.pop(uid, None)
            return public_record(result)

    @app.get("/_platform/api/instances/{uid}/stats")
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

    @app.post("/_platform/api/instances/{uid}/{action}")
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

    @app.get("/_platform/api/releases")
    async def releases(request: Request):
        account(request, admin=True)
        data = await app.state.controller.call("GET", "/v1/releases")
        return {"current": data.get("current"), "releases": [
            {k: item.get(k) for k in ("id", "created_at")} for item in data.get("releases", [])]}

    @app.post("/_platform/api/releases", status_code=201)
    async def publish(request: Request):
        account(request, admin=True, write=True)
        data = await body_json(request, settings.json_bytes)
        if (set(data) - {"id", "config", "rules", "skills"} or not isinstance(data.get("id"), str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", data["id"]) or data["id"] == "current"
                or any(not isinstance(data.get(k, {}), dict) for k in ("config", "rules", "skills"))):
            raise HTTPException(422, "公共版本 JSON 结构无效")
        await app.state.controller.call("POST", "/v1/releases", data)
        return {"id": data["id"]}

    @app.post("/_platform/api/releases/{release_id}/activate")
    async def activate(request: Request, release_id: str):
        account(request, admin=True, write=True)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", release_id) or release_id == "current":
            raise HTTPException(422, "版本名称无效")
        await app.state.controller.call("POST", f"/v1/releases/{release_id}/activate")
        return {"current": release_id}

    @app.get("/")
    async def root(request: Request):
        if not request.state.account:
            return RedirectResponse("/_platform/login", 303)
        destination = await own_destination(account(request))
        if destination == "/":
            return await app.state.proxy.http(request)
        return RedirectResponse(destination, 303)

    @app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    async def proxy_http(request: Request, path: str):
        if path == "_platform" or path.startswith("_platform/"):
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
