"""Offline release updater tests. No real proxy, downloads, timer or home changes."""

import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from unittest.mock import Mock, call, patch

LOADER = SourceFileLoader("release_updater", str(Path(__file__).with_name("update")))
SPEC = spec_from_loader(LOADER.name, LOADER)
assert SPEC is not None
u = module_from_spec(SPEC)
LOADER.exec_module(u)


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.root = self.home / "app"
        self.releases = self.root / "releases"
        self.releases.mkdir(parents=True)
        self.launchers = self.home / "bin"
        self.script = self.home / "scripts/incident-brief.js"
        self.live = self.root / "current"
        self.tag = "v1.2.3"
        patcher = patch.multiple(
            u,
            ROOT=self.root,
            RELEASES=self.releases,
            CURRENT=self.live,
            BIN=self.launchers,
            JS=self.script,
            UNITS=self.home / "units",
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def project(self, tag, parent=None):
        project = (parent or self.releases) / tag
        for filename in (
            f".venv/bin/{u.NAME}",
            "scripts/update",
            "src/mcp_incident_brief/incident-brief.js",
        ):
            file = project / filename
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(tag)
        return project

    def test_reject_bad_tags(self):
        for tag in ("main", "1.0.0", "v1.0.0-rc1", "v1.2.3/evil", "v01.0.0"):
            with self.subTest(tag=tag), self.assertRaises(RuntimeError):
                u.version(tag)
        self.assertGreater(u.version("v1.10.0"), u.version("v1.9.9"))

    def test_reject_drafts_and_prereleases(self):
        for key in ("draft", "prerelease"):
            metadata = {"tag_name": self.tag, "draft": False, "prerelease": False} | {key: True}
            with (
                patch.object(u, "download", return_value=json.dumps(metadata)),
                self.assertRaises(RuntimeError),
            ):
                u.latest()

    def test_identity_bound_to_tag_workflow(self):
        asset = f"{u.NAME}-{self.tag}.tar.gz"
        digest = hashlib.sha256(b"asset").hexdigest()
        sums = f"{digest}  {asset}\n".encode()
        with (
            patch.object(u, "download", side_effect=[b"asset", b"signed", sums]),
            patch.object(u, "run") as invoke,
        ):
            self.assertEqual(u.verify(self.tag, self.home).name, asset)
        argv = invoke.call_args.args
        self.assertEqual(
            argv[:6], ("uvx", "--from", "sigstore==4.2.0", "sigstore", "verify", "identity")
        )
        self.assertIn(
            f"https://github.com/alfanick/{u.NAME}/.github/workflows/ci.yml@refs/tags/{self.tag}",
            argv,
        )
        self.assertIn("https://token.actions.githubusercontent.com", argv)

    def test_reject_checksum_and_signature_failure(self):
        asset = f"{u.NAME}-{self.tag}.tar.gz"
        digest = hashlib.sha256(b"asset").hexdigest()
        sums = f"{digest}  {asset}\n".encode()
        for text in (b"", sums + sums, sums.replace(b".gz", b".zip")):
            with (
                patch.object(u, "download", side_effect=[b"asset", b"signed", text]),
                patch.object(u, "run") as run,
                self.assertRaises(RuntimeError),
            ):
                u.verify(self.tag, self.home)
            run.assert_not_called()
        with (
            patch.object(u, "download", side_effect=[b"asset", b"signed", sums]),
            patch.object(u, "run", side_effect=RuntimeError("sigstore failed")),
            self.assertRaisesRegex(RuntimeError, "sigstore failed"),
        ):
            u.verify(self.tag, self.home)

    def test_reject_unsafe_tar_entries(self):
        archive = self.home / "test.tar.gz"
        prefix = f"{u.NAME}-{self.tag}"
        for name, kind in (
            ("wrong/x", tarfile.REGTYPE),
            (prefix + "/../x", tarfile.REGTYPE),
            (prefix + "/link", tarfile.SYMTYPE),
            (prefix + "/.venv/f", tarfile.REGTYPE),
        ):
            with tarfile.open(archive, "w:gz") as dest:
                member = tarfile.TarInfo(name)
                member.type = kind
                dest.addfile(member)
            with self.assertRaisesRegex(RuntimeError, "archive entry"):
                u.extract(archive, self.home, self.tag)

    def test_extract_checks_package_metadata(self):
        archive = self.home / "release.tar.gz"
        with tarfile.open(archive, "w:gz") as dest:
            for name, value in {
                "pyproject.toml": f'[project]\nname="{u.NAME}"\nversion="{self.tag[1:]}"',
                "uv.lock": "lock",
                "scripts/update": "#!/usr/bin/env python3",
            }.items():
                member = tarfile.TarInfo(f"{u.NAME}-{self.tag}/{name}")
                member.size = len(value)
                dest.addfile(member, io.BytesIO(value.encode()))
        project = u.extract(archive, self.home, self.tag)
        self.assertTrue((project / "scripts/update").stat().st_mode & 0o100)

    def test_empty_tools_fail_smoke(self):
        with (
            patch.object(u, "run", return_value='{"id": 2,"result":{"tools":[]}}'),
            self.assertRaisesRegex(RuntimeError, "tools/list"),
        ):
            u.smoke(self.home)

    def test_restart_requires_live_approved_tools(self):
        ok = {"connected": True, "quarantined": False, "tool_count": 2}
        with (
            patch.object(u, "run") as invoke,
            patch.object(
                u,
                "upstream",
                side_effect=[
                    ok | {"tool_count": 0},
                    ok | {"quarantined": True},
                    ok | {"connected": False},
                    ok,
                ],
            ),
            patch.object(u.time, "sleep") as sleep,
        ):
            u.restart()
        invoke.assert_called_once_with("mcpproxy", "upstream", "restart", u.UPSTREAM, timeout=60)
        self.assertEqual(sleep.call_count, 3)

    def test_restore_after_failed_restart(self):
        self.project(self.tag)
        self.project("v1.2.4")
        with (
            patch.object(u, "UPSTREAM", "incident-brief"),
            patch.object(u, "restart", side_effect=[RuntimeError("unhealthy"), None]) as restart,
        ):
            u.activate(self.tag, None, False)
            restart.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "unhealthy"):
                u.activate("v1.2.4", self.tag, True)
        self.assertEqual(restart.call_count, 2)
        self.assertEqual(u.active(), self.tag)
        self.assertEqual(self.script.read_text(), self.tag)
        self.assertFalse(self.script.is_symlink())
        for name in (u.NAME, u.NAME + "-update"):
            self.assertEqual((self.launchers / name).read_text(), self.tag)

    def test_preserve_unmanaged_launchers(self):
        self.project(self.tag)
        self.launchers.mkdir()
        other = self.launchers / u.NAME
        other.write_text("user program")
        with self.assertRaisesRegex(RuntimeError, "Unmanaged"):
            u.activate(self.tag, None, False)
        self.assertEqual(other.read_text(), "user program")

    def test_history_lifecycle_and_manual_hold(self):
        current = Mock()

        def extract(archive, folder, tag):
            return self.project(tag, folder)

        with (
            patch.object(u, "latest", current),
            patch.object(u, "verify"),
            patch.object(u, "extract", side_effect=extract),
            patch.object(u, "run") as run,
            patch.object(u, "smoke"),
            patch.object(u, "upstream", side_effect=[None, {}, {}, {}, {}]),
            patch.object(u, "restart") as restart,
        ):
            for v in range(4):
                current.return_value = f"v1.0.{v}"
                u.install(False)
            self.assertEqual(len(list(self.releases.iterdir())), 3)
            self.assertEqual(restart.call_count, 3)
            self.assertEqual(run.call_count, 4)
            u.install(True)
            self.assertEqual(u.active(), "v1.0.2")
            u.install(False)
            self.assertEqual(u.active(), "v1.0.2")
            self.assertEqual(restart.call_count, 4)

    def test_timer_scope(self):
        with patch.object(u, "run") as invoke:
            u.timer()
        name = u.NAME + "-update"
        self.assertIn("00,06,12,18", (u.UNITS / (name + ".timer")).read_text())
        self.assertEqual(
            invoke.call_args_list,
            [
                call("systemctl", "--user", "daemon-reload"),
                call("systemctl", "--user", "enable", "--now", name + ".timer"),
            ],
        )
