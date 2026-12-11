from contextlib import redirect_stderr, redirect_stdout
import hashlib
from http.client import IncompleteRead
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from tunnel_master.settings import Settings
from tunnel_master import __main__ as entrypoint, setup


class TemporarySettings(Settings):
    @property
    def runtime_dir(self):
        return self.home / "runtime"


class Reply(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.settings = TemporarySettings(self.root / "person with spaces")
        self.settings.ensure_dirs()

    def cli(self):
        self.settings.cli.parent.mkdir(parents=True, exist_ok=True)
        self.settings.cli.write_text("test binary")

    def fake_runner(self, *, provider=None, owned=False, foreign=False, login_fails=False):
        calls = []
        state = {"provider": provider}

        def run(arguments, **options):
            calls.append((arguments, options))
            if arguments[:3] == ["systemctl", "--user", "show"]:
                path = "/other/code" if foreign else str(self.settings.cli)
                output = f"LoadState=loaded\nExecStart={{ path={path} ; argv[]=private ; }}\n" if owned or foreign else "LoadState=not-found\nExecStart=\n"
                return subprocess.CompletedProcess(arguments, 0, output, "")
            if arguments[-3:] == ["tunnel", "user", "show"]:
                labels = {"github": "GitHub Account", "microsoft": "Microsoft Account"}
                output = "logged in with provider " + labels[state["provider"]] if state["provider"] else "not logged in"
                return subprocess.CompletedProcess(arguments, 0, output, "")
            if "login" in arguments:
                if login_fails:
                    raise RuntimeError("Authentication failed")
                state["provider"] = arguments[-1]
            return subprocess.CompletedProcess(arguments, 0, "", "")

        return calls, run

    def test_application_copy_is_self_contained_and_omits_private_source_files(self):
        source = self.root / "source"
        package = source / "tunnel_master"
        (package / "static").mkdir(parents=True)
        (package / "__init__.py").write_text("")
        (package / "__main__.py").write_text("print('ok')")
        (package / "static/index.html").write_text("hello")
        (package / "__pycache__").mkdir()
        (package / "__pycache__/stale.pyc").write_bytes(b"cache")
        (package / "config.json").write_text("private configuration")
        setup.install_application(self.settings, source)
        installed = self.settings.install_dir / "app/tunnel_master"
        self.assertEqual((installed / "static/index.html").read_text(), "hello")
        self.assertFalse((installed / "config.json").exists())
        self.assertFalse((installed / "__pycache__").exists())
        wrapper = self.settings.home / ".local/bin/vscode-tunnel-master"
        self.assertIn(str(self.settings.install_dir / "app"), wrapper.read_text())
        self.assertNotIn(str(source), wrapper.read_text())
        (package / "__main__.py").write_text("print('updated')")
        setup.install_application(self.settings, source)
        self.assertEqual((installed / "__main__.py").read_text(), "print('updated')")
        setup.install_application(self.settings, self.settings.install_dir / "app")
        self.assertEqual((installed / "__main__.py").read_text(), "print('updated')")

    def test_foreign_wrapper_is_preserved(self):
        source = self.root / "source/tunnel_master"
        source.mkdir(parents=True)
        (source / "__init__.py").touch()
        (source / "__main__.py").touch()
        wrapper = self.settings.home / ".local/bin/vscode-tunnel-master"
        wrapper.parent.mkdir(parents=True)
        wrapper.write_text("unrelated")
        with self.assertRaises(RuntimeError):
            setup.install_application(self.settings, source.parent)
        self.assertEqual(wrapper.read_text(), "unrelated")

    def test_services_refuse_foreign_units_before_writing_anything(self):
        wrapper = self.settings.home / ".local/bin/vscode-tunnel-master"
        wrapper.parent.mkdir(parents=True)
        wrapper.write_text(setup.MARKER)
        units = self.settings.home / ".config/systemd/user"
        units.mkdir(parents=True)
        (units / setup.WATCHDOG_TIMER).write_text("unrelated timer")
        with patch.object(setup, "_systemctl") as command:
            with self.assertRaises(RuntimeError):
                setup.install_services(self.settings)
            command.assert_not_called()
        self.assertFalse((units / setup.WEB_UNIT).exists())

    def archive(self, *, link=False):
        content = b"official binary"
        result = io.BytesIO()
        with tarfile.open(fileobj=result, mode="w:gz") as bundle:
            item = tarfile.TarInfo("code")
            if link:
                item.type = tarfile.SYMTYPE
                item.linkname = "/etc/passwd"
            else:
                item.size = len(content)
            bundle.addfile(item, None if link else io.BytesIO(content))
        return result.getvalue(), content

    def download(self, archive, *, expected=None):
        url = "https://vscode.download.prss.microsoft.com/download/code.tar.gz"
        metadata = json.dumps({"url": url, "sha256hash": expected or hashlib.sha256(archive).hexdigest(), "productVersion": "test"}).encode()

        def open_url(address, **options):
            return Reply(metadata if "/api/update/" in address else archive, address)

        return open_url

    def test_download_verifies_official_checksum_and_installs_only_code(self):
        archive, binary = self.archive()
        with patch.object(setup.platform, "system", return_value="Linux"), patch.object(setup.platform, "machine", return_value="aarch64"), \
                patch.object(setup, "urlopen", side_effect=self.download(archive)) as download, patch.object(setup, "_run"):
            result = setup.install_cli(self.settings)
        self.assertTrue(result["installed"])
        self.assertIn("cli-linux-arm64", download.call_args_list[0].args[0])
        self.assertEqual(self.settings.cli.read_bytes(), binary)
        self.assertEqual(self.settings.cli.stat().st_mode & 0o777, 0o755)

    def test_checksum_failure_or_link_archive_never_installs_binary(self):
        for link in (False, True):
            with self.subTest(link=link):
                archive, _ = self.archive(link=link)
                download = self.download(archive, expected=None if link else "0" * 64)
                with patch.object(setup.platform, "system", return_value="Linux"), patch.object(setup.platform, "machine", return_value="x86_64"), \
                        patch.object(setup, "urlopen", side_effect=download), patch.object(setup, "_run"):
                    with self.assertRaisesRegex(RuntimeError, "code 실행 파일" if link else "SHA256 검증"):
                        setup.install_cli(self.settings)
                self.assertFalse(self.settings.cli.exists())

    def test_existing_cli_is_not_downloaded_or_replaced(self):
        self.cli()
        version = subprocess.CompletedProcess([], 0, "code 1.150.0 (commit example)\n", "")
        with patch.object(setup, "urlopen") as download, patch.object(setup, "_run", return_value=version):
            result = setup.install_cli(self.settings)
            self.assertFalse(result["installed"])
            self.assertEqual(result["version"], "1.150.0")
            download.assert_not_called()
        self.assertEqual(self.settings.cli.read_text(), "test binary")

    def test_network_open_and_interrupted_reads_have_download_retry_guidance(self):
        archive, _ = self.archive()
        download = self.download(archive)
        cases = (("metadata", "open", URLError("private remote detail")),
                 ("archive", "open", HTTPError("https://example.test", 503, "private reason", {}, None)),
                 ("metadata", "read", TimeoutError("private timeout")),
                 ("archive", "read", IncompleteRead(b"private response", 100)))
        for stage, operation, error in cases:
            with self.subTest(stage=stage, operation=operation):
                def open_url(address, **options):
                    selected = ("metadata" if "/api/update/" in address else "archive") == stage
                    if selected and operation == "open":
                        raise error
                    response = download(address, **options)
                    if selected and operation == "read":
                        def broken_read(size):
                            raise error
                        response.read = broken_read
                    return response

                with patch.object(setup, "urlopen", side_effect=open_url):
                    with self.assertRaises(RuntimeError) as failure:
                        setup.install_cli(self.settings)
                self.assertEqual(str(failure.exception), setup.DOWNLOAD_ERROR)
                self.assertFalse(self.settings.cli.exists())

    def test_local_archive_write_error_is_not_reported_as_network_failure(self):
        archive, _ = self.archive()
        original = Path.open

        def open_path(path, *arguments, **options):
            if path.name == "cli.tar.gz" and arguments == ("wb",):
                raise PermissionError("local destination denied")
            return original(path, *arguments, **options)

        with patch.object(setup, "urlopen", side_effect=self.download(archive)), patch.object(Path, "open", open_path):
            with self.assertRaisesRegex(PermissionError, "local destination denied"):
                setup.install_cli(self.settings)
        self.assertFalse(self.settings.cli.exists())

    def test_install_progress_is_visible_before_download_and_services_start(self):
        class Output(io.StringIO):
            flushes = 0

            def flush(self):
                self.flushes += 1
                super().flush()

        for existing in (False, True):
            with self.subTest(existing=existing):
                if existing:
                    self.cli()
                output = Output()

                def install_cli(settings):
                    self.assertIn("재사용" if existing else "다운로드", output.getvalue())
                    self.assertGreater(output.flushes, 0)
                    return {"installed": not existing, "version": "1.150.0"}

                def install_services(settings):
                    self.assertIn("사용자 관리 서비스", output.getvalue())
                    self.assertGreater(output.flushes, 1)

                with patch.object(entrypoint, "os", SimpleNamespace(getuid=lambda: 1000)), \
                        patch.object(Settings, "load", return_value=self.settings), \
                        patch.object(setup, "install_cli", side_effect=install_cli), \
                        patch.object(setup, "install_application"), patch.object(setup, "install_services", side_effect=install_services), \
                        redirect_stdout(output):
                    result = entrypoint.main(["install", "--port", "9876"])
                self.assertEqual(result, 0)
                self.assertIn("버전 1.150.0", output.getvalue())
                self.assertIn("앱 설치 완료. 관리 화면: http://127.0.0.1:9876", output.getvalue())
                self.assertIn("~/.local/bin/vscode-tunnel-master register", output.getvalue())

    def test_failed_download_does_not_report_install_complete_or_start_services(self):
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(entrypoint, "os", SimpleNamespace(getuid=lambda: 1000)), \
                patch.object(Settings, "load", return_value=self.settings), \
                patch.object(setup, "install_cli", side_effect=RuntimeError(setup.DOWNLOAD_ERROR)), \
                patch.object(setup, "install_application") as application, patch.object(setup, "install_services") as services, \
                redirect_stdout(output), redirect_stderr(errors):
            result = entrypoint.main(["install"])
        self.assertEqual(result, 1)
        self.assertIn(setup.DOWNLOAD_ERROR, errors.getvalue())
        self.assertNotIn("설치 완료", output.getvalue())
        application.assert_not_called()
        services.assert_not_called()

    def test_fresh_registration_completes_auth_before_install_and_shares_runtime(self):
        self.cli()
        calls, runner = self.fake_runner()
        with patch.object(setup, "_run", side_effect=runner), patch.dict(setup.os.environ, {"VSCODE_CLI_ACCESS_TOKEN": "do-not-forward"}):
            result = setup.register(self.settings, "my-tunnel", "github", True)
        self.assertTrue(result["login_performed"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["state"], "starting")
        login = next(index for index, (command, _) in enumerate(calls) if "login" in command)
        install = next(index for index, (command, _) in enumerate(calls) if "install" in command)
        self.assertLess(login, install)
        self.assertTrue(calls[login][1]["interactive"])
        self.assertNotIn("VSCODE_CLI_ACCESS_TOKEN", calls[login][1]["env"])
        self.assertEqual(calls[login][1]["env"]["TMPDIR"], str(self.settings.runtime_dir))
        self.assertEqual(Settings.load(self.settings.home).name, "my-tunnel")
        dropin = self.settings.home / ".config/systemd/user/code-tunnel.service.d/50-vscode-tunnel-master.conf"
        self.assertIn("RuntimeDirectoryPreserve=yes", dropin.read_text())
        self.assertIn("KillSignal=SIGINT", dropin.read_text())
        self.assertIn(str(self.settings.runtime_dir), dropin.read_text())

    def test_matching_provider_skips_oauth_unless_reauth_is_requested(self):
        self.cli()
        self.settings.name = "my-tunnel"
        self.settings.data_dir.mkdir(parents=True)
        (self.settings.data_dir / "code_tunnel.json").write_text(json.dumps({"name": "my-tunnel"}))
        for reauth in (False, True):
            with self.subTest(reauth=reauth):
                calls, runner = self.fake_runner(provider="github", owned=True)
                with patch.object(setup, "_run", side_effect=runner):
                    result = setup.register(self.settings, "my-tunnel", "github", True, reauth)
                self.assertEqual(result["login_performed"], reauth)
                self.assertEqual(sum("login" in command for command, _ in calls), int(reauth))

    def test_switching_saved_provider_requires_explicit_reauthentication(self):
        self.cli()
        calls, runner = self.fake_runner(provider="github")
        with patch.object(setup, "_run", side_effect=runner):
            with self.assertRaisesRegex(RuntimeError, "--reauth"):
                setup.register(self.settings, "my-tunnel", "microsoft", True)
        self.assertFalse(any("login" in command or "install" in command for command, _ in calls))

    def test_different_registered_name_and_foreign_service_are_not_taken_over(self):
        self.cli()
        self.settings.data_dir.mkdir(parents=True)
        registered = self.settings.data_dir / "code_tunnel.json"
        registered.write_text(json.dumps({"name": "existing-owner"}))
        with patch.object(setup, "_run") as command:
            with self.assertRaises(RuntimeError):
                setup.register(self.settings, "my-tunnel", "github", True)
            command.assert_not_called()
        registered.unlink()
        calls, runner = self.fake_runner(foreign=True)
        with patch.object(setup, "_run", side_effect=runner):
            with self.assertRaises(RuntimeError):
                setup.register(self.settings, "my-tunnel", "github", True)
        self.assertFalse(any("login" in command or "install" in command for command, _ in calls))

    def test_official_unregister_null_record_can_be_registered_again(self):
        self.cli()
        self.settings.name = "my-tunnel"
        self.settings.data_dir.mkdir(parents=True)
        (self.settings.data_dir / "code_tunnel.json").write_text("null\n")
        calls, runner = self.fake_runner(provider="github", owned=True)
        with patch.object(setup, "_run", side_effect=runner):
            result = setup.register(self.settings, "my-tunnel", "github", True)
        self.assertTrue(result["registered"])
        self.assertFalse(result["login_performed"])
        self.assertTrue(any("install" in command for command, _ in calls))

    def test_malformed_registration_record_is_not_treated_as_unregistered(self):
        self.settings.data_dir.mkdir(parents=True)
        record = self.settings.data_dir / "code_tunnel.json"
        for content in ("{", "[]", '{}', '{"name": null}'):
            with self.subTest(content=content):
                record.write_text(content)
                with self.assertRaises(RuntimeError):
                    setup._registered_name(self.settings)
                self.assertEqual(record.read_text(), content)

    def test_failed_login_never_installs_service_or_saves_registration(self):
        self.cli()
        calls, runner = self.fake_runner(login_fails=True)
        with patch.object(setup, "_run", side_effect=runner):
            with self.assertRaises(RuntimeError):
                setup.register(self.settings, "my-tunnel", "github", True)
        self.assertFalse(any("install" in command for command, _ in calls))
        self.assertFalse((self.settings.config_dir / "config.json").exists())
        self.assertFalse((self.settings.home / ".config/systemd/user/code-tunnel.service.d").exists())

    @unittest.skipIf(os.getuid() == 0, "registration intentionally refuses root")
    def test_registration_script_sets_bus_environment_without_parent_exports(self):
        runtime = Path("/run/user") / str(os.getuid())
        if not runtime.is_dir() or runtime.stat().st_uid != os.getuid():
            self.skipTest("a user runtime directory is needed for this shell integration check")
        wrapper = self.settings.home / ".local/bin/vscode-tunnel-master"
        wrapper.parent.mkdir(parents=True)
        wrapper.write_text("#!/usr/bin/python3\nimport json, os, sys\nprint(json.dumps({"
                           "'runtime': os.environ.get('XDG_RUNTIME_DIR'), "
                           "'bus': os.environ.get('DBUS_SESSION_BUS_ADDRESS'), 'arguments': sys.argv[1:]}))\n")
        wrapper.chmod(0o755)
        script = Path(__file__).resolve().parents[1] / "scripts/register-tunnel.sh"
        for inherited in ({}, {"XDG_RUNTIME_DIR": "/wrong/runtime", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/wrong/bus"}):
            with self.subTest(inherited=bool(inherited)):
                result = subprocess.run(["bash", str(script), "--name", "my-tunnel"], text=True, capture_output=True,
                                        env={"PATH": "/usr/bin:/bin", "HOME": str(self.settings.home), **inherited}, check=True)
                value = json.loads(result.stdout)
                self.assertEqual(value["runtime"], str(runtime))
                self.assertEqual(value["bus"], "unix:path=" + str(runtime / "bus"))
                self.assertEqual(value["arguments"], ["register", "--name", "my-tunnel"])


if __name__ == "__main__":
    unittest.main()
