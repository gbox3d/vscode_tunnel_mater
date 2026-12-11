# Ubuntu에 VS Code 터널 설치하기

이 안내서는 `vscode-tunnel-master-0.1.0.tar.gz`를 받은 사람을 위한 설치 순서입니다. Ubuntu에 터널을 설치하면 다른 PC의 브라우저에서 그 Ubuntu의 파일을 열어 개발할 수 있습니다.

## 1. 설치할 계정과 파일 확인

대상은 systemd를 사용하는 Ubuntu 22.04 이상, amd64 또는 arm64 장비입니다. 터널을 사용할 일반 계정으로 Ubuntu 터미널을 열거나 SSH로 로그인하세요. 이 계정에 sudo 권한이 필요합니다. Ubuntu는 패키지·공식 VS Code CLI·터널 서비스에 인터넷으로 연결할 수 있어야 합니다. 인증용 브라우저는 다른 PC에 있어도 됩니다.

```bash
whoami
. /etc/os-release && echo "$PRETTY_NAME"
dpkg --print-architecture
ps -p 1 -o comm=
```

차례로 일반 사용자 이름, Ubuntu 버전, `amd64` 또는 `arm64`, `systemd`가 표시되는지 확인하세요.

배포자가 제공한 압축 파일과 같은 이름의 `.sha256` 파일을 Ubuntu의 같은 폴더에 저장하세요. 예를 들어 다운로드 폴더에 두 파일이 있으면 아래 명령으로 검사하고 압축을 풉니다. 두 파일을 SSH로 홈 폴더에 받았다면 첫 줄을 `cd ~`로 바꾸세요. 이미 압축을 풀어 이 문서를 읽고 있다면 패키지 폴더 안에서 2단계로 진행할 수 있습니다.

```bash
cd ~/Downloads &&
sha256sum -c vscode-tunnel-master-0.1.0.tar.gz.sha256 &&
tar -xzf vscode-tunnel-master-0.1.0.tar.gz &&
cd vscode-tunnel-master-0.1.0
```

검사가 성공하면 파일 이름 옆에 `OK` 또는 성공 문구가 표시됩니다. 실패하면 압축 파일과 체크섬을 같은 배포본에서 다시 받으세요.

## 2. 설치하고 본인 계정으로 등록

아래 예시는 장비 이름을 `my-ubuntu`, 로그인 제공자를 GitHub로 정합니다. 다른 장비와 구별하기 쉬운 이름으로 바꾸세요. 이름은 영문 소문자·숫자·하이픈으로 1~20자이며 처음과 끝은 영문 또는 숫자여야 합니다. Microsoft 계정을 쓰면 `github`를 `microsoft`로 바꾸세요. [VS Code Server 약관](https://aka.ms/vscode-server-license)을 확인하고 동의하면 실행하세요.

```bash
bash scripts/setup-ubuntu.sh \
  --name my-ubuntu \
  --provider github \
  --accept-server-license-terms
```

1. sudo가 묻는 암호는 현재 Ubuntu 계정의 암호입니다. 스크립트가 필요한 Ubuntu 패키지와 공식 VS Code CLI를 설치하고 CLI 파일의 SHA256을 검사합니다.
2. 최초 등록 때 터미널에 나타난 주소를 브라우저에서 열어 일회용 코드를 입력합니다. 터널을 쓸 본인 계정으로 로그인하고 브라우저에서 승인을 마칠 때까지 터미널을 열어 두세요.
3. 터미널이 터널 서비스를 등록하고 상태를 출력합니다. 같은 제공자로 이미 로그인한 계정에서는 저장된 인증을 재사용할 수 있습니다.

패키지 설치는 끝났고 브라우저 인증 중에 코드가 만료되거나 터미널이 끊겼다면, 패키지 폴더에서 등록 단계만 다시 실행하세요.

```bash
bash scripts/register-tunnel.sh \
  --name my-ubuntu --provider github --accept-server-license-terms
```

## 3. 다른 PC에서 실제 접속 확인

Ubuntu 터미널에서 다음 명령을 실행하세요.

```bash
~/.local/bin/vscode-tunnel-master status
```

`state`가 `starting`이면 잠시 후 같은 명령으로 다시 확인하세요. `healthy`이면 응답의 `url`을 개발에 사용할 PC의 브라우저에서 엽니다. 예시 이름이면 주소는 `https://vscode.dev/tunnel/my-ubuntu`입니다. 등록한 계정으로 로그인한 뒤 Ubuntu의 폴더를 열 수 있으면 접속 확인이 끝납니다.

## 4. 관리 화면 열기

Ubuntu에서 `~/.local/bin/vscode-tunnel-master token`을 실행해 로컬 관리 키를 확인합니다. Ubuntu 자체에 브라우저가 있다면 `http://127.0.0.1:8765`에서 키를 입력하세요. 관리 화면에서 상태를 확인하고 터널을 시작·중지·재시작할 수 있습니다.

Ubuntu가 원격 서버라면 **브라우저를 사용할 PC**에서 아래 명령을 실행하세요. `ubuntu-user@server-address`를 평소 SSH로 로그인하는 사용자명과 장비 주소로 바꾸세요. SSH 창을 열어 둔 상태로 그 PC에서 `http://127.0.0.1:8765`를 여세요.

```bash
ssh -N -L 8765:127.0.0.1:8765 ubuntu-user@server-address
```

기본 관리 포트를 다른 프로그램이 사용하면 설치 명령에 예를 들어 `--port 8877`을 추가하세요. 이 경우 브라우저 주소와 SSH 명령의 두 포트에도 `8877`을 사용합니다.
