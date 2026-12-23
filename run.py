"""Starts the API, the web interface and the worker pool on this machine. Creates .env with a random key on first run."""
import os
import secrets
import signal
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
env = root / ".env"
if not env.exists() and not os.environ.get("DOCINT_API_KEYS"):
    fd = os.open(env, os.O_WRONLY | os.O_CREAT, 0o600)
    os.write(fd, f"DOCINT_API_KEYS={secrets.token_urlsafe(24)}\n".encode())
    os.close(fd)
sys.path.insert(0, str(root))
from docint.config import settings  # noqa: E402

port = os.environ.get("PORT", "8000")
host = os.environ.get("HOST", "127.0.0.1")
procs = [subprocess.Popen([sys.executable, "-m", "docint.worker"], cwd=root),
         subprocess.Popen([sys.executable, "-m", "uvicorn", "docint.api:app", "--host", host, "--port", port, "--log-level", "warning"], cwd=root)]
print(f"\nOpen http://localhost:{port}\n" + (f"API key: {settings.api_keys[0]}\n" if settings.api_keys else "Authentication is off.\n"), flush=True)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
try:
    while all(p.poll() is None for p in procs):
        try:
            procs[0].wait(1)
        except subprocess.TimeoutExpired:
            pass
except (KeyboardInterrupt, SystemExit):
    pass
finally:
    for p in procs:
        p.terminate()
    for p in procs:
        p.wait(10)
