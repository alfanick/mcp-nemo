"""Access policy and Linux directory descriptor operations. Reject all symbolic links."""

import ctypes
import os
import re
import stat
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

MAX_SELECTION = 256
GVFS_SCHEMES = {
    "afc",
    "afp",
    "dav",
    "davs",
    "ftp",
    "ftps",
    "google-drive",
    "gphoto2",
    "mtp",
    "nfs",
    "sftp",
    "smb",
}


def runtime() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))


def gvfs_path(uri: str) -> Path:
    """Map a GIO URI to its *existing* GVFS FUSE path. Never start a mount."""
    gio = ctypes.CDLL("libgio-2.0.so.0")
    ptr = ctypes.c_void_p
    gio.g_file_new_for_uri.argtypes = [ctypes.c_char_p]
    gio.g_file_new_for_uri.restype = ptr
    gio.g_file_get_path.argtypes = [ptr]
    gio.g_file_get_path.restype = ptr
    gio.g_object_unref.argtypes = [ptr]
    gio.g_object_unref.restype = None
    gio.g_free.argtypes = [ptr]
    gio.g_free.restype = None
    file = gio.g_file_new_for_uri(uri.encode())
    if not file:
        raise ValueError("Invalid GVFS location")
    try:
        raw = gio.g_file_get_path(file)
        if not raw:
            raise ValueError("Mount this location in Nemo first and enable GVFS FUSE")
        try:
            path = Path(os.fsdecode(ctypes.string_at(raw)))
        finally:
            gio.g_free(raw)
    finally:
        gio.g_object_unref(file)
    if not path.is_relative_to(runtime() / "gvfs"):
        raise ValueError("Only mounted GVFS locations are supported")
    return path


def absolute(value: str) -> Path:
    """Accept an absolute local path or URI. Decode URI paths exactly once."""
    if not value or "\x00" in value or value.startswith("//"):
        raise ValueError("Expected an absolute path or mounted URI")
    if value.startswith("/"):
        path = Path(value)
    else:
        if any(ord(c) < 32 for c in value) or re.search(r"%(?![\da-fA-F]{2})", value):
            raise ValueError("Malformed URI")
        uri = urlsplit(value)
        if uri.query or uri.fragment or uri.password is not None:
            raise ValueError("Credential, query and fragment components are not allowed")
        decoded = unquote(uri.path, errors="strict")
        if ".." in Path(decoded).parts or "\x00" in decoded:
            raise ValueError("Unsafe URI components")
        if uri.scheme == "file" and uri.netloc in ("", "localhost"):
            path = Path(decoded)
        elif uri.scheme in GVFS_SCHEMES:
            path = gvfs_path(value)
        else:
            raise ValueError("Expected a local file URI or mounted GVFS URI")
    if path.anchor != "/" or ".." in path.parts:
        raise ValueError("Use an absolute path without '..' components")
    return path


@contextmanager
def directory(path: Path) -> Iterator[int]:
    """Open every component relative to a pinned directory, refusing symlinks."""
    if path.anchor != "/" or ".." in path.parts:
        raise ValueError("Invalid directory")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_PATH
    fd = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            next_fd = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


def details(path: Path) -> os.stat_result:
    with directory(path.parent) as parent:
        info = os.stat(path.name or ".", dir_fd=parent, follow_symlinks=False)
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise ValueError("Symbolic links and special files are excluded")
    return info


def one_name(name: str) -> str:
    if not name or name in (".", "..") or "/" in name or "\x00" in name:
        raise ValueError("Provide a single, nonempty filename")
    return name


def _roots(value: object) -> tuple[Path, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("roots and write_roots must be string arrays")
    roots: list[Path] = []
    for item in value:
        expanded = os.path.expandvars(os.path.expanduser(item))
        if "$" in expanded:
            raise ValueError("Unresolved variable in a configured root")
        root = absolute(expanded)
        if root == Path("/"):
            raise ValueError("Choose specific directories instead of the entire filesystem")
        roots.append(root)
    return tuple(dict.fromkeys(roots))


@dataclass(frozen=True)
class Policy:
    roots: tuple[Path, ...]
    write_roots: tuple[Path, ...] = ()
    ttl: int = 300

    @classmethod
    def load(cls) -> "Policy":
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        config = Path(os.environ.get("MCP_NEMO_CONFIG", base / "mcp-nemo/config.toml"))
        if not config.is_absolute():
            raise ValueError("Configuration path must be absolute")
        try:
            with config.open("rb") as stream:
                values = tomllib.load(stream)
        except FileNotFoundError:
            return cls(())
        if set(values) - {"roots", "write_roots", "selection_ttl_seconds"}:
            raise ValueError("Unknown mcp-nemo configuration key")
        roots = _roots(values.get("roots", []))
        writes = _roots(values.get("write_roots", []))
        if any(not any(w.is_relative_to(r) for r in roots) for w in writes):
            raise ValueError("write_roots must be inside roots")
        ttl = values.get("selection_ttl_seconds", 300)
        if type(ttl) is not int or not 15 <= ttl <= 3600:
            raise ValueError("selection_ttl_seconds must be from 15 to 3600")
        return cls(roots, writes, ttl)

    def check(self, value: str, *, write: bool = False) -> Path:
        path = absolute(value)
        if not any(path.is_relative_to(root) for root in self.roots):
            raise PermissionError("Outside configured roots. Check mcp-nemo/config.toml")
        if write:
            if not any(path.is_relative_to(root) for root in self.write_roots):
                raise PermissionError("Outside configured write_roots")
            if any(root.is_relative_to(path) for root in self.roots + self.write_roots):
                raise PermissionError("Cannot modify a configured root or its ancestor")
        return path

    def existing(self, value: str, *, write: bool = False) -> Path:
        path = self.check(value, write=write)
        details(path)
        return path

    def selection(self, values: list[str]) -> list[Path]:
        if not isinstance(values, list) or not 1 <= len(values) <= MAX_SELECTION:
            raise ValueError(f"Select between 1 and {MAX_SELECTION} items")
        if not all(isinstance(value, str) for value in values):
            raise ValueError("Expected a JSON array of paths or URIs")
        return [self.existing(value) for value in values]
