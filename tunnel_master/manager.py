"""Observe and recover one user's VS Code tunnel without reading its credentials."""
from __future__ import annotations

import ipaddress
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import stat
import subprocess
import time

from .settings import private_write


UNIT = "code-tunnel.service"
STARTUP_GRACE = 120
RESTART_COOLDOWN = 900
HEALTH_STRIKES = 2
RELAY = ("global.rel.tunnels.api.visualstudio.com", 443)
READ_LIMIT = 65536
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
CODE_BINARY = re.compile(r"code(?:-[a-zA-Z0-9._-]+)?\Z")
LABELS = {
    "not_configured": "설치·등록 필요", "stopped": "중지됨", "starting": "연결 시작 중",
    "healthy": "로컬 연결 정상", "degraded": "연결 확인 필요", "needs_login": "다시 로그인 필요",
    "missing": "터널 등록 확인 필요", "unknown": "상태 확인 불가",
}
DETAILS = {
    "not_configured": "CLI와 터널 이름을 등록한 뒤 서비스를 설치하세요.",
    "stopped": "터널 서비스가 중지되어 있습니다. 시작을 누르면 연결합니다.",
    "starting": "터널이 시작 중입니다. 연결이 안정될 때까지 기다립니다.",
    "healthy": "CLI 연결 상태와 이 서비스 프로세스의 TCP 연결을 확인했습니다. 원격 등록과 브라우저 계정 권한은 별도입니다.",
    "degraded": "서비스의 CLI 상태와 TCP 연결이 일치하지 않습니다.",
    "needs_login": "저장된 로그인이 거부되었거나 사용자 인증이 필요합니다. 등록 화면에서 다시 로그인하세요.",
    "missing": "CLI가 터널 등록을 찾지 못했습니다. 등록 상태를 확인하세요.",
    "unknown": "상태 확인에 필요한 정보를 읽지 못했습니다. 자동 재시작을 보류합니다.",
}
EVENTS = {
    "manual_start", "manual_stop", "manual_restart", "automatic_restart", "command_failed",
    "healthy", "starting", "stopped", "not_configured", "needs_login", "missing", "unknown",
    "first_failure", "cooldown", "network_unavailable", "deliberately_stopped",
}


def bounded_run(args, *, timeout=10, env=None):
    """No shell; kill the entire child group on timeout, keeping bounded output."""
    process = None
    output = bytearray()
    selector = selectors.DefaultSelector()
    completed = False
    try:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, env=env, start_new_session=True)
        selector.register(process.stdout, selectors.EVENT_READ)
        deadline = time.monotonic() + timeout
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return -1, ""
            for key, _ in selector.select(min(remaining, 0.25)):
                chunk = os.read(key.fileobj.fileno(), 4096)
                if not chunk:
                    selector.unregister(key.fileobj)
                elif len(output) < READ_LIMIT:
                    output.extend(chunk[:READ_LIMIT - len(output)])
        code = process.wait(timeout=max(0.01, deadline - time.monotonic()))
        completed = True
        return code, output.decode("utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    finally:
        selector.close()
        if process is not None:
            if not completed:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            process.stdout.close()


def relay_reachable():
    try:
        with socket.create_connection(RELAY, timeout=5):
            return True
    except OSError:
        return False


def parse_status(output):
    for line in output.splitlines():
        try:
            value = json.loads(ANSI.sub("", line))
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("service_installed"), bool):
            tunnel = value.get("tunnel")
            if tunnel is None or isinstance(tunnel, dict):
                return tunnel or {}
    return None


def _marker(line):
    text = line.lower()
    if any(word in text for word in ("bad credentials", "authorization_pending", "expired_token",
                                     "login/device", "devicelogin")):
        return "needs_login"
    if "failed to lookup tunnel" in text and ("404" in text or "not found" in text):
        return "missing"
    if "disconnected primary session" in text:
        return "degraded"
    if (any(word in text for word in ("established host relay primary session", "liveness pong")) or
            ("open" in text and "https://vscode.dev/tunnel/" in text)):
        return "connected"
    return None


def _log_time(line):
    match = re.match(r"\[?(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?)", line)
    if match:
        try:
            return datetime.fromisoformat(match[1].replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return None


def _finite(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def _read(path, limit=READ_LIMIT):
    with open(path, "rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise OSError("bounded input exceeded")
    return data


def _external(address, ipv6):
    raw = bytes.fromhex(address.split(":", 1)[0])
    raw = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4)) if ipv6 else raw[::-1]
    parsed = ipaddress.ip_address(raw)
    return not (parsed.is_loopback or parsed.is_unspecified or
                (getattr(parsed, "ipv4_mapped", None) and parsed.ipv4_mapped.is_loopback))


class Manager:
    def __init__(self, settings, runner=None, *, proc_root=Path("/proc"), clock=time.time,
                 monotonic=time.monotonic, reachable=None):
        if settings.unit != UNIT:
            raise ValueError("관리할 서비스는 code-tunnel.service로 고정되어 있습니다.")
        self.settings = settings
        self.runner = runner or bounded_run
        self.proc_root = Path(proc_root)
        self.clock, self.monotonic = clock, monotonic
        self.reachable = reachable or relay_reachable
        self.state_path = Path(settings.state_dir) / "manager-state.json"

    def _run(self, args, timeout=10, *, cli=False):
        env = dict(os.environ)
        if cli:
            env.update(HOME=str(self.settings.home), VSCODE_CLI_DATA_DIR=str(self.settings.data_dir),
                       TMPDIR=str(self.settings.runtime_dir))
        try:
            result = self.runner(args, timeout=timeout, env=env)
            code, output = result if isinstance(result, tuple) else (result.returncode, result.stdout)
            if isinstance(output, bytes):
                output = output.decode("utf-8", errors="replace")
            return code, (output or "")[:READ_LIMIT]
        except (OSError, subprocess.SubprocessError):
            return -1, ""

    def _state(self):
        empty = {"strikes": 0, "last_restart": None, "last_start": None,
                 "manual_stop": False, "events": []}
        try:
            fd = os.open(self.state_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return empty, True
        except OSError:
            return empty, False
        try:
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    return empty, False
                value = json.loads(stream.read(READ_LIMIT))
            if (not isinstance(value, dict) or type(value.get("strikes")) is not int or
                    not 0 <= value["strikes"] <= HEALTH_STRIKES or
                    type(value.get("manual_stop")) is not bool or
                    any(value.get(key) is not None and not _finite(value[key]) for key in ("last_restart", "last_start"))):
                return empty, False
            events = value.get("events", [])
            if not isinstance(events, list):
                return empty, False
            value["events"] = [{"at": item["at"], "reason": item["reason"]} for item in events[-30:]
                               if isinstance(item, dict) and _finite(item.get("at")) and item.get("reason") in EVENTS]
            return {key: value.get(key, default) for key, default in empty.items()}, True
        except (OSError, ValueError, TypeError):
            return empty, False

    def _save(self, value, reason):
        assert reason in EVENTS
        if not value["events"] or value["events"][-1]["reason"] != reason:
            value["events"] = (value["events"] + [{"at": self.clock(), "reason": reason}])[-30:]
        private_write(self.state_path, json.dumps(value, separators=(",", ":")) + "\n")

    def _service(self):
        properties = "LoadState,ActiveState,SubState,ControlGroup,MainPID,ExecStart,ExecMainStartTimestampMonotonic,ActiveEnterTimestampMonotonic"
        code, output = self._run(["systemctl", "--user", "show", UNIT, "--property=" + properties], timeout=5)
        if code:
            return None
        result = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        if not all(key in result for key in ("LoadState", "ActiveState", "ControlGroup")):
            return None
        return result

    def _owned_service(self, service):
        if service is None or service.get("LoadState") != "loaded":
            return False
        paths = re.findall(r"(?:^|[ {])path=([^;]+?)\s*;", service.get("ExecStart", ""))
        if len(paths) != 1:
            return False
        path = re.sub(r"\\x([a-fA-F0-9]{2})", lambda match: chr(int(match[1], 16)), paths[0].strip())
        return path == str(self.settings.cli)

    def _processes(self, group):
        """Only code tunnel hosts within the unit's exact cgroup or descendants."""
        if not group.startswith("/") or group == "/" or ".." in group.split("/"):
            return [], False
        found, known = [], True
        try:
            entries = list(self.proc_root.iterdir())
        except OSError:
            return [], False
        for base in entries:
            if not base.name.isdigit():
                continue
            try:
                paths = [line.split(":", 2)[2] for line in _read(base / "cgroup").decode().splitlines()
                         if line.count(":") >= 2]
                if not any(path == group or path.startswith(group + "/") for path in paths):
                    continue
                status = _read(base / "status").decode()
                uid = next(int(line.split()[1]) for line in status.splitlines() if line.startswith("Uid:"))
                if uid != os.getuid():
                    continue
                argv = _read(base / "cmdline").split(b"\0")
                executable = os.readlink(base / "exe").removesuffix(" (deleted)")
                if CODE_BINARY.fullmatch(Path(executable).name) and b"tunnel" in argv[1:]:
                    found.append(base)
            except FileNotFoundError:
                continue  # A process may exit while /proc is being traversed.
            except (OSError, ValueError, StopIteration, UnicodeError):
                try:
                    if base.stat().st_uid == os.getuid():
                        known = False
                except OSError:
                    pass
        return found, known

    def _sockets(self, processes):
        sockets, known = set(), True
        for base in processes:
            try:
                inodes = set()
                for entry in (base / "fd").iterdir():
                    try:
                        target = os.readlink(entry)
                    except FileNotFoundError:
                        continue
                    if target.startswith("socket:[") and target.endswith("]"):
                        inodes.add(target[8:-1])
                for table in ("tcp", "tcp6"):
                    try:
                        with open(base / "net" / table) as stream:
                            next(stream, None)
                            for index, line in enumerate(stream):
                                if index >= 65536:
                                    known = False
                                    break
                                fields = line.split()
                                if (len(fields) > 9 and fields[9] in inodes and fields[3] == "01" and
                                        _external(fields[2], table == "tcp6")):
                                    sockets.add(fields[9])
                    except FileNotFoundError:
                        if table == "tcp":
                            known = False
            except (OSError, ValueError):
                known = False
        return len(sockets), known

    def _journal_marker(self, started=None):
        since = max(self.clock() - 300, started or 0)
        code, output = self._run(["journalctl", "--user", "--unit=" + UNIT, "--since=@" + str(int(since)), "--lines=120",
                                  "--reverse", "--output=cat", "--no-pager"], timeout=5)
        if code == 0:
            for line in output.splitlines():
                category = _marker(line)
                if category:
                    return category, True
        # Official service installs may direct their host output into this file.
        path = Path(self.settings.data_dir) / "tunnel-service.log"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                    return None, False
                if since <= info.st_mtime <= self.clock() + 5:
                    start = max(0, info.st_size - READ_LIMIT)
                    stream.seek(start)
                    data = stream.read(READ_LIMIT)
                    if start:
                        data = data.partition(b"\n")[2]
                    latest, timestamp, untrusted = None, None, False
                    for line in data.decode("utf-8", errors="replace").splitlines():
                        timestamp = _log_time(line) or timestamp
                        category = _marker(line)
                        if category:
                            if timestamp is None:
                                untrusted = True
                            elif since <= timestamp <= self.clock() + 5:
                                latest, untrusted = category, False
                    if latest:
                        return latest, True
                    if untrusted:
                        return None, False
        except FileNotFoundError:
            pass
        except OSError:
            return None, False
        return None, code == 0

    def _snapshot(self, state=None, valid=None):
        if state is None:
            state, valid = self._state()
        result = {"state": "unknown", "name": self.settings.name, "provider": self.settings.provider,
                  "url": "", "service_active": None,
                  "process_count": None, "socket_count": None, "cli_state": "unknown",
                  "watchdog": {"strikes": state["strikes"], "last_restart": state["last_restart"]},
                  "updated_at": self.clock()}
        evidence = {"age": None}

        def finish(reason):
            result.update(state=reason, label=LABELS[reason], detail=DETAILS[reason])
            if reason == "healthy":
                result["url"] = "https://vscode.dev/tunnel/" + self.settings.name
            return result, evidence

        if not valid:
            return finish("unknown")
        if not self.settings.name or not Path(self.settings.cli).is_file():
            return finish("not_configured")
        service = self._service()
        if service is None:
            return finish("unknown")
        if service["LoadState"] == "not-found":
            result["service_active"] = False
            return finish("not_configured")
        if service["LoadState"] != "loaded":
            return finish("unknown")
        if not self._owned_service(service):
            result, evidence = finish("unknown")
            result["detail"] = "선택된 터널 서비스가 이 도구의 CLI를 사용하지 않습니다. 기존 서비스 연결을 먼저 확인하세요."
            return result, evidence
        active = service["ActiveState"]
        if active in ("inactive", "failed", "deactivating"):
            result["service_active"] = False
            return finish("stopped")
        if active not in ("active", "activating", "reloading"):
            return finish("unknown")
        result["service_active"] = True
        stamp = service.get("ExecMainStartTimestampMonotonic") or service.get("ActiveEnterTimestampMonotonic")
        try:
            age = self.monotonic() - int(stamp) / 1_000_000
            if int(stamp) > 0 and age >= 0:
                evidence["age"] = age
        except (ValueError, TypeError):
            pass
        if state["last_start"] is not None and 0 <= self.clock() - state["last_start"] < STARTUP_GRACE:
            evidence["age"] = min(evidence["age"] or STARTUP_GRACE, self.clock() - state["last_start"])
        processes, process_known = self._processes(service["ControlGroup"])
        result["process_count"] = len(processes) if process_known else None
        socket_count, socket_known = self._sockets(processes) if process_known else (None, False)
        result["socket_count"] = socket_count if socket_known else None
        code, output = self._run([str(self.settings.cli), "tunnel", "status"], timeout=10, cli=True)
        status = parse_status(output) if code == 0 else None
        marker, journal_known = self._journal_marker(
            self.clock() - evidence["age"] if evidence["age"] is not None else None)
        if marker in ("needs_login", "missing"):
            return finish(marker)
        if status is not None:
            raw = status.get("tunnel")
            result["cli_state"] = raw if raw in ("Connected", "Disconnected", "Connecting") else "unknown"
            failure = status.get("last_fail_reason")
            if isinstance(failure, str) and status.get("tunnel") != "Connected":
                lower = failure.lower()
                if any(word in lower for word in ("401", "unauthorized", "bad credentials")):
                    return finish("needs_login")
                if "404" in lower or "not found" in lower:
                    return finish("missing")
        known = status is not None and process_known and socket_known and journal_known
        if (known and marker != "degraded" and status.get("tunnel") == "Connected" and status.get("name") == self.settings.name and
                status.get("has_editor_link") is not False and processes and result["socket_count"] > 0):
            return finish("healthy")
        if active == "activating" or (evidence["age"] is not None and evidence["age"] < STARTUP_GRACE):
            return finish("starting")
        if not known:
            return finish("unknown")
        return finish("degraded")

    def status(self):
        return self._snapshot()[0]

    def _command(self, operation):
        if not self.settings.name or not Path(self.settings.cli).is_file():
            raise RuntimeError("먼저 이 도구의 CLI와 터널 이름을 등록하세요.")
        if not self._owned_service(self._service()):
            raise RuntimeError("이 도구가 설치한 터널 서비스인지 확인할 수 없어 작업을 중단했습니다.")
        code, _ = self._run(["systemctl", "--user", operation, UNIT], timeout=20)
        if code:
            raise RuntimeError("터널 서비스 작업을 완료하지 못했습니다. 사용자 systemd 상태를 확인하세요.")

    def action(self, operation):
        if operation not in ("start", "stop", "restart"):
            raise ValueError("지원하지 않는 터널 작업입니다.")
        with self.settings.operation_lock():
            state, valid = self._state()
            if not valid:
                raise RuntimeError("관리 상태 파일을 읽지 못했습니다. 소유권과 형식을 확인하세요.")
            try:
                self._command(operation)
            except RuntimeError:
                self._save(state, "command_failed")
                raise
            state["strikes"] = 0
            state["manual_stop"] = operation == "stop"
            if operation != "stop":
                state["last_start"] = self.clock()
            if operation == "restart":
                state["last_restart"] = self.clock()
            self._save(state, "manual_" + operation)
            return self._snapshot(state, True)[0]

    def watchdog(self):
        with self.settings.operation_lock():
            state, valid = self._state()
            result, evidence = self._snapshot(state, valid)
            if not valid:
                result["watchdog"]["action"] = "unknown"
                return result
            reason = result["state"]
            if state["manual_stop"]:
                reason = "deliberately_stopped"
                state["strikes"] = 0
            elif reason != "degraded":
                state["strikes"] = 0
            elif evidence["age"] is None:
                reason = "unknown"
                state["strikes"] = 0
            elif not self.reachable():
                reason = "network_unavailable"
                state["strikes"] = 0
            elif state["last_restart"] is not None and self.clock() - state["last_restart"] < RESTART_COOLDOWN:
                reason = "cooldown"
                state["strikes"] = 0
            else:
                state["strikes"] = min(HEALTH_STRIKES, state["strikes"] + 1)
                reason = "first_failure"
                if state["strikes"] >= HEALTH_STRIKES:
                    try:
                        self._command("restart")
                        state.update(strikes=0, last_restart=self.clock(), last_start=self.clock())
                        reason = "automatic_restart"
                    except RuntimeError:
                        reason = "command_failed"
            self._save(state, reason)
            if reason == "automatic_restart":
                result = self._snapshot(state, True)[0]
            result["watchdog"].update(strikes=state["strikes"], last_restart=state["last_restart"], action=reason)
            return result
