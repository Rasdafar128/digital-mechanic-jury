"""Tests for the shared-server installer without network, root or a systemd daemon."""

import contextlib
import errno
import hashlib
import io
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools import deploy_vast as deploy


class HostDeploymentTests(unittest.TestCase):
    def test_unknown_directory_aborts_without_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            guard = base / "another-app"
            guard.write_text("keep")
            with self.assertRaisesRegex(RuntimeError, "Каталог"):
                deploy.host_identity(base)
            self.assertEqual(list(base.iterdir()), [guard])
            self.assertEqual(guard.read_text(), "keep")

    def test_unmanaged_listener_is_never_stopped(self):
        with patch.object(deploy.socket, "socket") as sock, patch.object(deploy, "prop", return_value=""), \
                patch.object(deploy, "systemctl") as ctl:
            sock.return_value.__enter__.return_value.bind.side_effect = OSError(errno.EADDRINUSE, "used")
            with self.assertRaisesRegex(RuntimeError, "Порт занят"):
                deploy.check_host_port()
            ctl.assert_not_called()

    def test_resource_checks_reject_before_install(self):
        with patch.object(deploy.os, "getuid", return_value=0), patch.object(Path, "is_dir", return_value=True), \
                patch.object(Path, "read_text", return_value="MemAvailable: 120000 kB\n"), \
                patch.object(deploy, "host_identity", return_value=None), patch.object(deploy, "check_host_port"), \
                patch.object(subprocess, "run"), patch.object(deploy.shutil, "disk_usage", return_value=SimpleNamespace(free=800*deploy.MIB)):
            with self.assertRaisesRegex(RuntimeError, "Недостаточно"):
                deploy.preflight_host(Path("/opt/not-a-real-app"), 1)

    def test_service_account_permissions_and_rollback(self):
        user = SimpleNamespace(pw_uid=12345, pw_gid=12346)
        with tempfile.TemporaryDirectory() as tmp, patch.object(os, "chown"), \
                patch.object(subprocess, "run") as compile_check, patch.object(deploy, "check_host_port"), \
                patch.object(deploy, "prop", return_value="active"), patch.object(deploy, "systemctl") as ctl:
            base = Path(tmp)
            old, new = base/"releases"/"one", base/"releases"/"two"
            old.mkdir(parents=True)
            new.mkdir()
            (old/"server.py").write_text("")
            (new/"server.py").write_text("")
            with patch.object(deploy, "unit_path", return_value=base/"test.service"), \
                    patch.object(deploy, "host_healthy", return_value=True):
                deploy.activate_host(base, old, user, None)
            self.assertEqual((base/"current").resolve(), old.resolve())
            unit = (base/"test.service").read_text()
            self.assertIn("User=digital-mechanic-svc", unit)
            self.assertIn("ProtectSystem=strict", unit)
            self.assertIn("PORT=18080", unit)
            self.assertEqual(compile_check.call_args.kwargs["user"], user.pw_uid)
            self.assertEqual((old/"server.py").stat().st_mode & 0o777, 0o640)
            with patch.object(deploy, "unit_path", return_value=base/"test.service"), \
                    patch.object(deploy, "host_healthy", return_value=False), patch.object(deploy.time, "sleep"):
                with self.assertRaisesRegex(RuntimeError, "проверку"):
                    deploy.activate_host(base, new, user, None)
            self.assertEqual((base/"current").resolve(), old.resolve())
            for call in ctl.call_args_list:
                self.assertIn(call.args[-1], (deploy.HOST_UNIT, "daemon-reload"))

    def test_external_verification_requires_global_address_and_matching_asset(self):
        expected = hashlib.sha256(b"asset").digest()
        def verify(address, asset):
            with patch.object(deploy.socket, "getaddrinfo", return_value=[(0, 0, 0, "", (address, 18080))]), \
                    patch.object(deploy.http.client, "HTTPConnection") as connect:
                health_reply, asset_reply = Mock(status=200), Mock(status=200)
                health_reply.read.return_value = b'{"status":"ok"}'
                asset_reply.read.return_value = asset
                connect.return_value.getresponse.side_effect = [health_reply, asset_reply]
                return deploy.verify_public("test.example", expected)
        self.assertFalse(verify("127.0.0.1", b"asset"))
        self.assertFalse(verify("8.8.8.8", b"another version"))
        self.assertTrue(verify("8.8.8.8", b"asset"))

    def test_cli_requires_external_check_before_printing_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root/"tools"/"deploy_vast.py"
            script.parent.mkdir()
            script.write_text("# transport fixture")
            (root/"static").mkdir()
            (root/"static"/"app.js").write_text("demo")
            calls = []
            def ssh(args, **kwargs):
                remote = shlex.split(args[-1])
                calls.append(remote[3:])
                self.assertEqual(remote[4], "hostvds")
                self.assertGreater(int(remote[5]), 0)
                return subprocess.CompletedProcess(args, 0, stdout=b"{}")
            with patch.object(deploy, "__file__", str(script)), patch.object(deploy, "FILES", ("static/app.js",)), \
                    patch.object(sys, "argv", ["deploy", "--hostvds", "root@test.example", "22"]), \
                    patch.object(subprocess, "run", side_effect=ssh), patch.object(deploy, "verify_public", return_value=False), \
                    contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(deploy.upload(), 3)
            self.assertEqual([r[0] for r in calls], ["--probe", "--receive"])
            self.assertNotIn("http://", output.getvalue())


if __name__ == "__main__":
    unittest.main()
