"""Use the system GI bindings when available, without loading into a live Nemo instance."""

import os
import subprocess
from pathlib import Path

import pytest
from test_stdio import BINARY, HERE

PROBE = """
import gi
gi.require_version("Nemo", "3.0")
from gi.repository import Nemo
"""

MENU_TEST = """
from pathlib import Path
from types import SimpleNamespace
import json
from desktop import mcp_nemo_menu as menu

provider = menu.McpNemoSelection()
folder = Path.home() / "Album é"
paths = [folder / "Dzień 1.jpg", folder / "光 02.pdf"]
for path in paths:
    path.write_bytes(b"test")
items = [SimpleNamespace(get_uri=path.as_uri) for path in paths]
assert provider.get_file_items(None, []) == []
item = provider.get_file_items(None, items)[0]
assert item.props.label == "Send selection to Codex"
loop = menu.GLib.MainLoop()
notifications = []
def notify(message: str) -> None:
    notifications.append(message)
    loop.quit()
menu._notify = notify
menu.GLib.timeout_add_seconds(5, loop.quit)
item.activate()
loop.run()
assert notifications and notifications[0].startswith("Shared 2")
data = json.loads((Path.home() / "runtime/mcp-nemo/selection.json").read_text())
assert data["uris"] == [p.as_uri() for p in paths]
assert [p.read_bytes() for p in paths] == [b"test", b"test"]
"""


def test_real_menu_without_live_desktop(tmp_path: Path, root: Path) -> None:
    python = Path("/usr/bin/python3")
    env = {key: os.environ[key] for key in ("HOME", "XDG_RUNTIME_DIR", "MCP_NEMO_CONFIG")}
    env.update(PYTHONDONTWRITEBYTECODE="1", PATH="/usr/bin:/bin", GIO_USE_VFS="local")
    if (
        not python.exists()
        or subprocess.run([python, "-c", PROBE], env=env, capture_output=True).returncode
    ):
        pytest.skip("System Nemo introspection bindings unavailable")
    command = tmp_path / ".local/bin/mcp-nemo"
    command.parent.mkdir(parents=True)
    command.symlink_to(BINARY)
    subprocess.run([python, "-c", MENU_TEST], cwd=HERE, env=env, check=True, timeout=12)
