"""One replaceable, short-lived selection shared by Nemo and local MCP clients."""

import fcntl
import json
import os
import secrets
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from .paths import Policy, directory, runtime

MAX_BYTES = 1_048_576
SLOT = "selection.json"


def _private(info: os.stat_result) -> None:
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("Selection runtime must be private and owned by this user")


@contextmanager
def _store() -> Iterator[int]:
    base = runtime()
    with directory(base) as parent:
        _private(os.fstat(parent))
        with suppress(FileExistsError):
            os.mkdir("mcp-nemo", 0o700, dir_fd=parent)
        fd = os.open("mcp-nemo", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        _private(os.fstat(fd))
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd
    finally:
        os.close(fd)


def publish(policy: Policy, locations: list[str]) -> dict[str, Any]:
    paths = policy.selection(locations)
    handle = secrets.token_urlsafe(24)
    now = time.time()
    data = {
        "handle": handle,
        "created": now,
        "expires": now + policy.ttl,
        "uris": [path.as_uri() for path in paths],
    }
    body = json.dumps(data).encode()
    if len(body) > MAX_BYTES:
        raise ValueError("Selection exceeds 1 MiB")
    with _store() as fd:
        tmp = "." + handle
        out = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(out, "wb") as stream:
                stream.write(body)
            os.replace(tmp, SLOT, src_dir_fd=fd, dst_dir_fd=fd)
        except BaseException:
            os.unlink(tmp, dir_fd=fd)
            raise
    return {"handle": handle, "count": len(paths), "expires": data["expires"]}


def selected(policy: Policy, handle: str | None = None) -> dict[str, Any]:
    with _store() as fd:
        try:
            inp = os.open(SLOT, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError as exc:
            raise ValueError("Choose “Send selection to Codex” in Nemo first") from exc
        with os.fdopen(inp, "rb") as stream:
            info = os.fstat(inp)
            _private(info)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
                raise ValueError("Invalid selection file")
            data = json.loads(stream.read(MAX_BYTES + 1))
        expiry = min(data["expires"], data["created"] + policy.ttl)
        if not data["created"] <= time.time() < expiry:
            os.unlink(SLOT, dir_fd=fd)
            raise ValueError("Selection expired. Send a new selection from Nemo")
        if handle is not None and not secrets.compare_digest(handle, data["handle"]):
            raise ValueError("Unknown or replaced selection")
    paths: list[Path] = policy.selection(data["uris"])
    return {
        "handle": data["handle"],
        "expires": expiry,
        "items": [{"path": str(path), "uri": path.as_uri()} for path in paths],
    }
