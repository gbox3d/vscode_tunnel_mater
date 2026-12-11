"""User-owned paths and a shared operation lock; no account or OAuth management."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile

NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,18}[a-z0-9])?\Z")


def private_write(path, text):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".vtm-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@dataclass
class Settings:
    home: Path
    name: str = ""
    provider: str = "github"
    web_port: int = 8765
    unit: str = "code-tunnel.service"

    def __post_init__(self):
        self.home = Path(self.home)

    @property
    def config_dir(self):
        return self.home / ".config/vscode-tunnel-master"

    @property
    def state_dir(self):
        return self.home / ".local/state/vscode-tunnel-master"

    @property
    def install_dir(self):
        return self.home / ".local/share/vscode-tunnel-master"

    @property
    def cli(self):
        return self.install_dir / "bin/code"

    @property
    def data_dir(self):
        return self.home / ".vscode/cli"

    @property
    def runtime_dir(self):
        return Path("/run/user") / str(os.getuid()) / "vtm"

    @classmethod
    def load(cls, home=None):
        settings = cls(Path.home() if home is None else Path(home))
        try:
            value = json.loads((settings.config_dir / "config.json").read_text())
        except FileNotFoundError:
            return settings
        if not isinstance(value, dict):
            raise ValueError("설정 파일 형식이 올바르지 않습니다.")
        settings.name = value.get("name", "")
        settings.provider = value.get("provider", "github")
        settings.web_port = value.get("web_port", 8765)
        settings.validate()
        return settings

    def validate(self):
        if not isinstance(self.name, str) or (self.name and not NAME.fullmatch(self.name)):
            raise ValueError("터널 이름은 영문 소문자·숫자·하이픈으로 1~20자여야 합니다.")
        if self.provider not in ("github", "microsoft"):
            raise ValueError("인증 제공자는 github 또는 microsoft여야 합니다.")
        if type(self.web_port) is not int or not 1024 <= self.web_port <= 65535:
            raise ValueError("Web UI 포트는 1024~65535 범위여야 합니다.")

    def ensure_dirs(self):
        for directory in (self.config_dir, self.state_dir, self.install_dir):
            directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            if directory.is_symlink() or directory.stat().st_uid != os.getuid():
                raise RuntimeError("설치 디렉터리의 소유권을 확인하세요.")
            directory.chmod(0o700)

    def save(self):
        self.validate()
        self.ensure_dirs()
        private_write(self.config_dir / "config.json", json.dumps({
            "name": self.name, "provider": self.provider, "web_port": self.web_port,
        }, indent=2) + "\n")

    @contextmanager
    def operation_lock(self):
        self.ensure_dirs()
        fd = os.open(self.state_dir / "operation.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                raise RuntimeError("작업 잠금 파일의 소유권을 확인하세요.")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("등록 또는 다른 작업이 진행 중입니다. 완료 후 다시 시도하세요.") from None
            yield
        finally:
            os.close(fd)

    def web_token(self):
        self.ensure_dirs()
        path = self.config_dir / "web-token"
        # O_EXCL keeps simultaneous first starts from rotating each other's token.
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w") as stream:
                stream.write(secrets.token_urlsafe(32) + "\n")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise RuntimeError("Web UI 키 파일은 본인 소유의 0600 파일이어야 합니다.")
            token = stream.read(256).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise RuntimeError("Web UI 키 파일 형식이 올바르지 않습니다.")
        return token
