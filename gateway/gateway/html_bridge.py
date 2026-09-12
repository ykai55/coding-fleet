import asyncio
import secrets
import zlib
from email.message import Message
from html import escape
from html.parser import HTMLParser

from fastapi import HTTPException
from starlette.responses import Response

MAX_HTML_BYTES = 2 * 1024 * 1024


def bridge_policy(policy, nonce, origin):
    """Authorize only the bridge script/probe, retaining existing CSP restrictions."""
    policies = []
    for item in policy.split(","):
        directives = [part.split() for part in item.split(";") if part.strip()]
        existing = {}
        for parts in directives:
            existing.setdefault(parts[0].lower(), parts[1:])
        for name in ("script-src", "script-src-elem", "style-src", "style-src-elem", "connect-src"):
            fallback = existing.get("script-src", existing.get("default-src")) if name == "script-src-elem" else existing.get("default-src")
            if name == "style-src-elem":
                fallback = existing.get("style-src", existing.get("default-src"))
            sources = existing.get(name, fallback)
            if sources is None:
                continue
            if name == "connect-src":
                additions = [origin + "/_platform/api/session", origin + "/_platform/api/me",
                             origin + "/_platform/logout"]
            elif name.startswith("style-src"):
                additions = [origin + "/_platform/bridge.css"]
            elif any(source.startswith(("'nonce-", "'sha256-", "'sha384-", "'sha512-")) or source == "'strict-dynamic'" for source in sources):
                additions = [f"'nonce-{nonce}'"]
            else:
                # Adding a nonce to an unsafe-inline policy would disable the
                # application's existing inline scripts. Use the exact URL there.
                additions = [origin + "/_platform/bridge.js"]
            allowed = [source for source in sources if source != "'none'"]
            for addition in additions:
                if addition not in allowed:
                    allowed.append(addition)
            for parts in directives:
                if parts[0].lower() == name:
                    parts[1:] = allowed
                    break
            else:
                directives.append([name, *allowed])
        policies.append("; ".join(" ".join(parts) for parts in directives))
    return ", ".join(policies)


class BridgeHTML(HTMLParser):
    def __init__(self, document, nonce, origin):
        super().__init__(convert_charrefs=False)
        self.document, self.nonce, self.origin = document, nonce, origin
        self.lines = [0] + [index + 1 for index, char in enumerate(document) if char == "\n"]
        self.edits = []
        self.insertion = len(document)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "meta" and (values.get("http-equiv") or "").lower() == "content-security-policy":
            line, column = self.getpos()
            start = self.lines[line - 1] + column
            policy = bridge_policy(values.get("content") or "", self.nonce, self.origin)
            replacement = '<meta http-equiv="Content-Security-Policy" content="' + escape(policy, quote=True) + '">'
            self.edits.append((start, start + len(self.get_starttag_text()), replacement))

    def handle_endtag(self, tag):
        if tag == "head" and self.insertion == len(self.document):
            line, column = self.getpos()
            self.insertion = self.lines[line - 1] + column

    def inject(self):
        self.feed(self.document)
        self.close()
        assets = (f'<link rel="stylesheet" href="{escape(self.origin, quote=True)}/_platform/bridge.css">'
                  f'<script nonce="{self.nonce}" src="{escape(self.origin, quote=True)}/_platform/bridge.js" defer></script>')
        self.edits.append((self.insertion, self.insertion, assets))
        document = self.document
        for start, end, replacement in sorted(self.edits, reverse=True):
            document = document[:start] + replacement + document[end:]
        return document


async def inject_bridge(upstream, headers, origin):
    """Bound both wire and decoded HTML; non-HTML and streams never enter here."""
    encoding = upstream.headers.get("content-encoding", "identity").lower().strip()
    if encoding not in {"identity", "gzip", "deflate"}:
        raise HTTPException(502, "实例首页使用了不支持的压缩格式")
    content_type = Message()
    content_type["content-type"] = upstream.headers.get("content-type", "text/html")
    if content_type.get_content_charset("utf-8").lower() not in {"utf-8", "utf8", "us-ascii"}:
        raise HTTPException(502, "实例首页须使用 UTF-8 编码")
    decoder = zlib.decompressobj(31 if encoding == "gzip" else 15) if encoding != "identity" else None
    body, wire_bytes = bytearray(), 0
    try:
        async with asyncio.timeout(15):
            async for chunk in upstream.aiter_raw():
                wire_bytes += len(chunk)
                if wire_bytes > MAX_HTML_BYTES:
                    raise HTTPException(502, "实例首页超过大小限制")
                body.extend(decoder.decompress(chunk, MAX_HTML_BYTES + 1 - len(body)) if decoder else chunk)
                if len(body) > MAX_HTML_BYTES:
                    raise HTTPException(502, "实例首页超过大小限制")
            if decoder and (not decoder.eof or decoder.unused_data):
                raise HTTPException(502, "实例首页压缩内容无效")
        document = body.decode("utf-8")
    except (zlib.error, UnicodeError):
        raise HTTPException(502, "实例首页编码无效") from None
    except TimeoutError:
        raise HTTPException(504, "读取实例首页超时") from None
    finally:
        await upstream.aclose()
    nonce = secrets.token_urlsafe(24)
    content = BridgeHTML(document, nonce, origin).inject().encode("utf-8")
    response = Response(content, status_code=upstream.status_code)
    response.raw_headers = []
    for key, value in headers:
        lower = key.lower()
        if lower in {b"content-length", b"content-encoding", b"etag", b"last-modified", b"content-md5", b"digest", b"content-digest", b"repr-digest", b"accept-ranges"}:
            continue
        if lower in {b"content-security-policy", b"content-security-policy-report-only"}:
            value = bridge_policy(value.decode("latin-1"), nonce, origin).encode("latin-1")
        response.raw_headers.append((key, value))
    response.raw_headers.append((b"content-length", str(len(content)).encode()))
    return response
