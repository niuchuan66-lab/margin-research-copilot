"""Start a chrooted, unprivileged worker only after mandatory isolation checks."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path


def start(root: Path, self_test: bool):
    if sys.platform != "linux" or os.getuid() != 0:
        raise RuntimeError("Cannot establish required filesystem isolation")
    metadata = json.loads((root / "runtime.json").read_text())
    os.chdir(root)
    os.chroot(".")
    os.chdir("/")
    os.setgroups([])
    os.setgid(65534)
    os.setuid(65534)
    sys.path[:] = ["/sandbox", metadata["stdlib"], metadata["stdlib"] + "/lib-dynload"]
    if os.getuid() == 0 or any(
        Path(p).exists() for p in ["/app", "/mnt/workspace", "/proc"]
    ):
        raise RuntimeError("Filesystem isolation check failed")
    probe = r"""
import errno, os, socket, sys
from _margin_guard import lock_down
assert os.getuid() == 65534
assert not any(k in os.environ for k in ("MODELSCOPE_API_KEY", "SANDBOX_TOKEN", "LLM_API_KEY"))
assert not os.path.exists("/app") and not os.path.exists("/mnt/workspace")
try:
    open(__import__("os").__file__, "a")
except (PermissionError, FileNotFoundError):
    pass
else:
    raise AssertionError("Runtime files are writable")
lock_down()
for operation in (socket.socket, os.fork, lambda: os.execv(sys.executable, [sys.executable, "-V"])):
    try:
        operation()
    except OSError as exc:
        assert exc.errno == errno.EPERM
    else:
        raise AssertionError("Syscall restriction failed")
print("isolation-ok")
"""
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", probe],
        env={},
        capture_output=True,
        text=True,
        timeout=8,
        check=True,
    )
    if result.stdout.strip() != "isolation-ok":
        raise RuntimeError("Kernel isolation self-test failed")
    os.environ["SANDBOX_OS_ISOLATION"] = "1"
    os.environ["SANDBOX_REQUIRE_TOKEN"] = "1"
    from sandbox_runtime import run_code

    outcome = asyncio.run(
        run_code("import statistics\nprint(statistics.mean([2,4,6,8,10]))")
    )
    if not outcome.get("ok") or outcome.get("stdout", "").strip() != "6":
        raise RuntimeError(
            "Isolated calculation self-test failed: " + outcome.get("summary", "")
        )
    outcome = asyncio.run(run_code("while True: pass", timeout=0.2))
    if outcome.get("ok") or "超时" not in outcome.get("summary", ""):
        raise RuntimeError("Timeout self-test failed")
    os.environ["SANDBOX_CHROOTED"] = "1"
    print("Sandbox isolation verified: chroot, uid=65534, seccomp, limits", flush=True)
    if self_test:
        return
    from http.server import ThreadingHTTPServer

    from server import Handler

    ThreadingHTTPServer(("127.0.0.1", 8081), Handler).serve_forever()


if __name__ == "__main__":
    start(Path(sys.argv[1]).resolve(), "--self-test" in sys.argv)
