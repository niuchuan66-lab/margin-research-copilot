"""Calculation tool backed by a dedicated sandbox, never a public API host."""

from __future__ import annotations

import asyncio
import json
import logging
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import httpx
from pydantic import BaseModel, Field

from app.agent.tools.base import Tool, ToolContext, ToolResult
from app.core.config import settings
from app.sandbox_runtime import run_code, validate_code

TIMEOUT_SECONDS = 8.0
logger = logging.getLogger(__name__)


def _sandbox_headers() -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "MarginSandbox/1.0",
        "X-Margin-Sandbox-Token": settings.sandbox_token,
    }
    target = urlsplit(settings.sandbox_url)
    if (
        target.scheme == "https"
        and target.hostname
        and target.hostname.endswith(".api-inference.modelscope.net")
        and target.port in {None, 443}
        and settings.sandbox_gateway_token
    ):
        headers["Authorization"] = "Bearer " + settings.sandbox_gateway_token
    return headers


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _stdlib_request(code: str, stdin: str) -> dict:
    """Bounded alternative transport for gateways that reject the async client."""
    request = Request(
        settings.sandbox_url + "/execute",
        data=json.dumps({"code": code, "stdin": stdin}).encode(),
        headers=_sandbox_headers(),
    )
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=28) as response:
            raw = response.read(40001)
            if len(raw) > 40000:
                raise ValueError("Oversized sandbox response")
            return json.loads(raw)
    except HTTPError as exc:
        try:
            failure = json.loads(exc.read(4096))
            message = str(failure.get("Message", ""))[:300]
            for secret in (settings.sandbox_token, settings.sandbox_gateway_token):
                if secret:
                    message = message.replace(secret, "[redacted]")
        except (ValueError, AttributeError):
            message = "non-JSON gateway error"
        logger.warning("Sandbox alternative failed (status=%s, message=%s)", exc.code, message)
        raise


class PythonExecArgs(BaseModel):
    code: str = Field(min_length=1, max_length=20000)
    stdin: str = Field(default="", max_length=8000)


class PythonExecTool(Tool):
    name = "python.exec"
    description = "执行受限的 Python 数学、统计和 CSV 计算，8 秒超时，输出最多 8KB。"
    args_model = PythonExecArgs

    async def run(self, args: BaseModel, context: ToolContext) -> ToolResult:
        error = validate_code(args.code)
        if error:
            return ToolResult(ok=False, summary=f"代码被拒绝：{error}")
        if settings.sandbox_url:
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(TIMEOUT_SECONDS + 20, connect=10),
                    trust_env=(
                        settings.app_env != "production"
                        and settings.sandbox_url.startswith("https://")
                    ),
                ) as client:
                    response = await client.post(
                        f"{settings.sandbox_url}/execute",
                        json={"code": args.code, "stdin": args.stdin},
                        headers=_sandbox_headers(),
                    )
                    response.raise_for_status()
                    result = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                failed_response = getattr(exc, "response", None)
                status = failed_response.status_code if failed_response is not None else None
                origin = "transport"
                if failed_response is not None:
                    try:
                        failure = failed_response.json()
                        origin = (
                            "worker-auth"
                            if isinstance(failure, dict)
                            and failure.get("summary") == "计算服务鉴权失败"
                            else "gateway:" + str(failure.get("Code", "unknown"))[:60]
                            if isinstance(failure, dict)
                            else "gateway"
                        )
                    except ValueError:
                        origin = "gateway"
                logger.warning(
                    "Sandbox request failed (%s, status=%s, origin=%s, host=%s)",
                    type(exc).__name__,
                    status,
                    origin,
                    urlsplit(settings.sandbox_url).hostname,
                )
                if status == 403 and origin.startswith("gateway"):
                    try:
                        result = await asyncio.to_thread(_stdlib_request, args.code, args.stdin)
                    except (OSError, ValueError):
                        return ToolResult(ok=False, summary="计算服务暂不可用，请稍后重试。")
                else:
                    return ToolResult(ok=False, summary="计算服务暂不可用，请稍后重试。")
        elif settings.python_local_enabled and settings.app_env in {"development", "test"}:
            result = await run_code(args.code, args.stdin, timeout=TIMEOUT_SECONDS)
        else:
            return ToolResult(ok=False, summary="计算服务暂未启用，其他科研功能仍可使用。")
        return ToolResult(
            ok=bool(result.get("ok")),
            summary=str(result.get("summary", "")),
            data={"stdout": result.get("stdout", "")} if result.get("ok") else {},
        )
