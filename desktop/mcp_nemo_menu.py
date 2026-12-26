"""Nemo loads this single file with system Python, independently of the MCP environment."""

import contextlib
import json
from pathlib import Path

import gi

gi.require_version("Nemo", "3.0")

from gi.repository import Gio, GLib, GObject, Nemo


def _notify(message):
    with contextlib.suppress(GLib.Error):
        Gio.Subprocess.new(
            ["/usr/bin/notify-send", "--app-name=Nemo", "Send selection to Codex", message],
            Gio.SubprocessFlags.NONE,
        )


def _sent(process, result, count):
    try:
        process.communicate_utf8_finish(result)
        if process.get_successful():
            _notify(f"Shared {count} item(s) locally. Ask Codex to use the Nemo selection.")
            return
    except GLib.Error:
        pass
    _notify("Selection rejected. Check allowed folders in mcp-nemo/config.toml and file access.")


def _activate(_menu, uris):
    try:
        process = Gio.Subprocess.new(
            [str(Path.home() / ".local/bin/mcp-nemo"), "--send-selection"],
            Gio.SubprocessFlags.STDIN_PIPE
            | Gio.SubprocessFlags.STDOUT_SILENCE
            | Gio.SubprocessFlags.STDERR_SILENCE,
        )
        process.communicate_utf8_async(json.dumps(uris), None, _sent, len(uris))
    except GLib.Error:
        _notify("Could not start ~/.local/bin/mcp-nemo.")


class McpNemoSelection(GObject.GObject, Nemo.MenuProvider, Nemo.NameAndDescProvider):
    def get_name_and_desc(self):
        return ["mcp-nemo:::Offers an explicit, temporary selection to local Codex clients"]

    def get_file_items(self, window, files):
        if not files:
            return []
        item = Nemo.MenuItem(
            name="McpNemoSelection::Send",
            label="Send selection to Codex",
            tip="Hand these files to the local MCP server for a limited time",
        )
        item.connect("activate", _activate, [file.get_uri() for file in files])
        return [item]

    def get_background_items(self, window, current_folder):
        return []
