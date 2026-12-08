"""Sandbox tests: allowlist, rejections, timeout and output truncation."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from app.agent.tools.base import ToolContext
from app.agent.tools.python_exec import PythonExecTool, validate_code
from app.core.config import settings


@pytest.fixture(autouse=True)
def local_calculations(monkeypatch):
    monkeypatch.setattr(
        "app.agent.tools.python_exec.settings",
        replace(settings, app_env="test", python_local_enabled=True, sandbox_url=""),
    )


def test_acceptance_example_is_allowed() -> None:
    assert validate_code("data = [1,2,3,4]\nprint(sum(data)/len(data))") is None


def test_blocked_imports() -> None:
    assert "os" in validate_code("import os\nos.system('dir')")
    assert "sys" in validate_code("import sys")
    assert "subprocess" in validate_code("import subprocess")
    assert "pathlib" in validate_code("from pathlib import Path")


def test_blocked_builtins_and_reflection() -> None:
    assert "open" in validate_code("open('x.txt')")
    assert "eval" in validate_code("eval('1+1')")
    assert "exec" in validate_code("exec('1+1')")
    assert "compile" in validate_code("compile('1', '', 'eval')")
    assert "getattr" in validate_code("getattr([], 'append')")
    assert "禁止访问下划线" in validate_code('"".__class__')
    assert "禁止访问下划线" in validate_code("[].__mro__")


def test_allowed_stdlib_imports_and_features() -> None:
    assert validate_code("import math\nprint(math.sqrt(16))") is None
    assert validate_code("from statistics import mean\nprint(mean([1,2]))") is None
    assert validate_code("import json\nprint(json.dumps({'a': 1}))") is None
    assert validate_code("import io\nprint(io.StringIO('x').getvalue())") is None
    code = (
        "def square(x):\n"
        "    return x * x\n"
        "total = 0\n"
        "for i in range(10):\n"
        "    total += square(i)\n"
        "print(total)\n"
        "print([i * 2 for i in range(4) if i > 0])\n"
    )
    assert validate_code(code) is None


def test_unsupported_syntax_is_rejected() -> None:
    assert "JoinedStr" in validate_code('print(f"x={1}")')
    assert "Lambda" in validate_code("f = lambda x: x")
    assert "Try" in validate_code("try:\n    pass\nexcept Exception:\n    pass")
    assert "NamedExpr" in validate_code("if (n := 10) > 5:\n    print(n)")


def _args(code: str) -> object:
    return type("Args", (), {"code": code, "stdin": ""})()


async def _run(code: str):
    tool = PythonExecTool()
    return await tool.run(_args(code), ToolContext(question="测试"))  # type: ignore[arg-type]


def test_executes_allowed_code() -> None:
    result = asyncio.run(_run("data = [1,2,3,4]\nprint(sum(data)/len(data))"))
    assert result.ok
    assert "2.5" in result.data["stdout"]


def test_runtime_error_is_structured() -> None:
    result = asyncio.run(_run("1 / 0"))
    assert not result.ok
    assert "ZeroDivisionError" in result.summary


def test_timeout_kills_process(monkeypatch) -> None:
    monkeypatch.setattr("app.agent.tools.python_exec.TIMEOUT_SECONDS", 0.4)
    result = asyncio.run(_run("while True:\n    pass"))
    assert not result.ok
    assert "超时" in result.summary


def test_stdout_is_truncated() -> None:
    result = asyncio.run(_run("print('x' * 12000)"))
    assert result.ok
    assert "截断" in result.data["stdout"]
    assert len(result.data["stdout"].encode("utf-8")) <= 9 * 1024


def test_stdin_is_available() -> None:
    args = type("Args", (), {"code": "print(input().upper())", "stdin": "hello"})()
    result = asyncio.run(
        PythonExecTool().run(args, ToolContext(question="测试"))  # type: ignore[arg-type]
    )
    assert result.ok
    assert "HELLO" in result.data["stdout"]


def test_io_file_access_and_aliases_are_rejected() -> None:
    assert validate_code("import io; io.open('outside.txt')") is not None
    assert validate_code("from io import open as read; read('outside.txt')") is not None
    assert validate_code("import io; f = io.open") is not None
    assert validate_code("import statistics; print(statistics.sys)") is not None
    assert validate_code("print('{0.__class__}'.format(1))") is not None


def test_production_never_runs_code_on_api_host(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.agent.tools.python_exec.settings",
        replace(settings, app_env="production", python_local_enabled=True, sandbox_url=""),
    )
    result = asyncio.run(_run("print(1)"))
    assert not result.ok
    assert "未启用" in result.summary


def test_infinite_output_is_stopped_without_waiting_for_timeout() -> None:
    result = asyncio.run(_run("while True: print('x' * 4096)"))
    assert result.ok
    assert "截断" in result.data["stdout"]
    assert len(result.data["stdout"].encode()) < 9000


def test_large_single_write_is_drained_after_output_limit() -> None:
    async def run():
        return await asyncio.wait_for(_run("print('x' * 10000000)"), 3)

    result = asyncio.run(run())
    assert result.ok
    assert len(result.data["stdout"].encode()) < 9000


def test_gateway_transport_fallback_keeps_worker_authentication(monkeypatch) -> None:
    import httpx

    from app.agent.tools import python_exec

    payload = {"Code": "gateway_rejected"}
    calls = []

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, **kwargs):
            request = httpx.Request("POST", url)
            return httpx.Response(403, request=request, json=payload)

    def alternative(code, stdin):
        calls.append(code)
        return {"ok": True, "stdout": "6\n", "summary": "输出：6"}

    monkeypatch.setattr(
        python_exec,
        "settings",
        replace(
            settings,
            app_env="production",
            sandbox_url="https://worker.example",
            sandbox_token="secret",
        ),
    )
    monkeypatch.setattr(python_exec.httpx, "AsyncClient", Client)
    monkeypatch.setattr(python_exec, "_stdlib_request", alternative)
    assert asyncio.run(_run("print(6)")).ok
    assert calls == ["print(6)"]
    payload.clear()
    payload["summary"] = "计算服务鉴权失败"
    assert not asyncio.run(_run("print(6)")).ok
    assert calls == ["print(6)"]


@pytest.mark.parametrize(
    "url,allowed",
    [
        ("https://studio-owner-worker.api-inference.modelscope.net", True),
        ("https://worker.ms.show", False),
        ("https://api-inference.modelscope.net.attacker.example", False),
        ("http://studio-owner-worker.api-inference.modelscope.net", False),
    ],
)
def test_platform_credential_only_goes_to_official_https_api_gateway(monkeypatch, url, allowed):
    from app.agent.tools import python_exec

    monkeypatch.setattr(
        python_exec,
        "settings",
        replace(
            settings,
            sandbox_url=url,
            sandbox_gateway_token="gateway-secret",
            sandbox_token="worker-secret",
        ),
    )
    headers = python_exec._sandbox_headers()
    assert ("Authorization" in headers) == allowed
    assert headers["X-Margin-Sandbox-Token"] == "worker-secret"
