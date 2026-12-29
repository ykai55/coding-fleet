import asyncio
import base64
import contextlib
import json
import urllib.parse
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

import httpx
import qrcode
import qrcode.image.svg
from fastapi import HTTPException, WebSocketDisconnect
from starlette.responses import StreamingResponse
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
    "transfer-encoding", "upgrade",
}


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
        self.client = httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(connect=5, read=300, write=60, pool=5),
            limits=httpx.Limits(
                max_connections=settings.max_proxy_connections,
                max_keepalive_connections=32,
            ),
        )
        self.slots = asyncio.Semaphore(settings.max_proxy_connections)
        self.reserved_cookies = {
            settings.cookie, settings.login_cookie, "orca_session", "orca_login",
            "orca_paired", "__Host-orca_session", "__Host-orca_login",
        }

    async def record(self, uid):
        return await self.controller.call("GET", f"/v1/instances/{uid}")

    async def backend(self, uid, expected_origin):
        record = await self.record(uid)
        if record.get("status") != "running":
            raise HTTPException(503, "实例尚未运行，请在管理台启动后重试")
        url = record.get("backend_url", "")
        parsed = urlsplit(url)
        if (
            parsed.scheme != "http"
            or parsed.hostname != f"orca-user-{uid}"
            or parsed.port != self.settings.backend_port
            or parsed.path not in {"", "/"}
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise HTTPException(502, "实例地址不符合部署契约")
        if str(record.get("pairing_address", "")).rstrip("/") != expected_origin.rstrip("/"):
            raise HTTPException(502, "实例服务器地址已变化，请联系管理员重建实例")
        return record, url.rstrip("/")

    async def pair_info(self, uid, expected_origin):
        record = await self.record(uid)
        if record.get("status") != "running":
            raise HTTPException(503, "实例尚未运行，请先启动实例")
        if str(record.get("pairing_address", "")).rstrip("/") != expected_origin.rstrip("/"):
            raise HTTPException(502, "实例服务器地址已变化，请联系管理员重建实例")
        pair_url = record.get("pair_url", "")
        parsed = urlsplit(pair_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname != f"orca-user-{uid}"
            or parsed.port != self.settings.pair_port
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise HTTPException(502, "配对服务地址不符合部署契约")
        token = record.get("pair_token")
        if not isinstance(token, str) or len(token) < 32:
            raise HTTPException(502, "实例配对配置不可用")
        try:
            response = await self.client.get(
                pair_url.rstrip("/") + "/pair",
                headers={"X-Orca-Pair-Token": token, "Host": parsed.netloc},
                timeout=60,
            )
        except httpx.HTTPError:
            raise HTTPException(503, "配对服务尚未就绪，请稍后重试") from None
        try:
            if response.status_code != 302:
                raise HTTPException(503, "配对服务尚未就绪，请稍后重试")
            location = response.headers.get("location")
            if not location or not location.startswith(expected_origin.rstrip("/") + "/"):
                raise HTTPException(502, "配对服务返回了意外的地址")
            if "#pairing=" not in location:
                raise HTTPException(502, "配对服务返回了无效链接")
            pairing_url = urllib.parse.unquote(location.split("#pairing=", 1)[1])
            device_id, endpoint = None, None
            try:
                code = urllib.parse.parse_qs(urllib.parse.urlsplit(pairing_url).query).get("code", [""])[0]
                raw = code + "=" * ((4 - len(code) % 4) % 4)
                payload = json.loads(base64.urlsafe_b64decode(raw))
                device_id = payload.get("pairedDeviceId")
                endpoint = payload.get("endpoint")
            except Exception:
                pass
            return {
                "pairingUrl": pairing_url,
                "webClientUrl": location,
                "endpoint": endpoint,
                "deviceId": device_id,
                "serverAddress": expected_origin.rstrip("/"),
            }
        finally:
            await response.aclose()

    async def mobile_pair_info(self, uid, expected_origin):
        record = await self.record(uid)
        if record.get("status") != "running":
            raise HTTPException(503, "实例尚未运行，请先启动实例")
        if str(record.get("pairing_address", "")).rstrip("/") != expected_origin.rstrip("/"):
            raise HTTPException(502, "实例服务器地址已变化，请联系管理员重建实例")
        pair_url = record.get("pair_url", "")
        parsed = urlsplit(pair_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname != f"orca-user-{uid}"
            or parsed.port != self.settings.pair_port
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise HTTPException(502, "配对服务地址不符合部署契约")
        token = record.get("pair_token")
        if not isinstance(token, str) or len(token) < 32:
            raise HTTPException(502, "实例配对配置不可用")
        try:
            response = await self.client.get(
                pair_url.rstrip("/") + "/pair/mobile",
                headers={"X-Orca-Pair-Token": token, "Host": parsed.netloc},
                timeout=60,
            )
        except httpx.HTTPError:
            raise HTTPException(503, "手机配对服务尚未就绪，请稍后重试") from None
        try:
            if response.status_code != 200:
                raise HTTPException(503, "手机配对服务尚未就绪，请稍后重试")
            try:
                payload = response.json()
                result = payload.get("result") if isinstance(payload, dict) else None
            except ValueError:
                result = None
            if not isinstance(result, dict):
                raise HTTPException(502, "手机配对服务返回了无效数据")
            pairing_url = result.get("pairingUrl")
            endpoint = result.get("endpoint")
            expected_ws = ("wss://" if expected_origin.startswith("https://") else "ws://") + expected_origin.split("://", 1)[1].rstrip("/")
            if (
                not isinstance(pairing_url, str)
                or not pairing_url.startswith("orca://pair?code=")
                or endpoint != expected_ws
                or result.get("scope") != "mobile"
            ):
                raise HTTPException(502, "手机配对服务返回了无效链接")
            svg = qrcode.make(
                pairing_url,
                image_factory=qrcode.image.svg.SvgPathImage,
                box_size=12,
                border=2,
            ).to_string(encoding="unicode")
            qr_data_url = "data:image/svg+xml;charset=utf-8," + urllib.parse.quote(svg)
            return {
                "pairingUrl": pairing_url,
                "endpoint": endpoint,
                "deviceId": result.get("deviceId"),
                "connectionMode": result.get("connectionMode"),
                "qrDataUrl": qr_data_url,
                "serverAddress": expected_origin.rstrip("/"),
            }
        finally:
            await response.aclose()

    def request_headers(self, request, url, uid, websocket=False, content_length=None):
        connection = {s.strip().lower() for s in request.headers.get("connection", "").split(",")}
        stripped = HOP | connection | {
            "host", "cookie", "authorization", "forwarded", "origin", "content-length",
            "x-real-ip", "x-csrf-token",
        }
        result = [
            (k, v)
            for k, v in request.headers.items()
            if k.lower() not in stripped
            and not k.lower().startswith(("x-forwarded-", "x-platform-", "sec-websocket-"))
        ]
        app_cookies = []
        for line in request.headers.getlist("cookie"):
            for part in line.split(";"):
                name, separator, value = part.strip().partition("=")
                if separator and name and name not in self.reserved_cookies and not name.startswith("cf_"):
                    app_cookies.append(name + "=" + value)
        if not websocket:
            result.append(("host", request.state.public_host))
            if content_length is not None:
                result.append(("content-length", str(content_length)))
        result.extend(
            [
                ("x-forwarded-host", request.state.public_host),
                ("x-forwarded-proto", self.settings.scheme),
                ("x-forwarded-port", str(self.settings.port or (443 if self.settings.secure else 80))),
                ("x-forwarded-for", request.client.host if request.client else "unknown"),
            ]
        )
        if app_cookies:
            result.append(("cookie", "; ".join(app_cookies)))
        if request.headers.get("origin") and not websocket:
            result.append(("origin", request.state.public_origin))
        return result

    def response_headers(self, upstream, request, url):
        connection = {s.strip().lower() for s in upstream.headers.get("connection", "").split(",")}
        result = []
        for key, value in upstream.headers.multi_items():
            lower = key.lower()
            if lower in HOP | connection or lower.startswith("access-control-"):
                continue
            if lower == "set-cookie":
                cookie = SimpleCookie()
                try:
                    cookie.load(value)
                except Exception:
                    continue
                for name, morsel in cookie.items():
                    if name in self.reserved_cookies:
                        continue
                    namespaced = SimpleCookie()
                    namespaced[name] = morsel.value
                    rewritten = namespaced[name]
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
                        value = request.state.public_origin + (target.path or "/") + (
                            "?" + target.query if target.query else ""
                        )
                    elif target.netloc != request.state.public_host or target.scheme not in {"", self.settings.scheme}:
                        raise HTTPException(502, "实例返回了不受支持的跨来源跳转")
                elif target.scheme or value.startswith("\\"):
                    raise HTTPException(502, "实例返回了无效跳转")
            if lower == "x-accel-buffering":
                continue
            result.append((key.encode("latin-1"), value.encode("latin-1")))
        return result

    async def http(self, request):
        uid = request.state.proxy_uid
        expected_origin = request.state.expected_origin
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
            async for _ in upload():
                pass
        else:
            content = upload()
        _, url = await self.backend(uid, expected_origin)
        path = request.scope.get("raw_path", request.url.path.encode()).split(b"?", 1)[0]
        if not path.startswith(b"/"):
            raise HTTPException(400, "路径无效")
        target = httpx.URL(url).copy_with(
            raw_path=path + (b"?" + request.scope["query_string"] if request.scope["query_string"] else b"")
        )
        upstream = None
        try:
            headers = self.request_headers(request, url, uid, content_length=length)
            upstream = await self.client.send(
                httpx.Request(request.method, target, headers=headers, content=content),
                stream=True,
            )
            headers = self.response_headers(upstream, request, url)
            return ClosingResponse(upstream, headers)
        except BaseException:
            if upstream:
                await upstream.aclose()
            raise

    async def websocket(self, ws):
        uid = ws.scope["state"]["proxy_uid"]
        expected_origin = ws.scope["state"]["expected_origin"]
        public_origin = ws.scope["state"]["public_origin"]
        _, url = await self.backend(uid, expected_origin)
        raw = ws.scope.get("raw_path", ws.url.path.encode()).split(b"?", 1)[0]
        target = httpx.URL(url).copy_with(
            scheme="ws",
            raw_path=raw + (b"?" + ws.scope["query_string"] if ws.scope["query_string"] else b""),
        )
        protocols = ws.scope.get("subprotocols", [])
        upstream = None
        try:
            upstream = await connect(
                str(target),
                origin=public_origin,
                additional_headers=self.request_headers(ws, url, uid, websocket=True),
                subprotocols=protocols or None,
                open_timeout=10,
                close_timeout=2,
                max_size=8 * 1024 * 1024,
                max_queue=16,
                write_limit=65536,
                proxy=None,
            )
        except Exception:
            await ws.close(code=1013)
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
            if upstream is not None:
                await upstream.close()
