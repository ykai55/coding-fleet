import asyncio
import contextlib
import hashlib
from http.cookiejar import CookieJar, DefaultCookiePolicy
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, WebSocketDisconnect
from starlette.responses import JSONResponse, StreamingResponse
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from .html_bridge import inject_bridge

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
       "transfer-encoding", "upgrade"}
RESERVED_COOKIES = {"platform_session", "platform_login", "__Host-platform_session", "__Host-platform_login",
                    "oc_ui_session"}


class NoCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False


class ClosingResponse(StreamingResponse):
    def __init__(self, upstream, headers):
        self.upstream = upstream
        super().__init__(upstream.aiter_raw(), status_code=upstream.status_code)
        self.raw_headers = headers

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.upstream.aclose()


class Proxy:
    def __init__(self, settings, controller):
        self.settings, self.controller = settings, controller
        self.client = httpx.AsyncClient(trust_env=False, follow_redirects=False,
            cookies=CookieJar(policy=NoCookies()),
            timeout=httpx.Timeout(connect=5, read=300, write=60, pool=5),
            limits=httpx.Limits(max_connections=settings.max_proxy_connections, max_keepalive_connections=32))
        self.cookies = {}
        self.locks = {}
        self.slots = asyncio.Semaphore(settings.max_proxy_connections)

    async def backend(self, uid):
        record = await self.controller.call("GET", f"/v1/instances/{uid}")
        if record.get("status") != "running":
            raise HTTPException(503, "实例尚未运行，请在 /fleet/ 启动后重试")
        url = record.get("backend_url", "")
        parsed = urlsplit(url)
        # The controller is the sole endpoint authority. Also constrain its answer
        # to the named per-instance DNS endpoint; never accept a client URL/IP.
        if (parsed.scheme != "http" or parsed.hostname != f"coding-user-{uid}"
                or parsed.port != self.settings.backend_port or parsed.path not in {"", "/"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise HTTPException(502, "实例地址不符合部署契约")
        password = record.get("backend_password")
        if not isinstance(password, str) or len(password) < 16:
            raise HTTPException(502, "实例认证配置不可用")
        return url.rstrip("/"), password

    async def cookie(self, uid, url, password, stale=None):
        generation = hashlib.sha256((url + "\0" + password).encode()).hexdigest()
        async with self.locks.setdefault(uid, asyncio.Lock()):
            cached = self.cookies.get(uid)
            if cached and cached[0] == generation and (stale is None or cached[1] != stale):
                return cached[1]
            response = await self.client.post(url + "/auth/session", json={"password": password},
                                              headers={"Host": urlsplit(url).netloc,
                                                       "X-Forwarded-Host": self.settings.authority,
                                                       "X-Forwarded-Proto": self.settings.scheme}, timeout=15)
            cookies = SimpleCookie()
            for line in response.headers.get_list("set-cookie"):
                cookies.load(line)
            port = urlsplit(self.settings.platform_origin).port
            name = f"oc_ui_session_{port}" if port is not None else "oc_ui_session"
            if name not in cookies:
                name = "oc_ui_session"  # V1 instances during rollout or rollback.
            if response.status_code != 200 or name not in cookies:
                raise HTTPException(503, "实例认证尚未就绪，请稍后重试")
            value = cookies[name].value
            if not value or any(c in value for c in "\r\n;"):
                raise HTTPException(502, "实例会话无效")
            header = name + "=" + value
            self.cookies[uid] = (generation, header)
            return header

    def request_headers(self, request, url, cookie, uid, websocket=False, content_length=None):
        connection = {s.strip().lower() for s in request.headers.get("connection", "").split(",")}
        stripped = HOP | connection | {"host", "cookie", "authorization", "forwarded", "origin", "content-length",
                                       "x-real-ip", "x-csrf-token"}
        app_document = not websocket and request.method == "GET" and request.url.path in {"/", "/index.html"}
        if app_document:
            stripped |= {"accept-encoding", "if-none-match", "if-modified-since", "range", "if-range"}
        result = [(k, v) for k, v in request.headers.items() if k.lower() not in stripped
                  and not k.lower().startswith(("x-forwarded-", "x-platform-", "sec-websocket-"))]
        app_cookies = []
        prefix = f"cf_{uid}_"
        for line in request.headers.getlist("cookie"):
            for part in line.split(";"):
                name, separator, value = part.strip().partition("=")
                if separator and name.startswith(prefix):
                    original = name[len(prefix):]
                    if original and original not in RESERVED_COOKIES and not original.startswith(("cf_", "oc_ui_session_")):
                        app_cookies.append(original + "=" + value)
        app_cookies.append(cookie)
        if not websocket:
            result.append(("host", urlsplit(url).netloc))
            if content_length is not None:
                result.append(("content-length", str(content_length)))
        if app_document:
            result.append(("accept-encoding", "identity"))
        result.extend([("cookie", "; ".join(app_cookies)),
                       ("x-forwarded-host", request.state.public_host),
                       ("x-forwarded-proto", self.settings.scheme),
                       ("x-forwarded-for", request.client.host if request.client else "unknown")])
        if request.headers.get("origin") and not websocket:
            result.append(("origin", request.state.public_origin))
        return result

    def response_headers(self, upstream, request, url, uid):
        connection = {s.strip().lower() for s in upstream.headers.get("connection", "").split(",")}
        result = []
        for key, value in upstream.headers.multi_items():
            lower = key.lower()
            if lower in HOP | connection or lower.startswith("access-control-"):
                continue
            if lower == "set-cookie":
                cookie = SimpleCookie()
                cookie.load(value)
                for name, morsel in cookie.items():
                    if name in RESERVED_COOKIES or name.startswith(("cf_", "oc_ui_session_")):
                        continue
                    namespaced = SimpleCookie()
                    namespaced[f"cf_{uid}_{name}"] = morsel.value
                    rewritten = namespaced[f"cf_{uid}_{name}"]
                    for attribute in ("path", "expires", "max-age", "httponly", "secure", "samesite"):
                        if morsel[attribute]:
                            rewritten[attribute] = morsel[attribute]
                    rewritten["domain"] = ""
                    if self.settings.secure:
                        rewritten["secure"] = True
                    result.append((b"set-cookie", rewritten.OutputString().encode("latin-1")))
                continue
            if lower == "location":
                target = urlsplit(value)
                if target.netloc:
                    if target.netloc == urlsplit(url).netloc and target.scheme in {"", "http"}:
                        value = request.state.public_origin + (target.path or "/") + ("?" + target.query if target.query else "")
                    elif target.netloc != request.state.public_host or target.scheme not in {"", self.settings.scheme}:
                        raise HTTPException(502, "实例返回了不受支持的跨来源跳转")
                elif target.scheme or value.startswith("\\"):
                    raise HTTPException(502, "实例返回了无效跳转")
            if lower in {"cache-control", "x-accel-buffering"}:
                continue
            result.append((key.encode("latin-1"), value.encode("latin-1")))
        result.extend([(b"cache-control", b"no-store"), (b"x-accel-buffering", b"no")])
        return result

    async def http(self, request):
        uid = request.state.account["id"]
        # Platform owns authentication. Do not forward browser-supplied passwords,
        # reset-auth, passkey enrollment, or backend session creation.
        path = request.url.path.lower()
        if path.startswith("/auth/") and path not in {"/auth/session", "/auth/url-token"}:
            raise HTTPException(403, "认证由平台统一管理")
        if path == "/auth/session" and request.method not in {"GET", "HEAD"}:
            raise HTTPException(403, "请使用 /fleet/logout 退出平台")
        lengths = request.headers.getlist("content-length")
        encodings = request.headers.getlist("transfer-encoding")
        if len(lengths) > 1 or (lengths and encodings):
            raise HTTPException(400, "请求体长度声明冲突")
        if encodings and (len(encodings) != 1 or encodings[0].lower().strip() != "chunked"):
            raise HTTPException(400, "请求体传输编码无效")
        length = None
        if lengths:
            value = lengths[0]
            if not value or any(char not in "0123456789" for char in value):
                raise HTTPException(400, "上传长度无效")
            normalized = value.lstrip("0") or "0"
            if len(normalized) > len(str(self.settings.upload_bytes)):
                raise HTTPException(413, "上传超过大小限制")
            length = int(normalized)
            if length > self.settings.upload_bytes:
                raise HTTPException(413, "上传超过大小限制")
        # HTTP/1 requests without either framing header have no message body.
        # HTTP/2 can carry a body without these headers; leave that case streaming.
        expected_length = length
        if length is None and not encodings and request.scope.get("http_version", "1.1").startswith("1."):
            expected_length = 0

        async def upload():
            size = 0
            async with asyncio.timeout(60):
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > self.settings.upload_bytes:
                        raise HTTPException(413, "上传超过大小限制")
                    if expected_length is not None and size > expected_length:
                        raise HTTPException(400, "请求体超过声明长度")
                    if chunk:
                        yield chunk
                if expected_length is not None and size != expected_length:
                    raise HTTPException(400, "请求体与声明长度不符")

        content = None
        if expected_length == 0:
            # Consume/validate the ASGI empty-body event without giving httpx an
            # async iterator: otherwise even empty GET/HEAD become chunked.
            async for _ in upload():
                pass
        else:
            content = upload()
        url, password = await self.backend(uid)
        cookie = await self.cookie(uid, url, password)
        raw = request.scope.get("raw_path", path.encode()).split(b"?", 1)[0]
        if not raw.startswith(b"/"):
            raise HTTPException(400, "路径无效")
        target = httpx.URL(url).copy_with(raw_path=raw + (b"?" + request.scope["query_string"] if request.scope["query_string"] else b""))

        upstream = None
        try:
            headers = self.request_headers(request, url, cookie, uid, content_length=length)
            upstream = await self.client.send(httpx.Request(request.method, target, headers=headers,
                                                            content=content), stream=True)
            if upstream.status_code == 401:
                await upstream.aclose()
                cookie = await self.cookie(uid, url, password, stale=cookie)
                if request.method not in {"GET", "HEAD"} or expected_length != 0:
                    return JSONResponse({"detail": "实例认证已刷新，请重试本次操作"}, 503, headers={"Retry-After": "1"})
                upstream = await self.client.send(httpx.Request(request.method, target,
                    headers=self.request_headers(request, url, cookie, uid, content_length=length)), stream=True)
                if upstream.status_code == 401:
                    raise HTTPException(503, "实例认证暂不可用，请稍后重试")
            headers = self.response_headers(upstream, request, url, uid)
            if (request.method == "GET" and request.url.path in {"/", "/index.html"}
                    and upstream.status_code == 200
                    and upstream.headers.get("content-type", "").split(";", 1)[0].strip().lower() == "text/html"
                    and "attachment" not in upstream.headers.get("content-disposition", "").lower()):
                return await inject_bridge(upstream, headers, request.state.public_origin)
            return ClosingResponse(upstream, headers)
        except BaseException:
            if upstream:
                await upstream.aclose()
            raise

    async def websocket(self, ws):
        uid = ws.state.account["id"]
        if ws.url.path.lower().startswith("/auth/"):
            await ws.close(code=4403)
            return
        url, password = await self.backend(uid)
        cookie = await self.cookie(uid, url, password)
        raw = ws.scope.get("raw_path", ws.url.path.encode()).split(b"?", 1)[0]
        target = httpx.URL(url).copy_with(scheme="ws", raw_path=raw +
            (b"?" + ws.scope["query_string"] if ws.scope["query_string"] else b""))
        protocols = ws.scope.get("subprotocols", [])
        upstream = None
        for attempt in range(2):
            try:
                upstream = await connect(str(target), origin=ws.state.public_origin,
                    additional_headers=self.request_headers(ws, url, cookie, uid, websocket=True),
                    subprotocols=protocols or None, open_timeout=10, close_timeout=2,
                    max_size=1048576, max_queue=8, write_limit=32768, proxy=None)
                break
            except InvalidStatus as error:
                if error.response.status_code == 401 and attempt == 0:
                    cookie = await self.cookie(uid, url, password, stale=cookie)
                else:
                    await ws.close(code=1013)
                    return
        if upstream is None:
            return
        tasks = []
        try:
            await ws.accept(subprotocol=upstream.subprotocol)

            async def downstream():
                while True:
                    message = await ws.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    await upstream.send(message.get("bytes") if message.get("bytes") is not None else message["text"])

            async def upstream_messages():
                async for message in upstream:
                    if isinstance(message, bytes):
                        await ws.send_bytes(message)
                    else:
                        await ws.send_text(message)

            tasks = [asyncio.create_task(downstream()), asyncio.create_task(upstream_messages())]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                with contextlib.suppress(ConnectionClosed, WebSocketDisconnect):
                    await task
            with contextlib.suppress(RuntimeError, OSError):
                await ws.close(code=1000)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await upstream.close()
