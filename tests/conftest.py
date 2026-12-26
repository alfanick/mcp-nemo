import json
from pathlib import Path

import pytest

from mcp_nemo.paths import Policy


@pytest.fixture(autouse=True)
def private_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("MCP_NEMO_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "Album é"
    root.mkdir()
    (tmp_path / "config.toml").write_text(
        f"roots = {json.dumps([str(root)])}\nwrite_roots = {json.dumps([str(root)])}\n"
    )
    return root


@pytest.fixture
def policy(root: Path) -> Policy:
    return Policy.load()
