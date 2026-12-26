import asyncio
import contextlib
import secrets

from starlette.datastructures import Headers
from starlette.responses import JSONResponse, RedirectResponse


def one_cookie(headers, name):
    values = [part.strip().partition("=")[2] for line in headers.getlist("cookie")
              for part in line.split(";") if part.strip().partition("=")[0] == name]
    return values[0] if len(values) == 1 else None


class Boundary:
    """Pure ASGI boundary for host routing, origin checks, session authority and proxy revocation."""

    def __init__(self, app, settings, state):
        self.app, self.settings, self.state = app, settings, state

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        ws = scope["type"] == "websocket"

        async def reject(code, detail):
            if ws:
                await send({"type": "websocket.close", "code": 4403})
            else:
                await JSONResponse({"detail": detail}, code, headers={"Cache-Control": "no-store"})(scope, receive, send)

        hosts = headers.getlist("host")
        try:
            if len(hosts) != 1:
                raise ValueError()
            kind, host_user, canonical_host = self.settings.route_host(hosts[0])
        except ValueError:
            return await reject(421, "不接受此主机名")

        origin = f"{self.settings.scheme}://{canonical_host}"
        platform_path = scope["path"] == "/fleet" or scope["path"].startswith("/fleet/")
        unsafe = scope.get("method", "GET") not in {"GET", "HEAD", "OPTIONS"}
        origins = headers.getlist("origin")
        if ws:
            # Native Orca clients normally omit Origin; browsers send it and must match exactly.
            if origins and origins != [origin]:
                return await reject(403, "请求来源校验失败")
        elif (unsafe or origins) and origins != [origin]:
            return await reject(403, "请求来源校验失败")
        if headers.get("sec-fetch-site") in {"cross-site", "same-site"} and headers.get("sec-fetch-mode") != "navigate":
            return await reject(403, "禁止跨来源子资源访问")

        token = one_cookie(headers, self.settings.cookie)
        account = self.state.store.session(token, self.settings.authority)
        scope.setdefault("state", {})
        scope["state"].update(
            account=account,
            public_host=canonical_host,
            public_origin=origin,
            host_kind=kind,
            host_user=host_user,
        )

        # /pair is an application route on user hosts; everything else outside /fleet is proxied
        # only on per-user subdomains. The platform host serves only the admin SPA/API.
        proxy = kind == "user" and not platform_path and scope["path"] != "/pair"
        if proxy:
            target = self.state.store.by_username(host_user)
            if target is None:
                return await reject(404, "账号不存在")
            if target.get("disabled"):
                return await reject(403, "账号已禁用")
            if account is None:
                if not ws:
                    if scope.get("method") == "GET" and "text/html" in headers.get("accept", ""):
                        return await RedirectResponse("/fleet/login", 303)(scope, receive, send)
                    return await reject(401, "登录已失效，请打开 /fleet/login 重新登录")
                # Desktop Orca clients authenticate with their own Orca device token inside the WebSocket protocol.
            elif account["username"] != host_user and not account["admin"]:
                return await reject(403, "请使用对应账号的服务器地址")
            if (
                account is not None
                and not ws
                and scope["path"] == "/"
                and scope.get("method") in {"GET", "HEAD"}
                and "text/html" in headers.get("accept", "")
                and one_cookie(headers, "orca_paired") != "1"
            ):
                return await RedirectResponse("/pair", 303)(scope, receive, send)
        if ws and not proxy:
            return await reject(403, "此路径不支持连接")

        started, ended = False, False

        async def secured_send(message):
            nonlocal started, ended
            if message["type"] == "http.response.start":
                started = True
                response_headers = list(message.get("headers", []))
                names = {key.lower() for key, value in response_headers}
                for key, value in (
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"same-origin"),
                    (b"x-frame-options", b"SAMEORIGIN"),
                ):
                    if key not in names:
                        response_headers.append((key, value))
                if not proxy and b"cache-control" not in names:
                    response_headers.append((b"cache-control", b"no-store"))
                if self.settings.secure:
                    response_headers.append((b"strict-transport-security", b"max-age=31536000"))
                message = {**message, "headers": response_headers}
            elif message["type"] == "websocket.accept":
                started = True
            elif message["type"] == "websocket.close" or (
                message["type"] == "http.response.body" and not message.get("more_body")
            ):
                ended = True
            await send(message)

        if not proxy:
            return await self.app(scope, receive, secured_send)

        async def watch():
            while self.state.store.session(token, self.settings.authority):
                await asyncio.sleep(0.5)

        async def bounded_proxy():
            try:
                await asyncio.wait_for(self.state.proxy.slots.acquire(), timeout=1)
            except TimeoutError:
                return await reject(503, "连接数量已达上限，请稍后重试")
            try:
                await self.app(scope, receive, secured_send)
            finally:
                self.state.proxy.slots.release()

        if not account:
            return await bounded_proxy()
        operation = asyncio.create_task(bounded_proxy())
        revocation = asyncio.create_task(watch())
        try:
            done, _ = await asyncio.wait({operation, revocation}, return_when=asyncio.FIRST_COMPLETED)
            if operation in done:
                await operation
            else:
                operation.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await operation
                if not ended:
                    with contextlib.suppress(OSError, RuntimeError):
                        if ws:
                            await send({"type": "websocket.close", "code": 4401, "reason": "登录已失效"})
                        elif started:
                            await send({"type": "http.response.body", "body": b"", "more_body": False})
                        else:
                            await reject(401, "登录已失效")
        finally:
            for task in (operation, revocation):
                task.cancel()
            await asyncio.gather(operation, revocation, return_exceptions=True)


def valid_csrf(account, supplied):
    return bool(account and supplied and secrets.compare_digest(account["csrf"], supplied))
