import argparse
import getpass
import os
import re
import secrets
import socketserver
import subprocess
import sys
import time
from pathlib import Path

from .channels import CHANNELS
from .channels.telegram import Api, TelegramError
from .bridge import Bridge
from .sandbox import Sandbox, SandboxError, docker
from .store import Store, names, root

PROGRAM = Path(__file__).resolve().parent.parent / "gubschi"


def find(name, new=False):
    """The gubschi with this name. Without a name: the only one there is."""
    have = names()
    if new:
        if have:
            print("You already have: " + ", ".join(have))
        while not name or not re.fullmatch("[a-z0-9][a-z0-9-]{0,29}", name):
            if name:
                print("Please use only a-z, 0-9 and -, at most 30 characters.")
            name = input("Name your gubschi: ").strip().lower()
        if name in have:
            print(f"{name} exists already and is set up again. Its files and settings stay.")
    elif not have:
        sys.exit("There is no gubschi yet. Start with: ./gubschi setup")
    elif not name and len(have) > 1:
        sys.exit("Which one? Add the name to the command: " + ", ".join(have))
    elif name and name not in have:
        sys.exit(f"There is no gubschi called {name}. You have: " + ", ".join(have))
    return Store(root() / (name or have[0]))


def unit(store):
    return f"{store.config['name']}.service"


def systemctl(*args, check=True):
    return subprocess.run(["systemctl", "--user", *args], check=check).returncode


def pair(api):
    """Find the owner's Telegram id: only someone who sees this terminal knows the code."""
    code = f"{secrets.randbelow(10**6):06d}"
    print(f"\nOpen https://t.me/{api.call('getMe')['username']} and send this code: {code}\nWaiting ...", flush=True)
    offset, end = 0, time.time() + 600
    while time.time() < end:
        for u in api.call("getUpdates", timeout=25, offset=offset):
            offset, msg = u["update_id"] + 1, u.get("message", {})
            if msg.get("text", "").strip() == code:
                api.call("getUpdates", offset=offset)  # marks the code as read
                print("Connected.")
                return msg["from"]["id"]
    raise TelegramError("no code arrived within 10 minutes")


def cmd_setup(store, o):
    config = store.config
    path = Path.home() / ".config/systemd/user" / unit(store)
    if path.exists():
        systemctl("stop", unit(store), check=False)  # only one program can read from a Telegram bot
    if not config["telegram"] or input("Connect another Telegram bot? (y/n) ").lower().startswith("y"):
        print("In Telegram, write to @BotFather, send /newbot and copy the token.")
        token = getpass.getpass("Bot token (not shown): ").strip()
        for other in names():
            if other != store.dir.name and (Store(root() / other).config["telegram"] or {}).get("token") == token:
                sys.exit(f"{other} already uses this bot. Every gubschi needs its own.")
        config["telegram"] = {"token": token, "user": pair(Api(token))}
    store.save_config(config)
    sandbox = Sandbox(store)
    sandbox.build()
    sandbox.start()
    cmd_login(store, o)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"""[Unit]
Description=Gubschi Bridge: {store.dir.name}
[Service]
Environment="GUBSCHI_BRIDGE_DIR={root()}"
ExecStart="{PROGRAM}" run {store.dir.name}
Restart=always
RestartSec=15
[Install]
WantedBy=default.target
""")
    systemctl("daemon-reload")
    systemctl("enable", "--now", unit(store))
    print(f"\nDone. Write to your bot. {store.dir.name} runs as the service {unit(store)}")


def cmd_run(store, o):
    Bridge(store).run()


def cmd_build(store, o):
    was = systemctl("is-active", "--quiet", unit(store), check=False) == 0
    Sandbox(store).build()
    if was:
        systemctl("restart", unit(store))
    else:
        Sandbox(store).start()


def cmd_login(store, o):
    print("\nClaude shows a link. Open it in a browser, sign in and paste the code here.\n", flush=True)
    subprocess.run(["docker", "exec", "-it", store.config["name"], "claude", "auth", "login"])


def cmd_shell(store, o):
    subprocess.run(["docker", "exec", "-it", store.config["name"], "bash"])


class Tunnel(socketserver.ThreadingTCPServer):
    """Connects a port of this computer with the browser's screen. Without it, nothing outside of the container can reach the screen."""
    allow_reuse_address = daemon_threads = True

    def __init__(self, port, container):
        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                subprocess.run(["docker", "exec", "-i", container, "socat", "STDIO", "TCP:127.0.0.1:6080"],
                               stdin=self.request, stdout=self.request, stderr=subprocess.DEVNULL)
        super().__init__(("127.0.0.1", port), Handler)


def cmd_browser(store, o):
    sandbox = Sandbox(store)
    sandbox.start()
    password = docker("exec", sandbox.name, "cat", "/tmp/screen-password").stdout.decode()
    try:
        tunnel = Tunnel(o.port, sandbox.name)
    except OSError as e:
        sys.exit(f"Port {o.port} cannot be used ({e.strerror}). Choose another one, for example: --port {o.port + 1}")
    here = os.environ.get("SSH_CONNECTION", "").split()
    if here:
        address = here[2] if len(here) == 4 else "THIS-COMPUTER"
        port = f"-p {here[3]} " if len(here) == 4 and here[3] != "22" else ""
        print(f"You are connected with SSH. Run this on the computer in front of you, and leave it open:\n\n"
              f"    ssh {port}-N -L {o.port}:127.0.0.1:{o.port} {getpass.getuser()}@{address}\n\nThen open there:")
    else:
        print("Open:")
    print(f"\n    http://127.0.0.1:{o.port}/vnc.html#autoconnect=true&resize=scale&password={password}\n\n"
          "Whoever has this link can use the browser while this command runs. Ctrl+C ends it, the browser keeps running.", flush=True)
    with tunnel:
        tunnel.serve_forever()


def cmd_allow(store, o):
    config = store.config
    config["allow"][o.channel] = o.command == "allow"
    store.save_config(config)
    print("Claude may send to: " + (", ".join(k for k, v in config["allow"].items() if v) or "nothing"))


def cmd_status(store, o):
    config = store.config
    print(f"{store.dir.name}: ", end="", flush=True)
    systemctl("is-active", unit(store), check=False)
    print("Claude may send to: " + (", ".join(k for k, v in config["allow"].items() if v) or "nothing"))
    print(f"waiting messages: {store.waiting()}")
    for t in store.db.execute("SELECT * FROM timers ORDER BY id"):
        print(f"timer {t['id']}: {t['due']}: {t['message'].splitlines()[0]}")
    for a in store.db.execute("SELECT * FROM agents WHERE state != 'finished' ORDER BY id"):
        print(f"agent {a['id']}: {a['state']}: {a['prompt'].splitlines()[0]}")


def main():
    p = argparse.ArgumentParser(prog="gubschi", description="Passes messages to an isolated Claude, and Claude's wishes back.")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for name, fn, text in (
            ("setup", cmd_setup, "connect Telegram, build the container, log in and start"),
            ("run", cmd_run, "run in this terminal"),
            ("status", cmd_status, "show permissions, waiting messages, timers and agents"),
            ("allow", cmd_allow, "allow Claude to send to a channel"),
            ("deny", cmd_allow, "forbid it"),
            ("build", cmd_build, "build the container again, after a change or to update Claude"),
            ("login", cmd_login, "log Claude in"),
            ("browser", cmd_browser, "see and use Claude's browser, for example to log in to a website"),
            ("shell", cmd_shell, "open a terminal in the container")):
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(fn=fn)
        if fn is cmd_allow:
            s.add_argument("channel", choices=[c.name for c in CHANNELS])
        if fn is cmd_browser:
            s.add_argument("--port", type=int, default=6080)
        s.add_argument("name", nargs="?", type=str.lower, help="which gubschi. Not needed if you have only one")
    o = p.parse_args()
    try:
        if o.fn is cmd_status and not o.name and len(names()) > 1:
            for i, name in enumerate(names()):
                print(end="\n" if i else "")
                cmd_status(find(name), o)
        else:
            o.fn(find(o.name, new=o.fn is cmd_setup), o)
    except (SandboxError, TelegramError, subprocess.CalledProcessError) as e:
        sys.exit(f"Error: {e}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled.")
