# mcp-nemo

Send a selection from [Nemo](https://github.com/linuxmint/nemo) to a local MCP client, inspect files and reveal results in the file manager. A small Python menu extension publishes a selection only when you click **Send selection to Codex**. The separate MCP server uses stdio. It opens no network listener.

For example, select a few scans, right-click, choose **Send selection to Codex**, then ask your local client to check the filenames and sizes and show their properties. The handoff contains locations, without file contents. Sending the selection does not move, edit or upload the originals.

## Install from source

Use a Linux desktop with Nemo, the Nemo Python extension loader, system PyGObject and Nemo 3.0 introspection bindings. On Linux Mint the relevant packages include `python-nemo`, `python3-gi`, `gir1.2-nemo-3.0` and `libglib2.0-bin`. Desktop actions use `gdbus` and `gio`. Notifications use `notify-send` when available. For remote files, install GVFS with FUSE support.

The MCP process needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). The extension uses the system Python supplied with Nemo. Keep the checkout at a stable path.

```sh
uv sync --frozen --python 3.12 --no-dev
.venv/bin/mcp-nemo --self-test
mkdir -p "$HOME/.local/bin" "${XDG_CONFIG_HOME:-$HOME/.config}/mcp-nemo"
ln -s "$PWD/.venv/bin/mcp-nemo" "$HOME/.local/bin/mcp-nemo"
cp -n config.example.toml "${XDG_CONFIG_HOME:-$HOME/.config}/mcp-nemo/config.toml"
scripts/install-desktop
```

The link command is for a first installation. Review an existing launcher before replacing it. The installer copies one file to `$XDG_DATA_HOME/nemo-python/extensions` (default `~/.local/share/nemo-python/extensions`). Repeating it with an unchanged extension leaves the file alone. The extension loads the next time Nemo starts. The installer does not restart Nemo.

Add a stdio server to your local MCP client. Use the absolute path to the `~/.local/bin/mcp-nemo` launcher as the command, with no arguments. Run the client as the same desktop user. Pass through the desktop's `HOME`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS` and any custom XDG paths. The extension and server must see the same runtime directory and configuration.

## Choose folders

Edit `~/.config/mcp-nemo/config.toml`, under `$XDG_CONFIG_HOME` if set. An absolute `MCP_NEMO_CONFIG` override must be shared by both processes. Settings are reread for every call. A missing configuration grants no access.

```toml
roots = ["~/Documents", "~/Pictures", "~/Downloads"]
write_roots = ["~/Pictures/Exports"]
selection_ttl_seconds = 300
```

- Each read root covers its entire tree, even when no selection is active. Use narrow folders you trust. An explicit selection cannot grant access outside them.
- Omit `write_roots` or set it to `[]` for inspection and desktop actions only. Create each write root yourself and keep it inside a read root. The tools refuse to rename or modify a configured root itself.
- Use absolute directory paths. The file accepts `~` and environment variables. Symbolic links in the path are rejected. Configure the actual directory. A missing or currently unmounted folder is reported as unavailable.
- For removable storage, add the specific mount directory. For GVFS, mount in Nemo first, then allow its FUSE directory under `$XDG_RUNTIME_DIR/gvfs`. Allowing the entire GVFS directory gives access to all mounts there. A supported URI such as `smb://example.test/photos/sample.jpg` is resolved by GIO to an existing local FUSE path. The server never requests a new mount. Backends without local paths are unsupported.

## Tools

| Tool | Purpose |
| --- | --- |
| `get_selection` | Retrieve the latest explicit selection. Pass its optional handle to check that it has not been replaced. |
| `inspect_items` | Inspect file kinds, sizes, timestamps, owner IDs, permissions and guessed MIME types. |
| `list_directory` | Page through up to 200 children at once. Hidden entries are optional. Symlinks and special files appear as excluded. |
| `list_storage` | Check allowed locations, their visible mount points and free space. |
| `open_folder`, `reveal_items`, `show_properties` | Ask the desktop's [FileManager1](https://www.freedesktop.org/wiki/Specifications/file-manager-interface/) service to show folders, select items or display properties. |
| `create_directory`, `copy_file` | Create one directory or copy a regular file to a new, exact destination path. |
| `move_item`, `rename_item` | Move a file or folder on one filesystem, or change its basename in place. |
| `trash_file` | Send a regular file to desktop trash through GIO. Unsupported trash operations fail without a delete fallback. |

Tools accept absolute paths and local file URIs. Multiple-item reads and desktop requests accept 1–256 entries. Paging uses live filesystem order, which can change between calls. Opening folders, revealing items and showing properties are visible desktop actions. They do not launch file contents.

File changes require a writable destination and `confirm=true` for each call. Move, rename and trash also require a writable source. A boolean is an application guard. Configure your MCP client to request actual human approval for mutations. No tool permanently deletes files, empties trash or replaces existing destinations. New copies are private, data-only regular files. Copies use a separate temporary file before publication. Moves and publication require Linux no-replace rename support. On unsupported mounts these operations fail. For moves across filesystems, copy a file, verify the result, then explicitly trash the original if needed.

## Selection lifetime and privacy

A successful handoff replaces the previous one. The selection must fit in 1 MiB. A location outside the allowlist rejects the entire handoff. The menu sends JSON over stdin to the launcher, keeping filenames out of process arguments. For an isolated integration the equivalent input is a JSON array of absolute paths or URIs piped to `mcp-nemo --send-selection`. This is a local CLI operation and is never published as an MCP tool.

The runtime slot is `$XDG_RUNTIME_DIR/mcp-nemo/selection.json`. The directory is private to the desktop user (0700) and the file is owner-only (0600). The server rejects an insecure directory, a symbolic link or a stale handle. The default lifetime is five minutes, configurable from 15 to 3,600 seconds. Expired data becomes inaccessible through the server immediately. The slot is removed on the next expired read, replaced by a new send or cleared with the session runtime directory.

Every client connected under this user's identity can retrieve the latest unexpired handoff. The handle detects replacement. It is not a second authentication factor. The handoff records paths, so recheck the files before making changes. Keep the server local and use trusted directories. Descriptor-relative operations reject symlink traversal. Desktop services and GIO resolve paths separately, so avoid folders another process can maliciously swap during a request.

## Verify or remove

`mcp-nemo --self-test` checks tool registration and a Unicode URI round-trip without a desktop or a selection. For the full test suite run the following commands from the checkout.

```sh
uv sync --frozen --python 3.12
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv run --frozen pytest
```

The tests use temporary directories, a real MCP stdio session, synthetic files and mocked desktop commands. When system GI bindings are available, a separate test loads the real extension with an isolated home and activates the menu without a live Nemo session.

For a desktop smoke test, select two disposable files with spaces and accented names in an allowed folder. Send them once, ask the client to call `get_selection`, verify both paths, then check that the old handle fails after the timeout. Confirm the originals remain unchanged.

To remove the integration, disconnect the client and remove the installed `mcp_nemo_menu.py` and the launcher symlink you created. The menu disappears on the next start of Nemo. The configuration may be retained for a later install.

## License

[MIT](LICENSE)

## Releases

The [deployment guide](DEPLOY.md) covers GitHub Actions releases, signature
verification, optional six-hour updates and rollback. Pull requests and tags
run the locked test suite, type checks, dependency audit, secret scan and CodeQL.

On a fresh installation from the signed release, run
`~/.local/share/mcp-nemo/current/scripts/install-desktop` to link the extension
to the active version. Nemo loads extension changes at its next start.
