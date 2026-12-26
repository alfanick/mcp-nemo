"""Nemo inspection and deliberate, no-overwrite operations."""

import ctypes
import errno
import json
import mimetypes
import os
import re
import secrets
import shutil
import stat
import subprocess
from contextlib import suppress
from itertools import islice
from pathlib import Path
from typing import Any, Literal

from .paths import Policy, details, directory, one_name

type Result = dict[str, Any]
type View = Literal["ShowFolders", "ShowItems", "ShowItemProperties"]


def _item(path: Path, info: os.stat_result) -> Result:
    mode = info.st_mode
    if stat.S_ISDIR(mode):
        kind = "directory"
    elif stat.S_ISREG(mode):
        kind = "file"
    else:
        kind = "excluded"
    return {
        "name": path.name,
        "path": str(path),
        "uri": path.as_uri(),
        "kind": kind,
        "bytes": info.st_size,
        "modified_ns": info.st_mtime_ns,
        "permissions": stat.filemode(mode),
    }


def metadata(policy: Policy, locations: list[str]) -> Result:
    items = []
    for path in policy.selection(locations):
        info = details(path)
        item = _item(path, info)
        item.update(
            uid=info.st_uid,
            gid=info.st_gid,
            device=info.st_dev,
            mime_guess="inode/directory"
            if stat.S_ISDIR(info.st_mode)
            else mimetypes.guess_type(path.name)[0],
        )
        items.append(item)
    return {"items": items}


def listing(policy: Policy, location: str, offset: int, limit: int, hidden: bool) -> Result:
    if offset < 0 or not 1 <= limit <= 200:
        raise ValueError("Use offset >= 0 and limit from 1 to 200")
    path = policy.check(location)
    with directory(path) as fd:
        readable = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        try:
            with os.scandir(readable) as scan:
                entries = (e for e in scan if hidden or not e.name.startswith("."))
                page = list(islice(entries, offset, offset + limit + 1))
                items = [
                    _item(path / entry.name, entry.stat(follow_symlinks=False))
                    for entry in page[:limit]
                ]
        finally:
            os.close(readable)
    return {"items": items, "next_offset": offset + limit if len(page) > limit else None}


def storage(policy: Policy) -> Result:
    """Return configured folders plus actual mountpoints under those folders."""
    roots = set(policy.roots)
    with Path("/proc/self/mountinfo").open(errors="replace") as mounts:
        for line in mounts:
            escaped = line.split()[4]
            point = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), escaped))
            if any(point.is_relative_to(root) for root in policy.roots):
                roots.add(point)
    locations = []
    for root in sorted(roots)[:128]:
        row: Result = {"path": str(root), "uri": root.as_uri(), "available": False}
        try:
            with directory(root) as fd:
                fs = os.fstatvfs(fd)
            row.update(
                available=True,
                capacity_bytes=fs.f_blocks * fs.f_frsize,
                free_bytes=fs.f_bavail * fs.f_frsize,
                writes_configured=any(root.is_relative_to(r) for r in policy.write_roots),
            )
        except OSError:
            pass
        locations.append(row)
    return {"locations": locations, "truncated": len(roots) > 128}


def show(policy: Policy, method: View, locations: list[str]) -> Result:
    paths = policy.selection(locations)
    if method == "ShowFolders" and any(not stat.S_ISDIR(details(p).st_mode) for p in paths):
        raise ValueError("Only folders can be opened")
    uris = [p.as_uri() for p in paths]
    subprocess.run(
        [
            "/usr/bin/gdbus",
            "call",
            "--session",
            "--dest",
            "org.freedesktop.FileManager1",
            "--object-path",
            "/org/freedesktop/FileManager1",
            "--method",
            "org.freedesktop.FileManager1." + method,
            json.dumps(uris),
            "",
        ],
        timeout=15,
        check=True,
        capture_output=True,
    )
    return {"requested": method, "count": len(uris)}


def require_confirmation(confirm: bool) -> None:
    if confirm is not True:
        raise ValueError("Explicit confirm=true required for this change")


def mkdir(policy: Policy, location: str, confirm: bool) -> Result:
    require_confirmation(confirm)
    target = policy.check(location, write=True)
    with directory(target.parent) as dest:
        os.mkdir(target.name, 0o700, dir_fd=dest)
    return {"created": str(target)}


def _rename_no_replace(src: int, name: str, dst: int, target: str) -> None:
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    rename.restype = ctypes.c_int
    if rename(src, os.fsencode(name), dst, os.fsencode(target), 1) != 0:
        code = ctypes.get_errno()
        if code == errno.EXDEV:
            raise ValueError(
                "Different filesystems. Copy, verify the result, then trash explicitly"
            )
        raise OSError(code, os.strerror(code))


def move(policy: Policy, source: str, destination: str, confirm: bool) -> Result:
    require_confirmation(confirm)
    original = policy.existing(source, write=True)
    target = policy.check(destination, write=True)
    with directory(original.parent) as src, directory(target.parent) as dst:
        _rename_no_replace(src, original.name, dst, target.name)
    return {"moved": str(original), "to": str(target)}


def rename(policy: Policy, source: str, new_name: str, confirm: bool) -> Result:
    target = policy.check(source).with_name(one_name(new_name))
    return move(policy, source, str(target), confirm)


def copy(policy: Policy, source: str, destination: str, confirm: bool) -> Result:
    require_confirmation(confirm)
    original = policy.existing(source)
    target = policy.check(destination, write=True)
    if not stat.S_ISREG(details(original).st_mode):
        raise ValueError("Only regular files can be copied")
    with directory(original.parent) as src, directory(target.parent) as dst:
        inp = os.open(original.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src)
        with os.fdopen(inp, "rb") as reader:
            before = os.fstat(inp)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Only regular files can be copied")
            # Avoid a large copy for an obvious collision. renameat2 also checks at publication.
            with suppress(FileNotFoundError):
                os.stat(target.name, dir_fd=dst, follow_symlinks=False)
                raise FileExistsError("Destination already exists")
            tmp = ".mcp-nemo-" + secrets.token_hex(16)
            out = os.open(
                tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=dst
            )
            try:
                with os.fdopen(out, "wb") as writer:
                    shutil.copyfileobj(reader, writer, length=1024 * 1024)
                    writer.flush()
                    written = writer.tell()
                if written != before.st_size or os.fstat(inp).st_mtime_ns != before.st_mtime_ns:
                    raise OSError("Source changed during the copy")
                _rename_no_replace(dst, tmp, dst, target.name)
            except BaseException:
                with suppress(FileNotFoundError):
                    os.unlink(tmp, dir_fd=dst)
                raise
    return {"copied": str(original), "to": str(target), "bytes": written}


def trash(policy: Policy, location: str, confirm: bool) -> Result:
    require_confirmation(confirm)
    path = policy.existing(location, write=True)
    if not stat.S_ISREG(details(path).st_mode):
        raise ValueError("Only regular files can be moved to trash")
    subprocess.run(
        ["/usr/bin/gio", "trash", str(path)], timeout=30, check=True, capture_output=True
    )
    return {"trashed": str(path)}
