import argparse
import json
import os
from pathlib import Path
import sys

from . import __version__
from .settings import Settings


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ubuntu 사용자용 VS Code 터널 설치·등록·관리")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="인증정보 없이 로컬 터널 상태 출력")
    commands.add_parser("web", help="127.0.0.1에서 관리 화면 실행")
    commands.add_parser("token", help="현재 계정의 Web UI 관리 키 표시")
    commands.add_parser("watchdog", help="자동 복구 점검 1회 실행")
    for name in ("start", "stop", "restart"):
        commands.add_parser(name, help="사용자 터널 " + name)
    install = commands.add_parser("install", help="Ubuntu 준비 후 사용자 앱·CLI·관리 서비스 설치")
    install.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    install.add_argument("--port", type=int, default=8765)
    registration = commands.add_parser("register", help="터미널에서 본인 인증 후 공식 서비스 등록")
    registration.add_argument("--name", required=True)
    registration.add_argument("--provider", choices=("github", "microsoft"), default="github")
    registration.add_argument("--accept-server-license-terms", action="store_true")
    registration.add_argument("--reauth", action="store_true", help="인증 거부 시 명시적으로 다시 로그인")
    args = parser.parse_args(argv)
    try:
        settings = Settings.load()
        if args.command not in ("status",) and os.getuid() == 0:
            raise RuntimeError("root 대신 터널을 사용할 일반 Ubuntu 계정으로 실행하세요.")
        if args.command == "install":
            from .setup import install_application, install_cli, install_services
            settings.web_port = args.port
            settings.validate()
            with settings.operation_lock():
                print("설치된 공식 VS Code CLI를 확인하고 재사용합니다." if settings.cli.exists()
                      else "공식 VS Code CLI를 다운로드합니다. 네트워크 상태에 따라 잠시 걸릴 수 있습니다.", flush=True)
                cli = install_cli(settings)
                version = f" (버전 {cli['version']})" if cli.get("version") else ""
                print(("공식 VS Code CLI 다운로드·검증 완료" if cli["installed"] else "공식 VS Code CLI 재사용 준비 완료")
                      + version + ".", flush=True)
                install_application(settings, args.source)
                settings.save()
                settings.web_token()
                print("사용자 관리 서비스(Web UI·자동 점검)를 설치합니다.", flush=True)
                install_services(settings)
            print(f"앱 설치 완료. 관리 화면: http://127.0.0.1:{settings.web_port}", flush=True)
            print("다음 단계: ~/.local/bin/vscode-tunnel-master register --name my-ubuntu --provider github --accept-server-license-terms", flush=True)
            return 0
        if args.command == "register":
            from .setup import register
            register(settings, args.name, args.provider, args.accept_server_license_terms, reauth=args.reauth)
            from .manager import Manager
            result = Manager(settings).action("start")
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if result["state"] != "healthy":
                print("등록 후 연결은 아직 확인되지 않았습니다. status에서 상태를 확인하세요.", file=sys.stderr)
            return 0 if result["state"] in ("healthy", "starting") else 1
        if args.command == "web":
            from .web import serve
            serve(settings)
            return 0
        if args.command == "token":
            print(settings.web_token())
            return 0
        from .manager import Manager
        manager = Manager(settings)
        result = (manager.status() if args.command == "status" else manager.watchdog()
                  if args.command == "watchdog" else manager.action(args.command))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("작업을 취소했습니다.", file=sys.stderr)
        return 130
    except OSError:
        print("파일 또는 명령을 실행하지 못했습니다. 설치 경로와 사용자 systemd 세션을 확인하세요.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
