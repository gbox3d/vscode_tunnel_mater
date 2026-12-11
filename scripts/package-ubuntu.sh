#!/usr/bin/env bash
# Build the install-only source bundle without downloads or service changes.
set -euo pipefail
umask 022

source_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$source_root"
version="$(sed -nE 's/^__version__ = "([0-9]+\.[0-9]+\.[0-9]+)"$/\1/p' tunnel_master/__init__.py)"
if [[ ! $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "tunnel_master/__init__.py의 배포 버전을 확인하세요." >&2
  exit 1
fi
bundle_name="vscode-tunnel-master-$version"
bundle_files=(
  INSTALL.md
  tunnel_master/*.py
  tunnel_master/static/index.html
  tunnel_master/static/app.js
  tunnel_master/static/style.css
  scripts/install-ubuntu.sh
  scripts/register-tunnel.sh
  scripts/setup-ubuntu.sh
)
for bundle_file in "${bundle_files[@]}"; do
  if [[ ! -f $bundle_file || -L $bundle_file ]]; then
    echo "배포할 일반 파일이 없습니다: $bundle_file" >&2
    exit 1
  fi
done

mkdir -p dist
build_dir="$(mktemp -d "$source_root/dist/.package.XXXXXX")"
trap 'rm -rf -- "$build_dir"' EXIT
for bundle_file in "${bundle_files[@]}"; do
  file_mode=0644
  [[ $bundle_file == scripts/*.sh ]] && file_mode=0755
  install -D -m "$file_mode" -- "$bundle_file" "$build_dir/$bundle_name/$bundle_file"
done
# Canonical metadata and gzip headers keep unchanged source byte-for-byte identical.
env -u TAR_OPTIONS -u POSIXLY_CORRECT LC_ALL=C tar --sort=name --format=gnu --mtime=@0 --owner=0 --group=0 --numeric-owner \
  --mode='u=rwX,go=rX' -C "$build_dir" -cf - "$bundle_name" \
  | env -u GZIP gzip -n > "$build_dir/$bundle_name.tar.gz"
(
  cd "$build_dir"
  sha256sum "$bundle_name.tar.gz" > "$bundle_name.tar.gz.sha256"
)
mv -- "$build_dir/$bundle_name.tar.gz" "$build_dir/$bundle_name.tar.gz.sha256" dist/
echo "생성: dist/$bundle_name.tar.gz"
echo "검증: (cd dist && sha256sum --check $bundle_name.tar.gz.sha256)"
