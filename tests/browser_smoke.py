"""Optional Firefox smoke checks; synthetic manager, no installed tunnel changes.

Run from the repository: python3 tests/browser_smoke.py
Requires Firefox and geckodriver on PATH (Ubuntu snap location is also detected).
No Python dependencies. Artifacts go to ignored localfiles/ui-check/.
"""
import argparse
import base64
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tunnel_master.settings import Settings
from tunnel_master.web import make_server

ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
TOKEN = "synthetic-browser-key"


class Driver:
    def __init__(self, port):
        self.root = f"http://127.0.0.1:{port}"
        self.http = build_opener(ProxyHandler({}))
        self.session = ""
        value = self.command("POST", "/session", {"capabilities": {"alwaysMatch": {
            "browserName": "firefox", "moz:firefoxOptions": {
                "args": ["-headless", "-width", "1280", "-height", "1100"],
                "prefs": {"intl.accept_languages": "ko-KR"},
            },
        }}})
        self.session = "/session/" + value["sessionId"]

    def command(self, method, path, data=None):
        request = Request(self.root + self.session + path, method=method,
                          data=None if data is None else json.dumps(data).encode(),
                          headers={"Content-Type": "application/json"})
        try:
            with self.http.open(request, timeout=60) as response:
                return json.load(response).get("value")
        except HTTPError as error:
            value = json.load(error).get("value", {})
            raise RuntimeError(f"WebDriver {method} {path}: {value.get('error', error.code)}") from None

    def js(self, script, *args):
        return self.command("POST", "/execute/sync", {"script": script, "args": list(args)})

    def click(self, selector):
        element = self.command("POST", "/element", {"using": "css selector", "value": selector})[ELEMENT]
        self.command("POST", f"/element/{element}/click", {})

    def text(self, selector):
        return self.js("return document.querySelector(arguments[0]).textContent", selector)

    def type(self, selector, text):
        element = self.command("POST", "/element", {"using": "css selector", "value": selector})[ELEMENT]
        self.command("POST", f"/element/{element}/clear", {})
        self.command("POST", f"/element/{element}/value", {"text": text})

    def wait(self, expression, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.js("return " + expression):
                return
            time.sleep(.1)
        raise AssertionError("Browser condition timed out: " + expression)

    def screenshot(self, path):
        path.write_bytes(base64.b64decode(self.command("GET", "/screenshot")))


class FakeManager:
    def __init__(self):
        self.state = "healthy"
        self.actions = []

    def status(self):
        if self.state == "failed":
            raise RuntimeError("synthetic status failure")
        healthy = self.state == "healthy"
        return {"state": self.state, "label": {"healthy": "로컬 연결 정상", "stopped": "중지됨",
                "needs_login": "본인 인증 필요"}[self.state], "name": "ubuntu-workstation",
                "detail": "실제 터널을 변경하지 않는 화면 검사입니다.",
                "provider": "github", "url": "https://vscode.dev/tunnel/ubuntu-workstation",
                "service_active": self.state != "stopped", "process_count": 2 if healthy else 0,
                "socket_count": 1 if healthy else 0, "cli_state": "Connected" if healthy else "Disconnected",
                "watchdog": {"strikes": 0, "last_restart": None}, "updated_at": time.time()}

    def action(self, action):
        self.actions.append(action)
        self.state = "stopped" if action == "stop" else "healthy"
        return self.status()


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def run(geckodriver, output):
    output.mkdir(parents=True, exist_ok=True)
    checks = []

    def check(label, condition):
        if not condition:
            raise AssertionError(label)
        checks.append(label)
        print("PASS " + label, flush=True)

    with tempfile.TemporaryDirectory(prefix="vtm-browser-") as temporary:
        manager = FakeManager()
        server = make_server(Settings(Path(temporary)), manager=manager, port=0, token=TOKEN)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        driver = None
        port = free_port()
        with (output / "geckodriver.log").open("w") as log:
            process = subprocess.Popen([geckodriver, "--host", "127.0.0.1", "--port", str(port)],
                                       stdout=log, stderr=subprocess.STDOUT)
            try:
                opener = build_opener(ProxyHandler({}))
                for _ in range(100):
                    try:
                        with opener.open(f"http://127.0.0.1:{port}/status", timeout=1):
                            break
                    except (OSError, URLError):
                        if process.poll() is not None:
                            raise RuntimeError("geckodriver exited; see localfiles/ui-check/geckodriver.log")
                        time.sleep(.1)
                else:
                    raise RuntimeError("geckodriver startup timed out")
                driver = Driver(port)
                driver.command("POST", "/url", {"url": f"http://127.0.0.1:{server.server_port}"})
                driver.wait("document.querySelector('#login-form') !== null")
                driver.js("window.__errors=[];addEventListener('error',e=>__errors.push(e.message));addEventListener('unhandledrejection',()=>__errors.push('unhandled promise')); ")
                check("dashboard is locked initially", driver.js("return document.querySelector('#dashboard').hidden"))
                driver.type("#token", "wrong-key")
                driver.click("#login-form button")
                driver.wait("!document.querySelector('#notice').hidden && !document.querySelector('#login-form button').disabled")
                check("wrong key is rejected", driver.js("return document.querySelector('#dashboard').hidden"))
                driver.type("#token", TOKEN)
                driver.click("#login-form button")
                driver.wait("!document.querySelector('#dashboard').hidden && !document.querySelector('#restart').disabled")
                check("login displays healthy named tunnel", driver.text("#tunnel-name") == "ubuntu-workstation"
                      and driver.text("#state-label") == "로컬 연결 정상")
                check("healthy tunnel exposes only expected VS Code link", driver.js(
                    "return !document.querySelector('#open-tunnel').hidden && document.querySelector('#open-tunnel').href === arguments[0]",
                    "https://vscode.dev/tunnel/ubuntu-workstation"))
                check("entered key is cleared", driver.js("return document.querySelector('#token').value === ''"))
                driver.screenshot(output / "desktop.png")
                manager.state = "failed"
                driver.click("#refresh")
                driver.wait("!document.querySelector('#refresh').disabled && !document.querySelector('#notice').hidden")
                check("failed status clears stale healthy badge and link", driver.js(
                    "return document.querySelector('#state-label').dataset.state === 'unknown' && document.querySelector('#state-label').textContent !== '로컬 연결 정상' && document.querySelector('#open-tunnel').hidden && !document.querySelector('#open-tunnel').hasAttribute('href')"))
                driver.screenshot(output / "status-failed.png")
                manager.state = "healthy"
                driver.click("#refresh")
                driver.wait("document.querySelector('#state-label').dataset.state === 'healthy' && !document.querySelector('#refresh').disabled")
                check("successful refresh restores healthy link", driver.js(
                    "return !document.querySelector('#open-tunnel').hidden && document.querySelector('#notice').hidden"))
                driver.click("#restart")
                driver.wait("document.querySelector('#confirm').open")
                driver.click('#confirm button[value="cancel"]')
                check("cancel does not call restart", manager.actions == [])
                driver.click("#restart")
                driver.wait("document.querySelector('#confirm').open")
                driver.click('#confirm button[value="confirm"]')
                driver.wait("!document.querySelector('#restart').disabled")
                check("confirmed restart calls backend exactly once", manager.actions == ["restart"])
                driver.click("#stop")
                driver.wait("document.querySelector('#confirm').open")
                driver.click('#confirm button[value="confirm"]')
                driver.wait("document.querySelector('#state-label').dataset.state === 'stopped' && !document.querySelector('#start').disabled")
                check("stopped tunnel hides open link", driver.js("return document.querySelector('#open-tunnel').hidden"))
                driver.click("#start")
                driver.wait("document.querySelector('#state-label').dataset.state === 'healthy' && !document.querySelector('#refresh').disabled")
                check("start returns to healthy without authentication flow", manager.actions == ["restart", "stop", "start"])
                manager.state = "needs_login"
                driver.click("#refresh")
                driver.wait("document.querySelector('#state-label').dataset.state === 'needs_login'")
                check("rejected credential hides link and explains reauth", driver.js("return document.querySelector('#open-tunnel').hidden")
                      and "--reauth" in driver.text("#register-command"))
                driver.command("POST", "/window/rect", {"width": 390, "height": 900})
                # Firefox desktop enforces a minimum outer width. A test-only
                # 390 px page width still exercises the mobile breakpoint and wrapping.
                viewport = driver.js("return innerWidth")
                if viewport != 390:
                    driver.js("document.documentElement.style.width='390px';document.body.style.width='390px';")
                check("390 px mobile layout does not overflow", driver.js(
                    "return document.body.scrollWidth <= 390 && Array.from(document.querySelectorAll('main *')).every(e=>e.getBoundingClientRect().right<=390.5 || e.hidden || e.closest('[hidden]') || getComputedStyle(e).display==='none')"))
                driver.screenshot(output / "mobile.png")
                driver.click("#logout")
                driver.wait("document.querySelector('#dashboard').hidden")
                check("logout clears session key", driver.js("return sessionStorage.getItem('vtm-token') === null"))
                check("no browser errors", driver.js("return window.__errors.length === 0"))
                result = {"passed": len(checks), "checks": checks, "mobile_page_width": 390,
                          "mobile_browser_viewport": viewport, "backend": "synthetic; no system services modified"}
                (output / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
                print(json.dumps(result, ensure_ascii=False))
            finally:
                if driver is not None:
                    try:
                        driver.command("DELETE", "")
                    except Exception:
                        pass
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geckodriver", default=shutil.which("geckodriver") or "/snap/bin/geckodriver")
    parser.add_argument("--output", type=Path, default=ROOT / "localfiles/ui-check")
    args = parser.parse_args()
    if not Path(args.geckodriver).is_file():
        parser.error("geckodriver is unavailable; this optional browser check requires an existing Firefox installation")
    run(args.geckodriver, args.output)


if __name__ == "__main__":
    main()
