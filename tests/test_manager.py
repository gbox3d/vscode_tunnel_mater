import json
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tunnel_master.manager import Manager, STARTUP_GRACE, bounded_run, parse_status
from tunnel_master.settings import Settings


GROUP = "/user.slice/user-1000.slice/user@1000.service/app.slice/code-tunnel.service"


class FakeRunner:
    def __init__(self, settings):
        self.settings = settings
        self.active = "active"
        self.load_state = "loaded"
        self.group = GROUP
        self.started = 800_000_000
        self.show_error = False
        self.cli_error = False
        self.journal_error = False
        self.command_error = False
        self.executable = str(settings.cli)
        self.tunnel = {"tunnel": "Connected", "name": settings.name, "has_editor_link": True}
        self.journal = ""
        self.calls = []

    def __call__(self, args, *, timeout, env):
        self.calls.append(list(args))
        if args[:3] == ["systemctl", "--user", "show"]:
            if self.show_error:
                return 1, "private system failure"
            return 0, "\n".join(["LoadState=" + self.load_state, "ActiveState=" + self.active, "SubState=running",
                                 "ControlGroup=" + self.group, "MainPID=101",
                                 "ExecStart={ path=" + self.executable + " ; argv[]=" + self.executable + " tunnel service internal-run ; }",
                                 "ExecMainStartTimestampMonotonic=" + str(self.started)])
        if args[:2] == ["systemctl", "--user"]:
            if self.command_error:
                return 1, "private command output"
            self.active = "inactive" if args[2] == "stop" else "active"
            return 0, ""
        if args[0] == str(self.settings.cli):
            if self.cli_error:
                return -1, "private CLI text"
            assert env["VSCODE_CLI_DATA_DIR"] == str(self.settings.data_dir)
            assert env["TMPDIR"] == str(self.settings.runtime_dir)
            return 0, json.dumps({"service_installed": True, "tunnel": self.tunnel})
        if args[0] == "journalctl":
            return (1, "private journal failure") if self.journal_error else (0, self.journal)
        raise AssertionError("unexpected command: " + repr(args))

    def actions(self):
        return [args[2] for args in self.calls if args[:2] == ["systemctl", "--user"] and args[2] != "show"]


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.settings = Settings(self.root / "home", name="local-tunnel")
        self.settings.cli.parent.mkdir(parents=True)
        self.settings.cli.write_text("fixture CLI")
        self.proc = self.root / "proc"
        self.proc.mkdir()
        self.now = 1_800_000_000.0
        self.monotonic = 1000.0
        self.network = True
        self.runner = FakeRunner(self.settings)
        self.manager = Manager(self.settings, self.runner, proc_root=self.proc,
                               clock=lambda: self.now, monotonic=lambda: self.monotonic,
                               reachable=lambda: self.network)

    def process(self, pid, *, group=GROUP, sockets=(), binary="/opt/code", argv=None, uid=None):
        base = self.proc / str(pid)
        base.mkdir()
        (base / "cgroup").write_text("0::" + group + "\n")
        uid = os.getuid() if uid is None else uid
        (base / "status").write_text("Uid:\t%d\t%d\t%d\t%d\n" % (uid, uid, uid, uid))
        (base / "cmdline").write_bytes(b"\0".join(part.encode() for part in
                                               (argv or [binary, "tunnel", "service", "internal-run"])) + b"\0")
        (base / "exe").symlink_to(binary)
        (base / "fd").mkdir()
        (base / "net").mkdir()
        tcp = "header\n"
        for index, inode in enumerate(sockets):
            (base / "fd" / str(index + 3)).symlink_to("socket:[%s]" % inode)
            tcp += "  0: 0100007F:A123 01020304:01BB 01 0:0 00:0 0 1000 0 %s\n" % inode
        (base / "net" / "tcp").write_text(tcp)
        (base / "net" / "tcp6").write_text("header\n")
        return base

    def state(self):
        return json.loads(self.manager.state_path.read_text())

    def test_status_is_read_only_and_not_configured_is_explicit(self):
        self.settings.name = ""
        before = set(self.root.rglob("*"))
        result = self.manager.status()
        self.assertEqual(result["state"], "not_configured")
        self.assertIsNone(result["service_active"])
        self.assertIsNone(result["process_count"])
        self.assertIsNone(result["socket_count"])
        self.assertEqual(set(self.root.rglob("*")), before)
        self.assertFalse(self.runner.calls)

    def test_connected_host_with_owned_external_socket_is_healthy(self):
        self.process(101, sockets=(123,))
        result = self.manager.status()
        self.assertEqual(result["state"], "healthy")
        self.assertEqual(result["process_count"], 1)
        self.assertEqual(result["socket_count"], 1)
        self.assertEqual(result["url"], "https://vscode.dev/tunnel/local-tunnel")
        self.assertIn("브라우저 계정 권한은 별도", result["detail"])

    def test_updated_child_in_unit_descendant_supplies_relay_socket(self):
        self.process(101, binary="/opt/code (deleted)")
        self.process(102, group=GROUP + "/update", binary="/tmp/code-new", sockets=(456,))
        result = self.manager.status()
        self.assertEqual(result["state"], "healthy")
        self.assertEqual(result["process_count"], 2)
        self.assertEqual(result["socket_count"], 1)

    def test_other_units_and_non_code_children_cannot_make_host_healthy(self):
        self.process(101)
        self.process(102, group=GROUP + "-other", sockets=(456,))
        self.process(103, group=GROUP + "/editor", binary="/opt/node", sockets=(789,))
        self.process(104, group=GROUP + "/helper", argv=["code", "--version"], sockets=(890,))
        self.process(105, uid=os.getuid() + 1, sockets=(999,))
        result = self.manager.status()
        self.assertEqual(result["state"], "degraded")
        self.assertEqual((result["process_count"], result["socket_count"]), (1, 0))

    def test_network_table_socket_without_owned_fd_is_not_counted(self):
        base = self.process(101)
        with (base / "net" / "tcp").open("a") as stream:
            stream.write("0: 0100007F:A123 01020304:01BB 01 0:0 00:0 0 1000 0 456\n")
        self.assertEqual(self.manager.status()["state"], "degraded")

    def test_loopback_socket_is_not_a_relay_connection(self):
        base = self.process(101, sockets=(123,))
        path = base / "net" / "tcp"
        path.write_text(path.read_text().replace("01020304:01BB", "0100007F:1234"))
        self.assertEqual(self.manager.status()["socket_count"], 0)

    def test_socket_during_authentication_is_not_connected(self):
        self.process(101, sockets=(123,))
        self.runner.tunnel["tunnel"] = "Disconnected"
        self.runner.journal = "Enter code SECRET-CODE at https://github.com/login/device\n"
        result = self.manager.watchdog()
        self.assertEqual(result["state"], "needs_login")
        self.assertEqual(result["watchdog"]["action"], "needs_login")
        self.assertNotIn("SECRET", json.dumps(result) + self.manager.state_path.read_text())
        self.assertFalse(self.runner.actions())

    def test_mismatched_name_never_gets_a_healthy_link(self):
        self.process(101, sockets=(123,))
        self.runner.tunnel["name"] = "another-name"
        result = self.manager.status()
        self.assertEqual(result["state"], "degraded")
        self.assertEqual(result["url"], "")

    def test_latest_connected_marker_supersedes_older_login_error(self):
        self.process(101, sockets=(123,))
        self.runner.journal = "established host relay primary session\nBad credentials\n"
        self.assertEqual(self.manager.status()["state"], "healthy")

    def test_private_official_log_classifies_without_exposing_raw_output(self):
        self.process(101, sockets=(123,))
        self.settings.data_dir.mkdir(parents=True)
        log = self.settings.data_dir / "tunnel-service.log"
        stamp = datetime.fromtimestamp(self.now, timezone.utc).isoformat()
        log.write_text("[" + stamp + "] private text and Bad credentials\n")
        os.utime(log, (self.now, self.now))
        result = self.manager.status()
        self.assertEqual(result["state"], "needs_login")
        self.assertNotIn("private text", json.dumps(result))
        os.utime(log, (self.now - 301, self.now - 301))
        self.assertEqual(self.manager.status()["state"], "healthy")

    def test_old_log_error_before_current_launch_is_ignored(self):
        self.process(101, sockets=(123,))
        self.settings.data_dir.mkdir(parents=True)
        log = self.settings.data_dir / "tunnel-service.log"
        stamp = datetime.fromtimestamp(self.now - 250, timezone.utc).isoformat()
        log.write_text("[" + stamp + "] Bad credentials\nnew log content without an error\n")
        os.utime(log, (self.now, self.now))
        self.assertEqual(self.manager.status()["state"], "healthy")

    def test_open_banner_clears_older_error_and_disconnection_overrides_cached_status(self):
        self.process(101, sockets=(123,))
        self.runner.journal = "Open: https://vscode.dev/tunnel/local-tunnel\nBad credentials\n"
        self.runner.tunnel["last_fail_reason"] = "401 Bad credentials from before reconnect"
        self.assertEqual(self.manager.status()["state"], "healthy")
        self.runner.journal = "disconnected primary session\nOpen: https://vscode.dev/tunnel/local-tunnel\n"
        self.assertEqual(self.manager.status()["state"], "degraded")

    def test_undated_file_error_is_unknown_not_an_automatic_restart(self):
        self.process(101)
        self.settings.data_dir.mkdir(parents=True)
        log = self.settings.data_dir / "tunnel-service.log"
        log.write_text("Bad credentials\n")
        os.utime(log, (self.now, self.now))
        for _ in range(3):
            self.assertEqual(self.manager.watchdog()["state"], "unknown")
        self.assertFalse(self.runner.actions())

    def test_missing_registration_is_not_automatically_recreated(self):
        self.process(101)
        self.runner.journal = "failed to lookup tunnel: HTTP status 404 Not Found\n"
        for _ in range(3):
            self.assertEqual(self.manager.watchdog()["state"], "missing")
        self.assertFalse(self.runner.actions())

    def test_unknown_introspection_never_restarts(self):
        self.process(101)
        for field in ("show_error", "cli_error", "journal_error"):
            setattr(self.runner, field, True)
            for _ in range(3):
                self.assertEqual(self.manager.watchdog()["state"], "unknown")
            setattr(self.runner, field, False)
        self.assertFalse(self.runner.actions())

    def test_missing_unit_is_observed_absent_but_process_counts_are_unobserved(self):
        self.runner.load_state = "not-found"
        result = self.manager.status()
        self.assertEqual(result["state"], "not_configured")
        self.assertIs(result["service_active"], False)
        self.assertIsNone(result["process_count"])
        self.assertIsNone(result["socket_count"])

    def test_unavailable_service_observation_does_not_claim_it_is_stopped(self):
        self.runner.show_error = True
        result = self.manager.status()
        self.assertEqual(result["state"], "unknown")
        self.assertIsNone(result["service_active"])
        self.assertIsNone(result["process_count"])
        self.assertIsNone(result["socket_count"])

    def test_inactive_service_is_known_stopped_without_invented_counts(self):
        self.runner.active = "inactive"
        result = self.manager.status()
        self.assertEqual(result["state"], "stopped")
        self.assertIs(result["service_active"], False)
        self.assertIsNone(result["process_count"])
        self.assertIsNone(result["socket_count"])

    def test_partial_process_inventory_does_not_report_partial_counts_as_complete(self):
        self.process(101, sockets=(123,))
        unreadable = self.process(102)
        (unreadable / "status").write_text("unrecognized status")
        result = self.manager.status()
        self.assertEqual(result["state"], "unknown")
        self.assertIs(result["service_active"], True)
        self.assertIsNone(result["process_count"])
        self.assertIsNone(result["socket_count"])

    def test_partial_socket_inventory_keeps_known_process_count_only(self):
        self.process(101, sockets=(123,))
        unreadable = self.process(102)
        (unreadable / "fd").rmdir()
        result = self.manager.status()
        self.assertEqual(result["state"], "unknown")
        self.assertIs(result["service_active"], True)
        self.assertEqual(result["process_count"], 2)
        self.assertIsNone(result["socket_count"])

    def test_unreadable_process_observation_is_unknown(self):
        base = self.process(101)
        (base / "status").write_text("unrecognized status")
        self.assertEqual(self.manager.watchdog()["state"], "unknown")
        self.assertFalse(self.runner.actions())

    def test_startup_grace_does_not_count_failures(self):
        self.process(101)
        self.runner.started = int((self.monotonic - STARTUP_GRACE + 1) * 1_000_000)
        for _ in range(3):
            result = self.manager.watchdog()
            self.assertEqual(result["state"], "starting")
            self.assertEqual(result["watchdog"]["strikes"], 0)
        self.assertFalse(self.runner.actions())

    def test_two_failures_restart_once_and_cooldown_applies(self):
        self.process(101)
        first = self.manager.watchdog()
        self.assertEqual(first["watchdog"]["action"], "first_failure")
        self.assertEqual(first["watchdog"]["strikes"], 1)
        self.assertFalse(self.runner.actions())
        self.now += 20
        second = self.manager.watchdog()
        self.assertEqual(second["watchdog"]["action"], "automatic_restart")
        self.assertEqual(self.runner.actions(), ["restart"])
        self.assertEqual(second["state"], "starting")
        self.now += 130
        self.monotonic += 150
        for _ in range(3):
            self.assertEqual(self.manager.watchdog()["watchdog"]["action"], "cooldown")
        self.assertEqual(self.runner.actions(), ["restart"])
        self.assertEqual(self.manager.state_path.stat().st_mode & 0o777, 0o600)

    def test_healthy_check_clears_failure_strike(self):
        base = self.process(101)
        self.assertEqual(self.manager.watchdog()["watchdog"]["strikes"], 1)
        (base / "fd" / "3").symlink_to("socket:[456]")
        (base / "net" / "tcp").write_text("header\n0: 0100007F:A123 01020304:01BB 01 0:0 00:0 0 1000 0 456\n")
        result = self.manager.watchdog()
        self.assertEqual(result["state"], "healthy")
        self.assertEqual(result["watchdog"]["strikes"], 0)

    def test_network_outage_clears_strikes_and_preserves_profile(self):
        self.process(101)
        self.settings.data_dir.mkdir(parents=True)
        pointer = self.settings.data_dir / "code_tunnel.json"
        pointer.write_text("kept registration")
        self.assertEqual(self.manager.watchdog()["watchdog"]["strikes"], 1)
        self.network = False
        for _ in range(3):
            result = self.manager.watchdog()
            self.assertEqual(result["watchdog"]["action"], "network_unavailable")
            self.assertEqual(result["watchdog"]["strikes"], 0)
        self.assertFalse(self.runner.actions())
        self.assertEqual(pointer.read_text(), "kept registration")

    def test_inactive_service_stays_stopped_and_explicit_start_clears_intent(self):
        self.process(101)
        self.manager.action("stop")
        self.runner.calls.clear()
        for _ in range(3):
            result = self.manager.watchdog()
            self.assertEqual(result["state"], "stopped")
            self.assertEqual(result["watchdog"]["action"], "deliberately_stopped")
        self.assertFalse(self.runner.actions())
        self.manager.action("start")
        self.assertFalse(self.state()["manual_stop"])
        self.assertEqual(self.runner.actions(), ["start"])

    def test_external_stop_is_not_undone(self):
        self.runner.active = "inactive"
        for _ in range(3):
            self.assertEqual(self.manager.watchdog()["watchdog"]["action"], "stopped")
        self.assertFalse(self.runner.actions())

    def test_shared_operation_lock_prevents_mutations(self):
        self.process(101)
        with self.settings.operation_lock():
            with self.assertRaisesRegex(RuntimeError, "진행 중"):
                self.manager.action("restart")
            with self.assertRaisesRegex(RuntimeError, "진행 중"):
                self.manager.watchdog()
        self.assertFalse(self.runner.actions())

    def test_command_errors_and_state_do_not_disclose_output(self):
        self.runner.command_error = True
        with self.assertRaises(RuntimeError) as caught:
            self.manager.action("restart")
        self.assertNotIn("private", str(caught.exception))
        self.assertEqual(self.state()["events"][-1]["reason"], "command_failed")
        self.assertNotIn("private", self.manager.state_path.read_text())

    def test_invalid_or_symlink_state_prevents_restart(self):
        self.process(101)
        self.settings.ensure_dirs()
        external = self.root / "state"
        external.write_text("not JSON")
        self.manager.state_path.symlink_to(external)
        self.assertEqual(self.manager.watchdog()["state"], "unknown")
        self.assertEqual(external.read_text(), "not JSON")
        self.assertFalse(self.runner.actions())

    def test_missing_service_age_cannot_trigger_restart(self):
        self.process(101)
        self.runner.started = 0
        for _ in range(3):
            self.assertEqual(self.manager.watchdog()["watchdog"]["action"], "unknown")
        self.assertFalse(self.runner.actions())

    def test_only_fixed_unit_and_actions_are_accepted(self):
        with self.assertRaises(ValueError):
            self.manager.action("restart; anything")
        self.settings.unit = "unrelated.service"
        with self.assertRaises(ValueError):
            Manager(self.settings)

    def test_actions_require_configuration_and_a_unit_using_the_managed_cli(self):
        self.process(101)
        self.settings.name = ""
        for operation in ("start", "stop", "restart"):
            with self.assertRaisesRegex(RuntimeError, "먼저"):
                self.manager.action(operation)
        self.settings.name = "local-tunnel"
        self.runner.executable = "/home/someone/.local/bin/code"
        for operation in ("start", "stop", "restart"):
            with self.assertRaisesRegex(RuntimeError, "확인할 수 없어"):
                self.manager.action(operation)
        for _ in range(3):
            self.assertEqual(self.manager.watchdog()["state"], "unknown")
        self.assertFalse(self.runner.actions())
        self.runner.executable = str(self.settings.cli)
        self.settings.cli.unlink()
        with self.assertRaisesRegex(RuntimeError, "먼저"):
            self.manager.action("stop")

    def test_snapshot_includes_selected_provider(self):
        self.settings.provider = "microsoft"
        self.assertEqual(self.manager.status()["provider"], "microsoft")


class BoundedRunnerTests(unittest.TestCase):
    def test_real_process_output_is_bounded_and_timeout_hides_partial_text(self):
        code, output = bounded_run([sys.executable, "-c", "print('x' * 100000)"], timeout=5)
        self.assertEqual(code, 0)
        self.assertEqual(len(output), 65536)
        code, output = bounded_run([sys.executable, "-u", "-c", "import time; print('private'); time.sleep(5)"], timeout=0.1)
        self.assertEqual((code, output), (-1, ""))

    def test_cli_parser_requires_recognized_structured_status(self):
        self.assertIsNone(parse_status("Connected with private content"))
        self.assertEqual(parse_status('notice\n{"service_installed":true,"tunnel":null}'), {})
        self.assertIsNone(parse_status('{"service_installed":true,"tunnel":"Connected"}'))


if __name__ == "__main__":
    unittest.main()
