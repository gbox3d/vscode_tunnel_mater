# VS Code Tunnel Master

새 Ubuntu 장비에서 VS Code 터널을 설치하고, 본인 계정으로 등록하고, 연결 상태를 확인하는 도구입니다. 터미널 설치 스크립트, 로컬 Web UI, 연결 이상을 확인하는 사용자 systemd 타이머를 제공합니다.

첫 버전은 **Ubuntu 사용자 한 명의 터널 하나**를 관리합니다. Python 표준 라이브러리와 공식 VS Code CLI를 사용하며 pip, Node.js, Docker가 필요하지 않습니다.

## 1. 설치 파일 받기

설치할 Ubuntu에서 다음 명령을 실행하면 0.1.0 압축본과 체크섬을 같은 폴더에 받습니다. amd64와 arm64에서 같은 압축본을 사용합니다.

```bash
mkdir -p ~/Downloads && cd ~/Downloads &&
base='https://raw.githubusercontent.com/gbox3d/vscode_tunnel_mater/main/dist' &&
wget -O vscode-tunnel-master-0.1.0.tar.gz "$base/vscode-tunnel-master-0.1.0.tar.gz" &&
wget -O vscode-tunnel-master-0.1.0.tar.gz.sha256 "$base/vscode-tunnel-master-0.1.0.tar.gz.sha256"
```

`wget`이 없는 Ubuntu에서는 `sudo apt-get update && sudo apt-get install wget ca-certificates`로 준비하세요. 브라우저에서도 [설치 압축본](https://raw.githubusercontent.com/gbox3d/vscode_tunnel_mater/main/dist/vscode-tunnel-master-0.1.0.tar.gz)과 [체크섬](https://raw.githubusercontent.com/gbox3d/vscode_tunnel_mater/main/dist/vscode-tunnel-master-0.1.0.tar.gz.sha256)을 받을 수 있습니다.

## 2. Ubuntu에서 검사하고 압축 풀기

아래 명령은 다운로드 폴더 기준입니다. 체크섬 검사가 성공하면 압축이 풀리고 설치 폴더로 이동합니다. 실패하면 두 파일을 같은 배포본에서 다시 받으세요.

```bash
cd ~/Downloads &&
sha256sum -c vscode-tunnel-master-0.1.0.tar.gz.sha256 &&
tar -xzf vscode-tunnel-master-0.1.0.tar.gz &&
cd vscode-tunnel-master-0.1.0
```

## 3. 터널 설치와 본인 인증

대상은 systemd를 사용하는 **Ubuntu 22.04 이상, amd64 또는 arm64**입니다. sudo 권한이 있는 일반 사용자로 실행하세요. Ubuntu에서 인터넷에 연결할 수 있어야 하며 인증용 브라우저는 다른 PC에 있어도 됩니다.

터널 이름 `my-ubuntu`를 원하는 이름으로 바꾸세요. 이름은 소문자·숫자·하이픈으로 1~20자이며 처음과 끝은 소문자 또는 숫자입니다. Microsoft 계정을 쓰려면 `github` 대신 `microsoft`를 넣으세요. [VS Code Server 약관](https://aka.ms/vscode-server-license)에 동의하면 아래 명령을 실행하세요.

```bash
bash scripts/setup-ubuntu.sh \
  --name my-ubuntu \
  --provider github \
  --accept-server-license-terms
```

1. sudo가 요청하면 Ubuntu 계정 암호를 입력하세요. 스크립트가 필요한 패키지를 설치하고 로그아웃 후에도 사용자 서비스가 실행되도록 설정합니다.
2. 스크립트가 공식 CLI를 내려받아 SHA256을 검증하고 관리 화면과 자동 점검 서비스를 설치합니다.
3. 최초 로그인 때 터미널에 나온 주소를 브라우저에서 열고 일회용 코드를 입력하세요. 본인 계정으로 승인할 때까지 터미널을 열어 두세요.
4. 등록이 끝나면 Ubuntu에서 `~/.local/bin/vscode-tunnel-master status`를 실행하세요. `starting`이면 잠시 후 다시 조회합니다. `healthy`이면 개발할 PC의 브라우저에서 응답의 `url`을 열고 같은 계정으로 로그인하세요. Ubuntu의 폴더를 열 수 있으면 첫 접속이 완료된 것입니다.

브라우저 인증 중 연결이 끊겼다면 압축을 푼 폴더에서 등록 단계만 다시 실행하세요.

```bash
bash scripts/register-tunnel.sh \
  --name my-ubuntu --provider github --accept-server-license-terms
```

설치와 등록을 다른 시간에 진행하려면 먼저 `bash scripts/install-ubuntu.sh`로 설치를 끝내고, 나중에 위 등록 명령을 실행하세요. 같은 이름으로 재실행하면 설치된 CLI와 저장된 로그인을 재사용합니다. 기존에 다른 도구가 설치한 서비스나 다른 이름의 등록이 발견되면 등록 단계에서 충돌을 알려 줍니다.

압축본에 동봉한 [INSTALL.md](INSTALL.md)에도 이 순서와 원격 관리 화면 접속 방법이 들어 있습니다.

## 관리 화면과 접속

Ubuntu 장비에서 [http://127.0.0.1:8765](http://127.0.0.1:8765)를 열고 다음 명령으로 확인한 관리 키를 입력하세요.

```bash
~/.local/bin/vscode-tunnel-master token
```

이 키는 해당 장비의 터널을 시작·중지하는 로컬 관리 키입니다. GitHub 비밀번호나 일회용 인증 코드를 넣지 마세요. 키는 브라우저 탭의 세션에 보관되며 화면의 잠금 버튼으로 지울 수 있습니다.

다른 PC에서 관리하려면 SSH로 로컬 포트를 전달합니다.

```bash
ssh -N -L 8765:127.0.0.1:8765 ubuntu-user@server-address
```

SSH 창을 열어 둔 채 그 PC의 브라우저에서 같은 관리 주소를 여세요. 설치할 때 예를 들어 `--port 8877`을 지정했다면 SSH 명령의 두 포트와 브라우저 주소의 포트를 모두 `8877`로 바꾸세요. Web UI는 `127.0.0.1`에만 바인딩합니다. VS Code 개발 접속은 관리 화면의 **VS Code 열기** 또는 `https://vscode.dev/tunnel/my-ubuntu`에서 등록에 사용한 계정으로 확인합니다. [공식 Remote Tunnels 문서](https://code.visualstudio.com/docs/remote/tunnels)

Web UI에서는 상태 확인, 시작, 중지, 재시작을 할 수 있습니다. 중지·재시작에는 확인창이 표시됩니다. 터널 서비스의 하위 프로세스도 종료될 수 있으므로 실행 중인 개발 작업을 확인한 뒤 사용하세요.

```bash
~/.local/bin/vscode-tunnel-master status
~/.local/bin/vscode-tunnel-master start
~/.local/bin/vscode-tunnel-master stop
~/.local/bin/vscode-tunnel-master restart
```

새 로그인 전에는 `~/.local/bin`이 PATH에 없을 수 있어 문서에서는 전체 경로를 사용합니다.

## 상태 판정과 자동 복구

| 화면 상태 | 의미와 다음 작업 |
|---|---|
| 설치·등록 필요 | 앱 설치와 터널 등록을 완료하세요. |
| 연결 시작 중 | 시작 직후 유예 시간입니다. 잠시 후 다시 확인하세요. |
| 로컬 연결 정상 | CLI의 이름·연결 상태와 해당 서비스 프로세스의 외부 TCP 연결을 확인했습니다. |
| 중지됨 | 서비스를 시작할 수 있습니다. 자동 복구는 중지를 취소하지 않습니다. |
| 연결 확인 필요 | CLI 상태와 실제 프로세스·연결이 일치하지 않습니다. 자동 점검 대상입니다. |
| 다시 로그인 필요 | 저장된 인증이 거부되었거나 사용자 인증 대기 중입니다. 아래 재인증 절차를 사용하세요. |
| 터널 등록 확인 필요 | 원격 등록을 찾지 못했습니다. 실제 등록 상태를 확인하세요. |
| 상태 확인 불가 | 서비스 소유권·프로세스·로그 등을 충분히 확인하지 못했습니다. 자동 재시작을 보류합니다. |

같은 Linux 사용자의 모든 프로세스를 합산하지 않고 **관리 대상 서비스의 cgroup과 하위 프로세스**를 확인합니다. CLI 업데이트로 생긴 자식 터널의 연결도 포함합니다. API와 관리 상태 파일에는 토큰, 인증 코드, 원본 로그를 담지 않습니다.

자동 점검은 부팅 후 약 3분부터 2분 간격으로 실행합니다. 시작 후 120초를 기다리고, 관측 가능한 연결 이상이 **2회 연속** 확인되며 릴레이 API 주소의 TCP 연결이 가능한 경우에만 재시작합니다. 재시작 후 15분 동안 추가 자동 재시작을 억제합니다. 네트워크 장애, 인증 필요, 등록 없음, 정보 부족, 중지 상태에서는 재시작하지 않습니다. DNS/TCP 점검만으로 모든 프록시·외부 서비스 장애를 구분할 수 있는 것은 아닙니다.

**로컬 연결 정상은 브라우저 접속 성공을 보장하지 않습니다.** 원격 등록의 유효성, 브라우저 로그인 계정과 접근 권한은 실제 VS Code 접속으로 확인해야 합니다. HTTP 200이나 `status` 명령의 종료 코드 0은 조회 성공을 뜻합니다. 연결 판단은 JSON의 `state`를 확인하세요.

## 인증과 등록 문제 해결

`401 Bad credentials` 또는 인증 대기 상태라면 같은 이름으로 명시적으로 재인증합니다.

```bash
~/.local/bin/vscode-tunnel-master register \
  --name my-ubuntu --provider github \
  --accept-server-license-terms --reauth
```

평소 재시작에는 로그인 절차가 없습니다. `--reauth`를 반복 실행하는 운영 방식은 피하고, 저장된 로그인이 실제로 거부된 경우에 사용하세요. 본인 인증 전에는 터널 등록이 끝나지 않습니다.

원격에서 삭제된 터널의 로컬 등록 정보가 남아 있으면 단순 재시작이나 서비스 재설치만으로 복구되지 않을 수 있습니다. 해당 등록을 새로 만들어야 한다고 확인한 경우에만 다음 절차를 사용합니다. `unregister`는 공식 서비스의 등록을 삭제하는 명령입니다.

```bash
~/.local/bin/vscode-tunnel-master stop
TMPDIR="/run/user/$(id -u)/vtm" \
  ~/.local/share/vscode-tunnel-master/bin/code \
  --cli-data-dir "$HOME/.vscode/cli" tunnel unregister
~/.local/bin/vscode-tunnel-master register \
  --name my-ubuntu --provider github --accept-server-license-terms
```

서비스 확인에는 아래 명령을 사용합니다. 공식 CLI 로그에는 인증 코드가 있을 수 있으므로 원문을 공개 이슈나 보드에 붙여 넣지 마세요.

```bash
systemctl --user status code-tunnel.service
systemctl --user status vscode-tunnel-master-web.service
systemctl --user status vscode-tunnel-master-watchdog.timer
journalctl --user -u vscode-tunnel-master-watchdog.service -n 30
```

공식 CLI 서비스 로그는 `~/.vscode/cli/tunnel-service.log`에 있을 수 있습니다. 사용자 systemd에 연결할 수 없으면 대상 사용자로 다시 로그인하거나 `scripts/register-tunnel.sh`를 사용하세요. 이 스크립트는 현재 사용자의 runtime·DBus 경로를 확인하고 설정합니다.

## 설치 위치

| 경로 | 용도 |
|---|---|
| `~/.local/bin/vscode-tunnel-master` | 실행 명령 |
| `~/.local/share/vscode-tunnel-master/app` | 독립 실행 가능한 앱 복사본 |
| `~/.local/share/vscode-tunnel-master/bin/code` | 공식 VS Code CLI |
| `~/.config/vscode-tunnel-master` | 설정과 Web UI 관리 키, 본인만 읽을 수 있는 파일 |
| `~/.local/state/vscode-tunnel-master` | 작업 잠금과 자동 복구 상태 |
| `~/.vscode/cli` | 공식 CLI의 등록·인증 프로필 |
| `/run/user/<UID>/vtm` | CLI와 서비스가 공유하는 IPC 임시 경로 |
| `~/.config/systemd/user` | 공식 터널 서비스와 앱의 Web·watchdog 서비스/타이머 |

소스 수정 후에는 `bash scripts/install-ubuntu.sh`로 앱을 다시 설치합니다. 사용자 설정과 CLI 인증 프로필은 유지합니다. 사용자 지정 포트를 썼다면 같은 `--port`를 지정하세요. 터널 CLI의 자체 업데이트는 공식 CLI가 담당하며, 설치 스크립트가 기존 바이너리를 매번 교체하지 않습니다.

## 개발과 검증

```bash
python3 -m tunnel_master --help
python3 -m unittest discover -s tests -p 'test_*.py' -v
for script in scripts/*.sh; do bash -n "$script"; done
```

Firefox와 geckodriver가 설치된 개발 환경에서는 선택적으로 브라우저 검사를 실행합니다. 이 도구들은 제품 실행에 필요하지 않습니다.

```bash
python3 tests/browser_smoke.py
```

검사는 임시 홈·프로세스 자료·가짜 서비스 응답을 사용합니다. HTTP 인증, 상태 분류, 자동 복구 억제, 설치 무결성, 등록 순서, 기존 서비스 보호를 검증합니다. 브라우저 검사는 실제 HTTP 서버에 가짜 manager를 연결하며 결과는 git 제외 경로 `localfiles/ui-check/`에 저장합니다.

배포본 기준으로 unittest 59개가 통과했습니다. 압축본을 실제로 전송·검사·해제한 후, 격리된 Ubuntu 사용자 환경에서 설치 스크립트와 설치된 앱의 관리 API까지 확인했습니다. 이 경로에서는 apt·systemd·OAuth를 모의 실행했습니다. 별도로 같은 압축본에서 공식 CLI 1.150.0의 실제 다운로드, SHA256, 실행 버전과 재사용을 확인했습니다. 기존 버전의 브라우저 검사 15개도 통과했습니다. **새 Ubuntu VM 전체 설치, 본인 계정 OAuth 승인, 재부팅 후 실제 원격 접속은 검증이 남아 있습니다.** arm64 다운로드 분기는 모의 응답으로 검사했습니다.
