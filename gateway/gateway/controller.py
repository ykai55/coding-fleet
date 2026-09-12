import json

import httpx
from fastapi import HTTPException


class Controller:
    def __init__(self, settings):
        if not settings.controller_token:
            raise ValueError("CONTROLLER_TOKEN is required")
        self.client = httpx.AsyncClient(base_url=settings.controller_url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.controller_token}"},
            timeout=httpx.Timeout(connect=5, read=180, write=180, pool=5), trust_env=False, follow_redirects=False,
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16))

    async def call(self, method, path, data=None, response_limit=2 * 1024 * 1024):
        try:
            request = self.client.build_request(method, path, json=data)
            response = await self.client.send(request, stream=True)
        except httpx.HTTPError:
            raise HTTPException(503, "实例控制服务暂不可用，请稍后重试") from None
        try:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > response_limit:
                    raise HTTPException(502, "实例控制服务响应超过大小限制")
                body.extend(chunk)
            if response.status_code >= 300:
                code = response.status_code if response.status_code in {400, 404, 409, 413, 422, 429, 503} else 502
                detail = "实例控制操作失败，请检查参数或联系管理员查看控制服务日志"
                try:
                    diagnostic = json.loads(body)
                    fields = diagnostic.get("detail") if isinstance(diagnostic, dict) else None
                    if isinstance(fields, list):
                        safe = []
                        allowed = {"body", "id", "revision", "release", "config", "rules", "skills",
                                   "format", "data", "files", "provider", "key", "cpu", "memory_mb",
                                   "disk_gb", "env", "username", "password", "admin", "activate", "publish"}
                        for item in fields[:16]:
                            if not isinstance(item, dict) or not isinstance(item.get("loc"), list):
                                continue
                            location = [part for part in item["loc"][:8]
                                        if isinstance(part, int) or part in allowed]
                            if location:
                                safe.append({"loc": location, "msg": "字段无效", "type": "value_error"})
                        if safe:
                            detail = safe
                except ValueError:
                    pass
                raise HTTPException(code, detail)
            try:
                return json.loads(body)
            except ValueError:
                raise HTTPException(502, "实例控制服务返回无效数据") from None
        finally:
            await response.aclose()


def public_record(record):
    return {key: record.get(key) for key in
            ("id", "status", "cpu", "memory_mb", "disk_gb", "applied_release", "image")}
