"""Build a private Python root without app files, site packages or credentials."""

import json
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path


def prepare(destination: Path):
    if not sys.platform.startswith("linux") or destination.exists():
        raise RuntimeError("A new Linux sandbox root is required")
    destination.mkdir(parents=True)
    stdlib = Path(sysconfig.get_path("stdlib"))
    shutil.copytree(
        stdlib,
        destination / stdlib.relative_to("/"),
        ignore=shutil.ignore_patterns(
            "site-packages",
            "__pycache__",
            "test",
            "tests",
            "tkinter",
            "turtledemo",
            "ensurepip",
            "idlelib",
        ),
    )

    def copy(path):
        path = Path(path)
        target = destination / path.relative_to("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copy2(path, target)

    copy(sys.executable)
    copy(Path(sys.executable).resolve())
    if Path("/etc/ld.so.cache").exists():
        copy("/etc/ld.so.cache")
    catalog = subprocess.check_output(["ldconfig", "-p"], text=True)
    match = re.search(r"libseccomp\.so\.2[^\n]*=>\s+(\S+)", catalog)
    if not match:
        raise RuntimeError("libseccomp is required")
    native = [
        sys.executable,
        match.group(1),
        *map(str, (stdlib / "lib-dynload").glob("*.so")),
    ]
    copy(match.group(1))
    for binary in native:
        result = subprocess.run(
            ["ldd", binary], capture_output=True, text=True, check=True
        )
        for path in re.findall(r"(?:=>\s*)?(/[^\s()]+)", result.stdout):
            copy(path)
    project = Path(__file__).resolve().parents[1]
    package = destination / "sandbox"
    package.mkdir()
    shutil.copy2(project / "app/sandbox_runtime.py", package / "sandbox_runtime.py")
    shutil.copy2(project / "sandbox/server.py", package / "server.py")
    shutil.copy2(
        project / "sandbox/guard.py",
        destination / stdlib.relative_to("/") / "_margin_guard.py",
    )
    (destination / "tmp").mkdir(mode=0o1777)
    (destination / "tmp").chmod(0o1777)
    (destination / "dev").mkdir()
    (destination / "dev/null").touch(mode=0o666)
    (destination / "dev/null").chmod(0o666)
    (destination / "runtime.json").write_text(json.dumps({"stdlib": str(stdlib)}))
    print("Prepared isolated Python runtime", flush=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
