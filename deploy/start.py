"""Supervise the web API and a local, strictly isolated calculation worker."""

import json
import os
import secrets
import signal
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener

stopping = False
children = []


def stop(process):
    if process is None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def terminate(signum, frame):
    global stopping
    stopping = True
    for process in children:
        stop(process)


def worker(environment):
    process = subprocess.Popen(
        [sys.executable, "/app/deploy/isolated_worker.py", "/opt/margin-sandbox-root"],
        env=environment,
        start_new_session=True,
    )
    client = build_opener(ProxyHandler({}))
    for _ in range(60):
        if stopping or process.poll() is not None:
            break
        try:
            with client.open("http://127.0.0.1:8081/health", timeout=0.2) as response:
                if json.load(response).get("isolated") is True:
                    return process
        except (OSError, ValueError):
            time.sleep(0.2)
    stop(process)
    return None


def main():
    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGINT, terminate)
    embedded = os.getenv("EMBEDDED_SANDBOX", "1") == "1"
    environment = {}
    calculation = None
    if embedded:
        token = secrets.token_urlsafe(32)
        environment = {
            "PATH": os.defpath,
            "LANG": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
            "SANDBOX_TOKEN": token,
        }
        calculation = worker(environment)
        if calculation:
            children.append(calculation)
        os.environ["SANDBOX_URL"] = "http://127.0.0.1:8081" if calculation else ""
        os.environ["SANDBOX_TOKEN"] = token
        os.environ["SANDBOX_GATEWAY_TOKEN"] = ""
        os.environ["PYTHON_LOCAL_ENABLED"] = "false"
        os.environ["SANDBOX_ISOLATION"] = (
            "chroot+seccomp" if calculation else "unavailable"
        )
        if not calculation:
            print(
                "Sandbox unavailable: isolation checks failed; calculations disabled",
                flush=True,
            )
    api = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "7860",
        ],
        start_new_session=True,
    )
    children.append(api)
    retries = 0
    try:
        while not stopping and api.poll() is None:
            if calculation and calculation.poll() is not None and retries < 3:
                stop(calculation)
                retries += 1
                replacement = worker(environment)
                if replacement:
                    children.remove(calculation)
                    children.append(replacement)
                    calculation = replacement
                else:
                    time.sleep(2)
            time.sleep(0.5)
    finally:
        for process in reversed(children):
            stop(process)
    return api.returncode or 0


if __name__ == "__main__":
    raise SystemExit(main())
