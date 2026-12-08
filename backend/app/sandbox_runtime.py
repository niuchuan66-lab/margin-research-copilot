"""Restricted calculations executed by a separate worker process or container."""

from __future__ import annotations

import ast
import asyncio
import math
import os
import shutil
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

TIMEOUT_SECONDS = 8.0
MAX_STDOUT_BYTES = 8 * 1024
_MAX_NODES = 1000
_MODULE_EXPORTS = {
    "math": {name for name in dir(math) if not name.startswith("_")},
    "statistics": {
        "mean",
        "fmean",
        "geometric_mean",
        "harmonic_mean",
        "median",
        "median_low",
        "median_high",
        "median_grouped",
        "mode",
        "multimode",
        "quantiles",
        "pstdev",
        "pvariance",
        "stdev",
        "variance",
        "covariance",
        "correlation",
        "linear_regression",
        "NormalDist",
    },
    "csv": {
        "reader",
        "writer",
        "DictReader",
        "DictWriter",
        "QUOTE_MINIMAL",
        "QUOTE_ALL",
        "QUOTE_NONNUMERIC",
        "QUOTE_NONE",
    },
    "json": {"loads", "dumps", "load", "dump"},
    "io": {"StringIO", "BytesIO"},
    "re": {
        "search",
        "match",
        "fullmatch",
        "findall",
        "finditer",
        "split",
        "sub",
        "subn",
        "escape",
        "compile",
        "IGNORECASE",
        "MULTILINE",
        "DOTALL",
        "VERBOSE",
    },
}
_SAFE_ATTRIBUTES = set().union(*_MODULE_EXPORTS.values()) | {
    "append",
    "extend",
    "insert",
    "pop",
    "remove",
    "clear",
    "copy",
    "count",
    "index",
    "sort",
    "reverse",
    "get",
    "items",
    "keys",
    "values",
    "update",
    "setdefault",
    "add",
    "discard",
    "union",
    "intersection",
    "difference",
    "issubset",
    "issuperset",
    "strip",
    "lstrip",
    "rstrip",
    "lower",
    "upper",
    "casefold",
    "title",
    "capitalize",
    "replace",
    "join",
    "splitlines",
    "startswith",
    "endswith",
    "find",
    "rfind",
    "isdigit",
    "isalpha",
    "isalnum",
    "isspace",
    "encode",
    "decode",
    "hex",
    "read",
    "readline",
    "readlines",
    "write",
    "writelines",
    "seek",
    "tell",
    "getvalue",
    "truncate",
    "flush",
    "close",
    "writerow",
    "writerows",
    "writeheader",
    "group",
    "groups",
    "groupdict",
    "start",
    "end",
    "span",
    "cdf",
    "inv_cdf",
    "pdf",
    "real",
    "imag",
    "numerator",
    "denominator",
}

_ALLOWED_CALLS = {
    "print",
    "len",
    "sum",
    "min",
    "max",
    "abs",
    "round",
    "range",
    "input",
    "str",
    "int",
    "float",
    "bool",
    "list",
    "dict",
    "set",
    "tuple",
    "frozenset",
    "sorted",
    "reversed",
    "zip",
    "enumerate",
    "map",
    "filter",
    "any",
    "all",
    "pow",
    "divmod",
    "isinstance",
    "issubclass",
    "format",
    "repr",
    "chr",
    "ord",
    "hex",
    "oct",
    "bin",
    "iter",
    "next",
    "hash",
    "id",
}

_ALLOWED_STMT = {
    ast.Assign,
    ast.AugAssign,
    ast.AnnAssign,
    ast.For,
    ast.While,
    ast.If,
    ast.FunctionDef,
    ast.Return,
    ast.Pass,
    ast.Break,
    ast.Continue,
    ast.Expr,
    ast.Import,
    ast.ImportFrom,
}
_ALLOWED_EXPR = {
    ast.Constant,
    ast.Name,
    ast.Attribute,
    ast.Subscript,
    ast.Slice,
    ast.Tuple,
    ast.List,
    ast.Dict,
    ast.Set,
    ast.Starred,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.comprehension,
    ast.keyword,
    ast.arg,
    ast.arguments,
    ast.Load,
    ast.And,
    ast.Or,
    ast.Not,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.USub,
    ast.UAdd,
    ast.Invert,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.Is,
    ast.IsNot,
    ast.In,
    ast.NotIn,
}


def validate_code(code: str) -> str | None:
    """Return a Chinese error message, or None when the code is allowed."""

    text = code.strip()
    if not text:
        return "代码为空"
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return f"语法错误：{exc}"

    if len(tree.body) == 1 and isinstance(tree.body[0], ast.Expression):
        tree = ast.parse(f"print({text})")

    nodes = list(ast.walk(tree))
    if len(nodes) > _MAX_NODES:
        return "代码过于复杂，已拒绝执行"

    bindings: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _MODULE_EXPORTS:
                    return f"禁止导入模块：{alias.name}"
                if (alias.asname or alias.name).startswith("_"):
                    return f"禁止使用下划线别名：{alias.asname or alias.name}"
                bindings.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module not in _MODULE_EXPORTS:
                return f"禁止导入模块：{module}"
            for alias in node.names:
                if alias.name not in _MODULE_EXPORTS[module]:
                    return f"禁止导入名称：{module}.{alias.name}"
                name = alias.asname or alias.name
                if name.startswith("_") or alias.name.startswith("_"):
                    return f"禁止导入下划线名称：{name}"
                bindings.add(name)
        elif isinstance(node, ast.FunctionDef):
            bindings.add(node.name)

    for node in nodes:
        if isinstance(node, ast.Call) and not _call_allowed(node, bindings):
            return f"禁止调用：{_call_text(node)}"
        if isinstance(node, ast.stmt) and type(node) not in _ALLOWED_STMT:
            return f"不支持的语句：{type(node).__name__}"
        if isinstance(node, ast.expr) and type(node) not in _ALLOWED_EXPR:
            return f"不支持的表达式：{type(node).__name__}"
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                return f"禁止访问下划线属性：.{node.attr}"
            if node.attr not in _SAFE_ATTRIBUTES:
                return f"禁止访问属性：.{node.attr}"
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            return f"禁止访问：{node.id}"
        if isinstance(node, ast.FunctionDef) and node.decorator_list:
            return "函数不允许使用装饰器"
    return None


def _call_allowed(node: ast.Call, bindings: set[str]) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id in _ALLOWED_CALLS or func.id in bindings
    if isinstance(func, ast.Attribute):
        return func.attr in _SAFE_ATTRIBUTES
    return False


def _call_text(node: ast.Call) -> str:
    try:
        return ast.unparse(node.func)
    except Exception:
        return type(node.func).__name__


_CHILD_RUNNER = r"""
import builtins, csv, io, json, math, re, statistics, sys, types
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
code = compile(Path("user_code.py").read_text(encoding="utf-8"), "user_code.py", "exec")
sys.stdin = io.StringIO(Path("stdin.txt").read_text(encoding="utf-8"))
try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (8, 9))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
except ImportError:
    pass
OS_GUARD_PLACEHOLDER
exports = EXPORTS_PLACEHOLDER
modules = {name: types.SimpleNamespace(**{key: getattr(sys.modules[name], key)
           for key in keys}) for name, keys in exports.items()}
def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name not in modules:
        raise ImportError("module unavailable")
    return modules[name]
def audit(event, args):
    if event == "open" or event.startswith(("os.", "socket.", "subprocess.", "ctypes.",
                                            "winreg.", "shutil.", "resource.")):
        raise PermissionError("operation unavailable")
safe = {name: getattr(builtins, name) for name in BUILTINS_PLACEHOLDER}
safe["__import__"] = safe_import
sys.addaudithook(audit)
try:
    exec(code, {"__builtins__": safe, "__name__": "__main__"})
except BaseException as exc:
    print("SANDBOX_ERROR: %s: %s" % (type(exc).__name__, exc))
    sys.exit(1)
"""


async def run_code(code: str, stdin: str = "", *, timeout: float | None = None) -> dict:
    error = validate_code(code)
    if error:
        return {"ok": False, "summary": f"代码被拒绝：{error}", "stdout": ""}
    workdir = Path(tempfile.mkdtemp(prefix="margin-py-"))
    process = None
    try:
        (workdir / "user_code.py").write_text(code, encoding="utf-8")
        (workdir / "stdin.txt").write_text(stdin, encoding="utf-8")
        runner = _CHILD_RUNNER.replace("EXPORTS_PLACEHOLDER", repr(_MODULE_EXPORTS))
        runner = runner.replace("BUILTINS_PLACEHOLDER", repr(_ALLOWED_CALLS))
        runner = runner.replace(
            "OS_GUARD_PLACEHOLDER",
            "from _margin_guard import lock_down; lock_down()"
            if os.getenv("SANDBOX_OS_ISOLATION") == "1"
            else "",
        )
        clean_env = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}
        }
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-u",
            "-c",
            runner,
            cwd=str(workdir),
            env=clean_env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        raw = bytearray()
        truncated = False

        async def collect() -> None:
            nonlocal truncated
            while chunk := await process.stdout.read(4096):
                room = MAX_STDOUT_BYTES - len(raw)
                raw.extend(chunk[:room])
                if len(chunk) > room:
                    truncated = True
                    with suppress(ProcessLookupError):
                        process.kill()
                    # Drain the pipe after killing the child. Waiting with an
                    # unread full pipe can otherwise deadlock the parent.
                    while await process.stdout.read(65536):
                        pass
                    break
            await process.wait()

        try:
            await asyncio.wait_for(collect(), timeout or TIMEOUT_SECONDS)
        except TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
            return {"ok": False, "summary": "执行超时，计算已终止。", "stdout": ""}
        output = raw.decode("utf-8", errors="replace")
        if truncated:
            output += "\n…（输出已截断）"
        ok = truncated or process.returncode == 0
        if not ok:
            return {"ok": False, "summary": f"执行出错：{output.strip()[:500]}", "stdout": ""}
        return {"ok": True, "summary": f"输出：{output.strip()[:400]}", "stdout": output}
    except OSError:
        return {"ok": False, "summary": "计算服务暂不可用。", "stdout": ""}
    finally:
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
        shutil.rmtree(workdir, ignore_errors=True)
