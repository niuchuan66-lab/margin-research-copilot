"""Entry point for a separate ModelScope Python SDK calculation worker."""

import os
import tempfile
from http.server import ThreadingHTTPServer

os.environ["SANDBOX_REQUIRE_TOKEN"] = "1"
import server  # noqa: E402

# Some SDK base images start as root. Drop privileges before accepting any
# request; the worker never mounts the main application's paper directory.
if hasattr(os, "getuid") and os.getuid() == 0:
    os.setgroups([])
    os.setgid(65534)
    os.setuid(65534)
os.chdir(tempfile.gettempdir())
ThreadingHTTPServer(("0.0.0.0", 7860), server.Handler).serve_forever()
