#!/usr/bin/env bash
# Install once, then register using the official CLI's device-code login.
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
register_arguments=()
install_arguments=()
have_name=0
have_provider=0
have_terms=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --name)
      [[ $# -ge 2 && $2 =~ ^[a-z0-9]([a-z0-9-]{0,18}[a-z0-9])?$ ]] || { echo "올바른 터널 이름이 필요합니다." >&2; exit 1; }
      register_arguments+=("$1" "$2"); have_name=1; shift 2 ;;
    --provider)
      [[ $# -ge 2 && ( $2 == github || $2 == microsoft ) ]] || { echo "--provider github 또는 microsoft를 지정하세요." >&2; exit 1; }
      register_arguments+=("$1" "$2"); have_provider=1; shift 2 ;;
    --accept-server-license-terms)
      register_arguments+=("$1"); have_terms=1; shift ;;
    --reauth)
      register_arguments+=("$1"); shift ;;
    --port)
      [[ $# -ge 2 && $2 =~ ^[0-9]+$ ]] || { echo "Web UI 포트를 지정하세요." >&2; exit 1; }
      install_arguments+=("$1" "$2"); shift 2 ;;
    *) echo "알 수 없는 옵션: $1" >&2; exit 1 ;;
  esac
done
if (( !have_name || !have_provider || !have_terms )); then
  echo "사용법: bash scripts/setup-ubuntu.sh --name my-tunnel --provider github --accept-server-license-terms [--port 8765] [--reauth]" >&2
  echo "서버 약관: https://aka.ms/vscode-server-license" >&2
  exit 1
fi
bash "$script_dir/install-ubuntu.sh" "${install_arguments[@]}"
exec bash "$script_dir/register-tunnel.sh" "${register_arguments[@]}"
