"""Exercise executable and MCP handshake without the actual desktop or user's state."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BINARY = Path(sys.executable).parent / "mcp-nemo"
HERE = Path(__file__).resolve().parents[1]


def test_cli_handoff_to_running_stdio(root: Path, tmp_path: Path) -> None:
    photos = [root / "Résumé (1).png", root / "光 02.txt"]
    for path in photos:
        path.write_bytes(b"content")
    env = {k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "MCP_NEMO_CONFIG", "HOME")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    async def exercise() -> None:
        options = StdioServerParameters(command=str(BINARY), env=env, cwd=tmp_path)
        async with stdio_client(options) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            names = {t.name: t.annotations for t in (await client.list_tools()).tools}
            assert len(names) == 12
            assert names["get_selection"] is not None
            assert names["get_selection"].readOnlyHint
            assert names["trash_file"] is not None
            assert names["trash_file"].destructiveHint
            assert (await client.call_tool("get_selection", {})).isError
            cmd = subprocess.run(
                [BINARY, "--send-selection"],
                input=json.dumps([p.as_uri() for p in photos]),
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            handle = json.loads(cmd.stdout)["handle"]
            result = await client.call_tool("get_selection", {"handle": handle})
            assert not result.isError
            assert result.structuredContent is not None
            assert [x["path"] for x in result.structuredContent["items"]] == [
                str(p) for p in photos
            ]
            assert (await client.call_tool("list_directory", {"location": str(tmp_path)})).isError
            new = root / "new"
            for confirm in (False, "true", 1):
                response = await client.call_tool(
                    "create_directory", {"location": str(new), "confirm": confirm}
                )
                assert response.isError
                assert not new.exists()
            assert not (
                await client.call_tool("create_directory", {"location": str(new), "confirm": True})
            ).isError
            assert new.is_dir()

    asyncio.run(exercise())
    assert [p.read_bytes() for p in photos] == [b"content", b"content"]


def test_installer_idempotence_and_offline_check(tmp_path: Path) -> None:
    target = tmp_path / ".local/bin/mcp-nemo"
    target.parent.mkdir(parents=True)
    target.symlink_to(BINARY)
    script = HERE / "scripts/install-desktop"
    installed = tmp_path / "data/nemo-python/extensions/mcp_nemo_menu.py"
    subprocess.run([script], check=True)
    assert installed.read_bytes() == (HERE / "desktop/mcp_nemo_menu.py").read_bytes()
    before = installed.stat()
    subprocess.run([script], check=True)
    assert installed.stat() == before
    subprocess.run([target, "--self-test"], check=True)
    assert not (tmp_path / "runtime/mcp-nemo").exists()


def test_selection_rejection(root: Path, tmp_path: Path) -> None:
    for raw in (b"invalid", json.dumps([str(tmp_path)]).encode(), b"{}", b"x" * (1048576 + 1)):
        result = subprocess.run([BINARY, "--send-selection"], input=raw, capture_output=True)
        assert result.returncode and result.stdout == b""
        assert not (tmp_path / "runtime/mcp-nemo/selection.json").exists()
