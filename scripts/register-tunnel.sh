#!/usr/bin/env bash
# Device-code authentication stays in this terminal.
set -euo pipefail
if [[ $EUID -eq 0 ]]; then
  echo "터널을 사용할 일반 사용자로 실행하세요." >&2
  exit 1
fi
command_path="$HOME/.local/bin/vscode-tunnel-master"
if [[ ! -x $command_path ]]; then
  echo "먼저 scripts/install-ubuntu.sh를 실행하세요." >&2
  exit 1
fi
registration_uid="$(id -u)"
registration_runtime="/run/user/$registration_uid"
if [[ ! -d $registration_runtime || -L $registration_runtime || $(stat -c %u "$registration_runtime") != "$registration_uid" ]]; then
  echo "사용자 실행 디렉터리를 확인할 수 없습니다. 설치를 완료한 뒤 해당 사용자로 다시 로그인하세요." >&2
  exit 1
fi
export XDG_RUNTIME_DIR="$registration_runtime"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$registration_runtime/bus"
exec "$command_path" register "$@"
