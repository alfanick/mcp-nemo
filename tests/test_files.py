import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

from mcp_nemo import files
from mcp_nemo.paths import Policy, absolute


def test_default_deny_and_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(PermissionError):
        Policy.load().existing(str(tmp_path))
    config = tmp_path / "config.toml"
    config.write_text('roots = ["~/Files", "$XDG_RUNTIME_DIR/gvfs"]')
    policy = Policy.load()
    assert policy.roots == (tmp_path / "Files", tmp_path / "runtime/gvfs")
    with pytest.raises(PermissionError):
        policy.check(str(tmp_path / "Files/a"), write=True)
    for bad in (
        'roots = ["/"]',
        "selection_ttl_seconds = 0",
        'write_roots = ["/not/allowed"]',
        'roots = ["relative"]',
        'roots = ["$MISSING_MCP_NEMO_ROOT"]',
        "wrong = 1",
    ):
        config.write_text(bad)
        with pytest.raises(ValueError):
            Policy.load()


@pytest.mark.parametrize(
    "uri",
    [
        "file://remote/tmp/file",
        "file:///tmp/%2e%2e/secret",
        "smb://user:pwd@host/a",
        "https://example.test/file",
        "relative",
        "//root/b",
        "file:///x%00",
        "file:///tmp/foo%A",
        "file:///tmp/file?x",
        "file:relative",
        "/tmp/../etc",
    ],
)
def test_invalid_paths(uri: str) -> None:
    with pytest.raises(ValueError):
        absolute(uri)


def test_mounted_gvfs_uri(monkeypatch: pytest.MonkeyPatch, root: Path, policy: Policy) -> None:
    item = root / "Żółć #01.txt"
    item.touch()
    uri = "smb://example.test/share/photo%201.jpg"
    with patch("mcp_nemo.paths.gvfs_path", return_value=item) as resolve:
        assert policy.existing(uri) == item
        resolve.assert_called_once_with(uri)
    with (
        patch("mcp_nemo.paths.gvfs_path", return_value=root.parent),
        pytest.raises(PermissionError),
    ):
        policy.existing(uri)


def test_no_root_modifications_or_traversal(policy: Policy, root: Path) -> None:
    with pytest.raises(PermissionError):
        files.move(policy, str(root), str(root / "bad"), True)
    with pytest.raises(PermissionError):
        files.mkdir(policy, str(root.parent / (root.name + "-other")), True)
    for name in ("..", ".", "", "/escape", "nested/file"):
        with pytest.raises(ValueError):
            files.rename(policy, str(root / "a"), name, True)


def test_links_excluded(root: Path, policy: Policy) -> None:
    outside = root.parent / "secret"
    outside.write_text("synthetic")
    link = root / "link"
    link.symlink_to(outside)
    parent = root / "escape"
    parent.symlink_to(root.parent, target_is_directory=True)
    with pytest.raises(ValueError, match="Symbolic"):
        policy.existing(str(link))
    with pytest.raises(OSError):
        files.listing(policy, str(parent), 0, 1, False)
    with pytest.raises(OSError):
        files.mkdir(policy, str(parent / "dir"), True)
    with pytest.raises(OSError):
        files.copy(policy, str(parent / "secret"), str(root / "copy"), True)
    with pytest.raises(ValueError):
        files.trash(policy, str(link), True)
    assert {x["kind"] for x in files.listing(policy, str(root), 0, 20, False)["items"]} == {
        "excluded"
    }
    assert outside.read_text() == "synthetic"


def test_read_only_root_and_write_confirmation(root: Path, policy: Policy) -> None:
    source = root / "source"
    source.touch()
    with pytest.raises(PermissionError):
        files.copy(Policy((root,)), str(source), str(root / "copy"), True)
    operations: list[Callable[[], files.Result]] = [
        lambda: files.mkdir(policy, str(root / "new"), False),
        lambda: files.move(policy, str(source), str(root / "moved"), False),
        lambda: files.copy(policy, str(source), str(root / "copy"), False),
        lambda: files.rename(policy, str(source), "changed", False),
        lambda: files.trash(policy, str(source), False),
    ]
    for op in operations:
        with pytest.raises(ValueError, match="confirm"):
            op()
    assert list(root.iterdir()) == [source]


def test_operations_and_no_overwrite(root: Path, policy: Policy) -> None:
    a, b, folder = root / "A", root / "B", root / "F"
    a.write_bytes(b"original")
    assert files.copy(policy, a.as_uri(), str(b), True)["bytes"] == 8
    assert b.read_bytes() == b"original"
    b.write_bytes(b"second")
    for op in (files.copy, files.move):
        with pytest.raises(FileExistsError):
            op(policy, str(a), str(b), True)
    with pytest.raises(FileExistsError):
        files.rename(policy, str(a), b.name, True)
    files.mkdir(policy, str(folder), True)
    with pytest.raises(FileExistsError):
        files.mkdir(policy, str(folder), True)
    files.move(policy, b.as_uri(), str(folder / "B"), True)
    files.rename(policy, str(folder / "B"), "Pięć #1", True)
    assert (folder / "Pięć #1").read_bytes() == b"second"
    assert a.read_bytes() == b"original"


def test_files_page_metadata_and_capacity(root: Path, policy: Policy) -> None:
    for name in ("A", "B", ".hidden"):
        (root / name).write_text("data")
    assert files.metadata(policy, [str(root / "A")])["items"][0]["bytes"] == 4
    pages = [files.listing(policy, str(root), i, 1, False) for i in (0, 1)]
    assert [x["next_offset"] for x in pages] == [1, None]
    assert {x["items"][0]["name"] for x in pages} == {"A", "B"}
    assert len(files.listing(policy, str(root), 0, 3, True)["items"]) == 3
    with pytest.raises(ValueError):
        files.listing(policy, str(root), -1, 250, True)
    loc = files.storage(policy)["locations"][0]
    assert loc["path"] == str(root)
    assert loc["capacity_bytes"] >= loc["free_bytes"]


def test_trash_never_falls_back_to_delete(root: Path, policy: Policy) -> None:
    target = root / "thing"
    target.touch()
    with patch(
        "mcp_nemo.files.subprocess.run", side_effect=subprocess.CalledProcessError(1, "gio")
    ) as run:
        with pytest.raises(subprocess.CalledProcessError):
            files.trash(policy, str(target), True)
        assert run.call_args.args[0] == ["/usr/bin/gio", "trash", str(target)]
    assert target.exists()
    folder = root / "directory"
    folder.mkdir()
    with pytest.raises(ValueError, match="regular"):
        files.trash(policy, str(folder), True)


def test_filemanager_dbus_is_separate_from_file_changes(root: Path, policy: Policy) -> None:
    original = root / "Résumé's ' #1.txt"
    original.touch()
    with patch("mcp_nemo.files.subprocess.run") as run:
        cases: list[tuple[files.View, list[Path]]] = [
            ("ShowFolders", [root]),
            ("ShowItems", [original, root]),
            ("ShowItemProperties", [original]),
        ]
        for method, paths in cases:
            files.show(policy, method, [str(path) for path in paths])
            args = run.call_args.args[0]
            assert args[-3] == "org.freedesktop.FileManager1." + method
            assert json.loads(args[-2]) == [p.as_uri() for p in paths]
        with pytest.raises(ValueError):
            files.show(policy, "ShowFolders", [str(original)])
    assert original.stat().st_size == 0


def test_copy_failure_never_publishes_partial_data(root: Path, policy: Policy) -> None:
    source = root / "a"
    source.write_bytes(b"safe")
    with (
        patch("mcp_nemo.files.shutil.copyfileobj", side_effect=OSError("no space")),
        pytest.raises(OSError),
    ):
        files.copy(policy, str(source), str(root / "target"), True)
    assert list(root.iterdir()) == [source]
    assert source.read_bytes() == b"safe"
    with pytest.raises(ValueError, match="regular"):
        files.copy(policy, str(root), str(root / "target"), True)
