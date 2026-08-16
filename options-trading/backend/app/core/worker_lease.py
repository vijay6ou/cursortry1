"""Single-worker file lease — refuse a second engine/monitor process."""

from __future__ import annotations

import atexit
import logging
import os
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger("options.lease")

_lease_path: Optional[Path] = None
_lease_fd: Optional[int] = None


def _default_path() -> Path:
    env = os.environ.get("APEX_DATA_DIR") or os.environ.get("OPTIONS_DATA_DIR")
    if env:
        root = Path(env)
    else:
        root = Path(__file__).resolve().parents[3] / "data"
    root.mkdir(parents=True, exist_ok=True)
    return root / "worker.lease"


def acquire_worker_lease(path: Path | None = None) -> Path:
    """Exclusive lock file. Raises RuntimeError if another worker holds it."""
    global _lease_path, _lease_fd
    if _lease_fd is not None:
        return _lease_path or _default_path()

    lease = path or _default_path()
    lease.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lease), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(fd)
        try:
            holder = lease.read_text(encoding="utf-8").strip()
        except Exception:
            holder = "?"
        raise RuntimeError(
            f"Another Apex FO worker holds the lease ({lease}): {holder}. "
            "Run a single uvicorn worker (no --workers > 1)."
        ) from exc
    except ImportError:
        # Non-POSIX — best-effort pid file only
        pass

    payload = f"pid={os.getpid()} started={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n"
    os.ftruncate(fd, 0)
    os.write(fd, payload.encode("utf-8"))
    os.fsync(fd)
    _lease_fd = fd
    _lease_path = lease
    atexit.register(release_worker_lease)
    logger.info("Acquired worker lease %s", lease)
    return lease


def release_worker_lease() -> None:
    global _lease_path, _lease_fd
    fd = _lease_fd
    path = _lease_path
    _lease_fd = None
    _lease_path = None
    if fd is None:
        return
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        os.close(fd)
    except Exception:
        pass
    logger.info("Released worker lease %s", path)
