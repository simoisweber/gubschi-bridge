"""The browser in a real container: python3 tests/browser.py. Needs Docker. Removes everything it created."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from gubschi_bridge.cli import Tunnel  # noqa: E402
from gubschi_bridge.sandbox import Sandbox, docker  # noqa: E402
from gubschi_bridge.store import Store  # noqa: E402

bad = 0
SITE = """
from http.server import *
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        if self.path == "/login": self.send_header("Set-Cookie", "session=secret42")
        self.end_headers()
        self.wfile.write(("<title>t</title>cookie: " + str(self.headers["Cookie"])).encode())
HTTPServer(("127.0.0.1", 8000), H).serve_forever()
"""


def check(ok, text):
    global bad
    bad += not ok
    print("ok    " if ok else "FAILED", text, flush=True)


def sh(command):
    r = docker("exec", name, "sh", "-c", command, check=False)
    return (r.stdout + r.stderr).decode()


def ready():
    subprocess.run(["docker", "exec", "-d", name, "python3", "-c", SITE], check=True)
    end = time.time() + 40
    while "webSocketDebuggerUrl" not in sh("curl -s http://127.0.0.1:9222/json/version") and time.time() < end:
        time.sleep(0.3)


def visit(url):
    """Open a page with the tools that Claude gets."""
    p = subprocess.Popen(["docker", "exec", "-i", name, "playwright-mcp", "--cdp-endpoint", "http://127.0.0.1:9222", "--output-dir", "/tmp/browser"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    threading.Timer(40, p.kill).start()

    def ask(number, method, **params):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}) + "\n")
        p.stdin.flush()
        for line in p.stdout:
            if json.loads(line).get("id") == number:
                return line
        return ""

    ask(1, "initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "test", "version": "1"})
    p.stdin.write('{"jsonrpc": "2.0", "method": "notifications/initialized"}\n')
    ask(2, "tools/call", name="browser_navigate", arguments={"url": url})
    answer = ask(3, "tools/call", name="browser_evaluate", arguments={"function": "() => document.body.innerText"})
    p.kill()
    return answer


tmp = tempfile.TemporaryDirectory()
store = Store(tmp.name + "/browser")
name = f"gubschi-bridge-browser-test-{os.getpid()}"
store.save_config({"name": name})
sandbox = Sandbox(store)
try:
    sandbox.build()
    sandbox.start()
    ready()
    visit("http://127.0.0.1:8000/login")
    check("secret42" in visit("http://127.0.0.1:8000/"), "Claude's tools control the browser, and it keeps running")

    tunnel = Tunnel(0, name)
    threading.Thread(target=tunnel.serve_forever, daemon=True).start()
    port = tunnel.server_address[1]
    check(b"noVNC" in urllib.request.urlopen(f"http://127.0.0.1:{port}/vnc.html", timeout=20).read(), "the owner can open the screen")
    check(docker("port", name).stdout == b"", "the container opens no port")
    ports = sh("cat /proc/net/tcp /proc/net/tcp6")
    others = [line for line in ports.splitlines() if " 0A " in line and line.split()[1].split(":")[0] not in ("0100007F", "0B00007F", "00000000000000000000000001000000")]
    check(not others, "everything in the container listens only on 127.0.0.1")
    check(len(sh("cat /tmp/screen-password")) == 8, "the screen has a password")

    sh("printf '#!/bin/sh\\necho x >> ~/count; sleep 1\\n' > ~/services/counter; chmod +x ~/services/counter; echo no > ~/services/notes.txt")
    time.sleep(25)
    check(sh("cat ~/count").count("x") in (2, 3), "a service is started, and again when it ends")

    docker("stop", name)
    sandbox.start()
    ready()
    check("secret42" in visit("http://127.0.0.1:8000/"), "logins survive a restart")
    count = sh("cat ~/count").count("x")
    time.sleep(12)
    check(sh("cat ~/count").count("x") > count, "services run again after a restart")
    sandbox.build()
    sandbox.start()
    ready()
    check("secret42" in visit("http://127.0.0.1:8000/"), "logins survive a rebuild")
finally:
    for c in (["rm", "-f", name], ["volume", "rm", name + "-home"], ["network", "rm", name]):
        subprocess.run(["docker", *c], capture_output=True)
sys.exit(bool(bad))
