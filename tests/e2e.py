"""Real container and real bridge, with a stand-in for Telegram and Claude: python3 tests/e2e.py
Needs Docker. Removes everything it created."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from gubschi_bridge.sandbox import Sandbox  # noqa: E402
from gubschi_bridge.store import Store  # noqa: E402

updates, sent, seen, bad = [], [], 0, 0


class Telegram(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"] or 0))
        method, result = self.path.split("/")[-1], {}
        if method == "getUpdates":
            offset, end = json.loads(body)["offset"], time.time() + 5
            while not (result := [u for u in updates if u["update_id"] >= offset]) and time.time() < end:
                time.sleep(0.05)
        elif method == "getFile":
            result = {"file_path": "documents/file_1.pdf"}
        elif method == "sendMessage":
            sent.append(json.loads(body)["text"])
        elif method == "sendDocument":
            sent.append(body.decode())
        self.reply(json.dumps({"ok": True, "result": result}).encode())

    def do_GET(self):
        self.reply(b"file content")

    def reply(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def say(text, user=42, **more):
    updates.append({"update_id": len(updates) + 1, "message": {"from": {"id": user}, "chat": {"id": user, "type": "private"}, "text": text, **more}})


def wait(text, secs=20):
    """The next message to the owner that contains the text."""
    global seen
    end = time.time() + secs
    while time.time() < end:
        for i in range(seen, len(sent)):
            if text in sent[i]:
                seen = i + 1
                return sent[i]
        time.sleep(0.05)
    return ""


def check(ok, text):
    global bad
    bad += not ok
    print("ok    " if ok else "FAILED", text, flush=True)


def run(command):
    say("RUN " + command)
    return wait("exit ") or "no answer"


def call(**arguments):
    say("CALL " + json.dumps(arguments))
    return wait("tool: ")


name = f"gubschi-bridge-test-{os.getpid()}"
ThreadingHTTPServer.handle_error = lambda *a: None  # the bridge is killed while it waits
server = ThreadingHTTPServer(("127.0.0.1", 0), Telegram)
threading.Thread(target=server.serve_forever, daemon=True).start()
tmp = tempfile.TemporaryDirectory()
os.environ["GUBSCHI_BRIDGE_DIR"] = tmp.name + "/state"
secret = Path(tmp.name, "secret.txt")
secret.write_text("host secret")
store = Store(tmp.name + "/state/test")
config = {"name": name, "environment": str(ROOT / "tests/environment"),
          "telegram": {"token": "123:abc", "user": 42, "api": f"http://127.0.0.1:{server.server_port}"}}
store.save_config(config)
log = open(tmp.name + "/log", "w+")


def start():
    return subprocess.Popen([ROOT / "gubschi", "run", "test"], stdout=log, stderr=log)


try:
    Sandbox(store).build()
    bridge = start()
    say("hello")
    check("[fresh] telegram: hello" in wait("hello"), "an answer arrives")
    say("again")
    check("[resumed]" in wait("again"), "the conversation continues")
    say("intruder", 666)
    say("", document={"file_id": "f", "file_name": "../my sheet.pdf"}, caption="look")
    answer = wait("look")
    check("my sheet.pdf" in answer and not any("intruder" in s for s in sent), "files arrive, strangers are ignored")
    check("file content" in run("cat ~/inbox/*/*sheet.pdf"), "Claude can read the file")

    check("exit 0" not in run(f"cat {secret}") and "host secret" not in str(sent), "files of the computer are out of reach")
    check("123:abc" not in run("env; cat /run/gubschi-bridge/* ; ls -R /run/gubschi-bridge"), "the bot token is out of reach")
    check("exit 0" not in run("rm -f /run/gubschi-bridge/socket"), "Claude cannot remove the connection")
    check("exit 0" not in run(f"curl -s -m 3 http://$(ip route 2>/dev/null | cut -d' ' -f3 | head -1):{server.server_port}/ || curl -s -m 3 http://127.0.0.1:{server.server_port}/"),
          "programs that listen only on the computer itself are out of reach")

    run(f"echo data > ~/x.txt; ln -s {secret} ~/link")
    call(to="telegram", text="the caption", files=["x.txt"])
    check(any("data" in s and "x.txt" in s for s in sent), "Claude can send files")
    check("No such file" in call(to="telegram", files=["link"]) and "host secret" not in str(sent), "a link does not lead out of the container")
    subprocess.run([ROOT / "gubschi", "deny", "timer"], check=True, stdout=subprocess.DEVNULL)
    check("PermissionError" in call(to="timer", text="x", when="06:30"), "deny works while running")
    subprocess.run([ROOT / "gubschi", "allow", "timer"], check=True, stdout=subprocess.DEVNULL)
    check("timer 1 set" in call(to="timer", text='CALL {"to": "telegram", "text": "time for tea"}',
                                when=f"{datetime.now() + timedelta(minutes=1):%Y-%m-%d %H:%M}"), "Claude can set a timer")

    say("RUN sleep 300; echo woke")
    time.sleep(2)
    say("waiting message")
    time.sleep(1)
    say("/stop")
    check("waiting: 1" in wait("Stopped."), "/stop answers at once")
    check(wait("waiting message"), "the next message is handled")
    check("sleep 300" not in run("ps ax | grep -v grep; true"), "the stopped command is really gone")
    say("RUN sleep 301")
    while len(updates) and store.waiting() == 0:
        time.sleep(0.01)
    say("/stop")
    say("after a very early stop")
    check(wait("after a very early stop"), "/stop also works while Claude is starting")
    store.save_config({**store.config, "timeout_minutes": 0.05})
    say("RUN sleep 302")
    check(wait("stopped after"), "a run that takes too long is stopped")
    store.save_config({**store.config, "timeout_minutes": 90})

    call(to="agent", text="RUN sleep 3; echo result")
    say("quick question")
    check(wait("quick question", 2), "Claude answers while a helper works")
    check("agent 1 says exit 0: result" in wait("agent 1 says"), "the result comes back to Claude, who passes it on")
    call(to="agent", text="more", agent=1)
    check("[resumed] task: more" in wait("agent 1 says"), "a helper can be continued")
    call(to="agent", text="RUN sleep 303")
    time.sleep(1)
    say("/stop")
    check("Stopped by your owner" in wait("agent 2 says"), "/stop also stops helpers")
    check("sleep 303" not in run("ps ax | grep -v grep; true"), "their commands are gone as well")
    call(to="agent", text="RUN sleep 304")
    time.sleep(1)
    say("/new")
    say("fresh start")
    check("[fresh]" in wait("fresh start"), "/new starts a new conversation")

    say("RUN sleep 4; echo survived")
    time.sleep(2)
    bridge.kill()
    bridge.wait()
    say("while it was off")
    bridge = start()
    check("Interrupted" in wait("agent 3 says", 30), "Claude hears about helpers that were interrupted")
    for text, what in (("survived", "a message is not lost if the bridge is killed"), ("while it was off", "messages sent in the meantime arrive")):
        end = time.time() + 20  # in any order, or together with the one above
        while text not in str(sent) and time.time() < end:
            time.sleep(0.05)
        check(text in str(sent), what)
    check(wait("time for tea", 75), "the timer wakes Claude, and Claude writes to the owner")

    bridge.terminate()
    bridge.wait()
    Sandbox(store).build()
    bridge = start()
    check("data" in run("cat ~/x.txt"), "the home folder survives a rebuild")
    log.seek(0)
    check("123:abc" not in log.read(), "the bot token is not in the log")
finally:
    bridge.terminate()
    if bad:
        log.seek(0)
        print(log.read()[-6000:], sent[-5:])
    for c in (["rm", "-f", name], ["volume", "rm", name + "-home"], ["network", "rm", name], ["rmi", name + "-environment"]):
        subprocess.run(["docker", *c], capture_output=True)
sys.exit(bool(bad))
