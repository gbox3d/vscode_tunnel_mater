"""Install this user application and register through the official VS Code CLI."""
from __future__ import annotations

import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import urlopen

from .settings import NAME

MARKER = "# Managed by vscode-tunnel-master"
WEB_UNIT = "vscode-tunnel-master-web.service"
WATCHDOG_UNIT = "vscode-tunnel-master-watchdog.service"
WATCHDOG_TIMER = "vscode-tunnel-master-watchdog.timer"
DOWNLOAD_ERROR = "공식 VS Code CLI 다운로드에 실패했습니다. 네트워크 연결을 확인하고 잠시 후 설치 명령을 다시 실행하세요."


def _run(arguments, *, env=None, timeout=30, interactive=False, check=True, label="명령"):
    try:
        result = subprocess.run(arguments, env=env, text=True, capture_output=not interactive,
                                timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError(label + " 시간이 초과되었습니다. 상태를 확인한 뒤 다시 시도하세요.") from None
    except OSError:
        raise RuntimeError(label + "을 실행할 수 없습니다. 설치와 사용자 systemd 세션을 확인하세요.") from None
    if check and result.returncode:
        raise RuntimeError(label + "에 실패했습니다. 터미널 안내와 사용자 서비스 상태를 확인하세요.")
    return result


def _systemctl(*arguments, check=True):
    return _run(["systemctl", "--user", *arguments], check=check, label="사용자 systemd 작업")


def _unit_quote(value, *, command=False):
    value = str(value)
    if any(character in value for character in "\r\n\x00"):
        raise ValueError("설치 경로에 제어 문자를 사용할 수 없습니다.")
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if command:
        value = value.replace("$", "$$")
    return '"' + value + '"'


def _check_managed(path):
    if path.is_symlink():
        raise RuntimeError("기존 파일이 심볼릭 링크입니다. 설치 경로를 확인하세요.")
    if path.exists() and MARKER not in path.read_text(encoding="utf-8"):
        raise RuntimeError("다른 도구가 만든 파일이 이미 있습니다. 기존 설치를 먼저 확인하세요.")


def _write_managed(path, content, mode=0o600):
    _check_managed(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".vtm-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(content)
            os.fchmod(stream.fileno(), mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def install_application(settings, source_root):
    """Copy executable source assets, never source configuration, state or caches."""
    settings.ensure_dirs()
    source = Path(source_root).resolve() / "tunnel_master"
    if not (source / "__init__.py").is_file() or not (source / "__main__.py").is_file():
        raise RuntimeError("tunnel_master 패키지가 있는 소스 폴더에서 설치하세요.")
    wrapper = settings.home / ".local/bin/vscode-tunnel-master"
    _check_managed(wrapper)
    destination = settings.install_dir / "app"
    if destination.is_symlink():
        raise RuntimeError("설치 앱 경로가 심볼릭 링크입니다.")
    staging = Path(tempfile.mkdtemp(prefix=".app-", dir=settings.install_dir))
    previous = settings.install_dir / ".app-before-install"
    try:
        package = staging / "tunnel_master"
        package.mkdir()
        for path in source.rglob("*"):
            relative = path.relative_to(source)
            if "__pycache__" in relative.parts or path.suffix in (".pyc", ".pyo"):
                continue
            if path.is_symlink():
                raise RuntimeError("설치 소스 패키지에는 심볼릭 링크를 사용할 수 없습니다.")
            target = package / relative
            if path.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif path.is_file() and (path.suffix == ".py" or relative.parts[0] == "static"):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
                target.chmod(0o600)
        if previous.exists():
            raise RuntimeError("이전 설치 백업이 남아 있습니다. 설치 폴더를 확인하세요.")
        if destination.exists():
            destination.rename(previous)
        try:
            staging.rename(destination)
        except OSError:
            if previous.exists():
                previous.rename(destination)
            raise
        _write_managed(wrapper, "#!/bin/sh\n" + MARKER + "\ncd " + shlex.quote(str(destination))
                       + " || exit 1\nexec /usr/bin/python3 -m tunnel_master \"$@\"\n", 0o755)
        if previous.exists():
            shutil.rmtree(previous)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    settings.save()
    return {"application": str(destination), "command": str(wrapper)}


def _official_url(value):
    if not isinstance(value, str):
        raise RuntimeError("공식 다운로드 주소를 확인할 수 없습니다.")
    url = urlsplit(value)
    host = url.hostname or ""
    if (url.scheme != "https" or url.username or url.password
            or not any(host == domain or host.endswith("." + domain)
                       for domain in ("visualstudio.com", "microsoft.com", "msecnd.net"))):
        raise RuntimeError("공식 HTTPS 다운로드 주소만 사용할 수 있습니다.")
    return value


def _open_download(address, timeout):
    try:
        return urlopen(address, timeout=timeout)
    except (OSError, HTTPException) as error:
        if isinstance(error, HTTPError):
            error.close()
        raise RuntimeError(DOWNLOAD_ERROR) from None


def _read_download(response, size):
    try:
        return response.read(size)
    except (OSError, HTTPException):
        raise RuntimeError(DOWNLOAD_ERROR) from None


def install_cli(settings):
    """Install an architecture-matched, checksum-verified official CLI once."""
    settings.ensure_dirs()
    if settings.cli.is_symlink():
        raise RuntimeError("CLI 설치 경로가 심볼릭 링크입니다.")
    if settings.cli.exists():
        output = _run([str(settings.cli), "--version"]).stdout
        version = re.search(r"(?:^|\n)(?:code )?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)(?:\s|$)", output)
        return {"installed": False, "path": str(settings.cli), "version": version.group(1) if version else None}
    architecture = {"x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine())
    if platform.system() != "Linux" or not architecture:
        raise RuntimeError("Linux amd64 또는 arm64에서 설치하세요.")
    metadata_url = "https://update.code.visualstudio.com/api/update/cli-linux-" + architecture + "/stable/latest"
    with _open_download(metadata_url, timeout=30) as response:
        _official_url(response.geturl())
        raw = _read_download(response, 65537)
    if len(raw) > 65536:
        raise RuntimeError("공식 다운로드 정보가 너무 큽니다.")
    metadata = json.loads(raw)
    expected = metadata.get("sha256hash", "")
    if not isinstance(expected, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
        raise RuntimeError("공식 CLI의 SHA256을 확인할 수 없어 설치를 중지했습니다.")
    address = _official_url(metadata.get("url"))
    settings.cli.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".cli-", dir=settings.install_dir) as temporary:
        archive = Path(temporary) / "cli.tar.gz"
        digest, total = hashlib.sha256(), 0
        with _open_download(address, timeout=60) as response, archive.open("wb") as stream:
            _official_url(response.geturl())
            while chunk := _read_download(response, 1024 * 1024):
                total += len(chunk)
                if total > 128 * 1024 * 1024:
                    raise RuntimeError("CLI 다운로드 크기가 허용 범위를 넘었습니다.")
                digest.update(chunk)
                stream.write(chunk)
        if digest.hexdigest() != expected.lower():
            raise RuntimeError("CLI SHA256 검증에 실패했습니다. 설치 파일을 적용하지 않았습니다.")
        binary = Path(temporary) / "code"
        with tarfile.open(archive, "r:gz") as bundle:
            candidates = [entry for entry in bundle.getmembers() if entry.name in ("code", "./code")]
            if len(candidates) != 1 or not candidates[0].isreg() or not 0 < candidates[0].size <= 128 * 1024 * 1024:
                raise RuntimeError("CLI 압축 파일에 올바른 code 실행 파일이 없습니다.")
            with bundle.extractfile(candidates[0]) as source, binary.open("wb") as target:
                shutil.copyfileobj(source, target)
        binary.chmod(0o755)
        _run([str(binary), "--version"])
        os.replace(binary, settings.cli)
    return {"installed": True, "path": str(settings.cli), "version": metadata.get("productVersion")}


def install_services(settings):
    """Install only this application's web UI and watchdog user units."""
    wrapper = settings.home / ".local/bin/vscode-tunnel-master"
    if not wrapper.is_file() or MARKER not in wrapper.read_text():
        raise RuntimeError("앱 설치를 먼저 완료하세요.")
    directory = settings.home / ".config/systemd/user"
    command = _unit_quote(wrapper, command=True)
    units = {
        WEB_UNIT: f"""{MARKER}
[Unit]
Description=VS Code Tunnel Master local web UI
After=network.target

[Service]
Type=simple
ExecStart={command} web
Restart=on-failure
RestartSec=5
UMask=0077

[Install]
WantedBy=default.target
""",
        WATCHDOG_UNIT: f"""{MARKER}
[Unit]
Description=VS Code Tunnel Master connection watchdog

[Service]
Type=oneshot
ExecStart={command} watchdog
TimeoutStartSec=120
UMask=0077
""",
        WATCHDOG_TIMER: f"""{MARKER}
[Unit]
Description=Check the VS Code tunnel every two minutes

[Timer]
OnBootSec=3min
OnUnitActiveSec=2min
Unit={WATCHDOG_UNIT}

[Install]
WantedBy=timers.target
""",
    }
    for name in units:
        _check_managed(directory / name)
    for name, content in units.items():
        _write_managed(directory / name, content)
    _systemctl("daemon-reload")
    _systemctl("enable", WEB_UNIT, WATCHDOG_TIMER)
    _systemctl("restart", WEB_UNIT)
    _systemctl("start", WATCHDOG_TIMER)
    return {"web_unit": WEB_UNIT, "watchdog_timer": WATCHDOG_TIMER}


def _registered_name(settings):
    path = settings.data_dir / "code_tunnel.json"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return ""
    if not stat.S_ISREG(info.st_mode) or info.st_size > 8192:
        raise RuntimeError("기존 터널 등록 파일을 안전하게 확인할 수 없습니다.")
    try:
        value = json.loads(path.read_text())
    except (ValueError, UnicodeError):
        raise RuntimeError("기존 터널 등록 파일을 확인하세요. 덮어쓰지 않았습니다.") from None
    if value is None:
        return ""
    if not isinstance(value, dict) or not isinstance(value.get("name"), str):
        raise RuntimeError("기존 터널 이름을 확인할 수 없습니다. 덮어쓰지 않았습니다.")
    return value["name"]


def _check_existing_service(settings):
    result = _systemctl("show", settings.unit, "--property=LoadState,ExecStart", check=False)
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if fields.get("LoadState") == "not-found":
        return False
    if result.returncode or fields.get("LoadState") != "loaded":
        raise RuntimeError("사용자 systemd에 연결할 수 없습니다. 로그인 세션을 확인하세요.")
    executable = re.search(r"(?:^|[ {])path=(.*?)\s*;", fields.get("ExecStart", ""))
    if not executable or executable.group(1) != str(settings.cli):
        raise RuntimeError("다른 VS Code 터널 서비스가 이미 있습니다. 기존 서비스를 덮어쓰지 않습니다.")
    return True


def _provider(output):
    output = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    labels = {"logged in with provider GitHub Account": "github",
              "logged in with provider Microsoft Account": "microsoft"}
    return next((labels[line.strip()] for line in output.splitlines() if line.strip() in labels), None)


def register(settings, name, provider, accept_terms, reauth=False):
    """Interactive owner login followed by the CLI's official service installation."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("터널 이름은 영문 소문자·숫자·하이픈으로 1~20자여야 합니다.")
    if provider not in ("github", "microsoft"):
        raise ValueError("인증 제공자는 github 또는 microsoft여야 합니다.")
    if not accept_terms:
        raise ValueError("서버 약관을 확인하고 --accept-server-license-terms를 지정하세요.")
    if not settings.cli.is_file():
        raise RuntimeError("CLI 설치를 먼저 완료하세요.")
    with settings.operation_lock():
        registered = _registered_name(settings)
        if (registered and registered != name) or (settings.name and settings.name != name):
            raise RuntimeError("다른 이름의 터널이 이미 등록되어 있습니다. 기존 등록을 덮어쓰지 않습니다.")
        service_exists = _check_existing_service(settings)
        if service_exists and not (registered or settings.name):
            raise RuntimeError("기존 서비스의 등록 이름을 확인할 수 없습니다.")
        runtime = settings.runtime_dir
        runtime.mkdir(mode=0o700, exist_ok=True)
        info = runtime.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise RuntimeError("사용자 터널 실행 디렉터리의 소유권과 권한을 확인하세요.")
        settings.data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        environment = {key: value for key, value in os.environ.items()
                       if key not in ("VSCODE_CLI_ACCESS_TOKEN", "VSCODE_CLI_REFRESH_TOKEN")}
        environment.update(HOME=str(settings.home), TMPDIR=str(runtime), VSCODE_CLI_DATA_DIR=str(settings.data_dir),
                           XDG_CONFIG_HOME=str(settings.home / ".config"))
        command = [str(settings.cli), "--cli-data-dir", str(settings.data_dir)]
        shown = _run(command + ["tunnel", "user", "show"], env=environment, check=False)
        saved_provider = _provider(shown.stdout) if shown.returncode == 0 else None
        if saved_provider and saved_provider != provider and not reauth:
            raise RuntimeError("다른 인증 제공자로 로그인되어 있습니다. 계정을 바꾸려면 --reauth를 지정하세요.")
        login_performed = reauth or saved_provider != provider
        if login_performed:
            _run(command + ["tunnel", "user", "login", "--provider", provider],
                 env=environment, timeout=660, interactive=True, label="VS Code 계정 인증")
            shown = _run(command + ["tunnel", "user", "show"], env=environment, check=False)
            if shown.returncode or _provider(shown.stdout) != provider:
                raise RuntimeError("VS Code 계정 인증을 확인하지 못했습니다. 서비스를 설치하지 않았습니다.")
        dropin = settings.home / ".config/systemd/user" / (settings.unit + ".d") / "50-vscode-tunnel-master.conf"
        _write_managed(dropin, f"""{MARKER}
[Service]
Environment={_unit_quote('TMPDIR=' + str(runtime))} {_unit_quote('VSCODE_CLI_DATA_DIR=' + str(settings.data_dir))}
RuntimeDirectory=vtm
RuntimeDirectoryMode=0700
RuntimeDirectoryPreserve=yes
KillMode=control-group
KillSignal=SIGINT
""")
        _run(command + ["tunnel", "service", "install", "--accept-server-license-terms", "--name", name],
             env=environment, timeout=120, label="VS Code 사용자 서비스 설치")
        settings.name, settings.provider = name, provider
        settings.save()
        _systemctl("daemon-reload")
        _systemctl("enable", "--now", settings.unit)
        # Installation can preserve an already-running process; apply its shared IPC environment.
        if service_exists:
            _systemctl("restart", settings.unit)
        return {"registered": True, "ready": False, "state": "starting", "name": name,
                "provider": provider, "login_performed": login_performed}
