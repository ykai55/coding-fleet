import httpx
from fastapi import HTTPException


class Controller:
    def __init__(self, settings):
        if not settings.controller_token:
            raise ValueError("CONTROLLER_TOKEN is required")
        self.client = httpx.AsyncClient(base_url=settings.controller_url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.controller_token}"},
            timeout=httpx.Timeout(120, connect=5), trust_env=False, follow_redirects=False,
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16))

    async def call(self, method, path, data=None):
        try:
            response = await self.client.request(method, path, json=data)
        except httpx.HTTPError:
            raise HTTPException(503, "实例控制服务暂不可用，请稍后重试") from None
        if response.status_code >= 300:
            # Controller diagnostics may contain env/passwords or host paths.
            code = response.status_code if response.status_code in {400, 404, 409, 422, 429, 503} else 502
            raise HTTPException(code, "实例控制操作失败，请检查参数或联系管理员查看控制服务日志")
        try:
            return response.json()
        except ValueError:
            raise HTTPException(502, "实例控制服务返回无效数据") from None


def public_record(record):
    return {key: record.get(key) for key in
            ("id", "status", "cpu", "memory_mb", "disk_gb", "applied_release", "image")}
