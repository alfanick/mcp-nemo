# Signed per-user upgrades

Run the installer as the user who runs MCPProxy. It needs Linux, Python 3.12
or newer, uv with uvx, and a working `mcpproxy upstream list -o json`.
Scheduling also needs a systemd user manager. Check the source of the
bootstrap script before using it. The installer verifies the release it
downloads, but cannot verify its own original copy.

## First install

Run these commands in a trusted checkout. The executable name comes from
the repository's project metadata.

```sh
name=$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["name"])')
python3 scripts/update --install-timer
"$HOME/.local/bin/$name" --self-test
systemctl --user status "$name-update.timer"
```

Omit `--install-timer` for a manual install. The updater checks the latest
stable release immediately in either mode. It does not install desktop
integrations or edit MCPProxy configuration. If the upstream does not
exist on first install, the installer skips the restart. Register the
**absolute** path to `~/.local/bin/<name>` in MCPProxy using the upstream
name without the leading `mcp-`. The command must be able to reach its
dependencies in the host user session. Keep private arguments and tokens
in the local configuration.

Where available, `~/.local/share/<name>/current/scripts/install-desktop`
is a separate, explicit operation. The incident report server also copies
its stored script to `~/.mcpproxy/scripts/incident-brief.js` on every switch
as a regular file, including rollback.

## Verification and activation

The release source is the latest non-draft, non-prerelease GitHub release
of this project under `alfanick`. A release tag must be exactly `vX.Y.Z`.
Release assets must include the following files:

- `<name>-vX.Y.Z.tar.gz` from Git with a single `<name>-vX.Y.Z/` prefix
- `SHA256SUMS` with exactly one matching archive entry
- `<name>-vX.Y.Z.tar.gz.sigstore.json` for that archive

The updater checks the SHA-256 digest and runs Sigstore 4.2.0 identity
verification with the GitHub Actions issuer and the repository's
`.github/workflows/ci.yml` workflow at the exact release tag. A missing
asset, mismatch, unavailable verifier or unsafe archive aborts activation.

Each version has a separate environment in
`~/.local/share/<name>/releases/vX.Y.Z/`. The updater runs
`uv sync --locked --no-dev --python 3.12`, checks `--self-test` and
performs a stdio MCP initialization and tool listing before atomically
switching the `current` symlink. The stable command and updater paths in
`~/.local/bin` both point through `current`. Unrelated launchers are
never replaced.

Only the named upstream is restarted. A connected, non-quarantined
upstream with tools must appear within the readiness window. On failure
the previous release and any stored script are restored, and the updater
attempts to reconnect the previous upstream. No tool is automatically
approved. A first install has no previous release to reconnect.

## Operation and rollback

Using the same shell variable as above:

```sh
"$HOME/.local/bin/$name-update"
journalctl --user -u "$name-update.service" -n 50
"$HOME/.local/bin/$name-update" --rollback
systemctl --user disable --now "$name-update.timer"
```

These are independent operations for checking now, inspecting the log,
rolling back, and stopping scheduled checks. The persistent timer checks
at midnight, 06:00, noon and 18:00 local time with up to five minutes of
jitter. The active release and up to two preceding installations are
retained. Manual rollback holds the rejected tag until a newer stable
version is available. A second rollback requires another prior version.

The installer serializes concurrent runs with a per-project lock. An
interrupted staging operation may leave an inactive version directory.
The next run refuses to overwrite it. Confirm the `current` target and
history before moving such a directory aside for inspection.

Run the isolated updater tests with
`python3 -m unittest discover -s scripts`. They use temporary directories
and simulated releases and do not contact the real systemd manager or proxy.
