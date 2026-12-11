#!/usr/bin/env bash
# Install for the current Linux login; sudo is used only for packages and linger.
set -euo pipefail

if [[ $EUID -eq 0 ]]; then
  echo "일반 사용자로 실행하세요. 필요한 시스템 작업만 sudo로 실행합니다." >&2
  exit 1
fi
if [[ ! -r /etc/os-release ]]; then
  echo "Ubuntu 22.04 이상에서 실행하세요." >&2
  exit 1
fi
. /etc/os-release
if [[ ${ID:-} != ubuntu ]] || ! dpkg --compare-versions "${VERSION_ID:-0}" ge 22.04; then
  echo "Ubuntu 22.04 이상에서 실행하세요." >&2
  exit 1
fi
case "$(uname -m)" in
  x86_64|aarch64|arm64) ;;
  *) echo "amd64 또는 arm64 장비가 필요합니다." >&2; exit 1 ;;
esac

if [[ $# -gt 0 ]]; then
  if [[ $# -ne 2 || $1 != --port || ! $2 =~ ^[0-9]+$ ]] || (( 10#$2 < 1024 || 10#$2 > 65535 )); then
    echo "사용법: bash scripts/install-ubuntu.sh [--port 8765]" >&2
    exit 1
  fi
fi

sudo apt-get update
sudo apt-get install --yes python3 ca-certificates libstdc++6 libgcc-s1 libsecret-1-0 dbus-user-session iproute2 procps
python3 -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10 이상이 필요합니다."'
sudo loginctl enable-linger "$(id -un)"
installer_uid="$(id -u)"
if ! systemctl --user show-environment >/dev/null 2>&1; then
  sudo systemctl start "user@${installer_uid}.service"
fi
installer_runtime="/run/user/$installer_uid"
if [[ ! -d $installer_runtime || -L $installer_runtime || $(stat -c %u "$installer_runtime") != "$installer_uid" ]]; then
  echo "사용자 실행 디렉터리를 확인할 수 없습니다. 설치할 사용자로 다시 로그인하세요." >&2
  exit 1
fi
export XDG_RUNTIME_DIR="$installer_runtime"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$installer_runtime/bus"
systemctl --user show-environment >/dev/null || {
  echo "사용자 systemd 세션을 시작하지 못했습니다. 설치할 사용자로 다시 로그인하세요." >&2
  exit 1
}
source_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$source_root"
python3 -m tunnel_master install "$@"
