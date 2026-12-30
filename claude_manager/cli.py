import argparse
import getpass
import secrets
import subprocess
import sys
import time
from pathlib import Path

from .channels import CHANNELS
from .channels.telegram import Api, TelegramError
from .manager import Manager
from .sandbox import Sandbox, SandboxError
from .store import Store

PROGRAM = Path(__file__).resolve().parent.parent / "claude-manager"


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
    systemctl("stop", unit(store), check=False)  # only one program can read from a Telegram bot
    if not config["telegram"] or input("Connect another Telegram bot? (y/n) ").lower().startswith("y"):
        print("In Telegram, write to @BotFather, send /newbot and copy the token.")
        token = getpass.getpass("Bot token (not shown): ").strip()
        config["telegram"] = {"token": token, "user": pair(Api(token))}
    store.save_config(config)
    sandbox = Sandbox(store)
    sandbox.build()
    sandbox.start()
    cmd_login(store, o)
    path = Path.home() / ".config/systemd/user" / unit(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"""[Unit]
Description=Claude Manager
[Service]
Environment="CLAUDE_MANAGER_DIR={store.dir}"
ExecStart="{PROGRAM}" run
Restart=always
RestartSec=15
[Install]
WantedBy=default.target
""")
    systemctl("daemon-reload")
    systemctl("enable", "--now", unit(store))
    print("\nDone. Write to your bot.")


def cmd_run(store, o):
    Manager(store).run()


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


def cmd_allow(store, o):
    config = store.config
    config["allow"][o.channel] = o.command == "allow"
    store.save_config(config)
    print("Claude may send to: " + (", ".join(k for k, v in config["allow"].items() if v) or "nothing"))


def cmd_status(store, o):
    config = store.config
    systemctl("is-active", unit(store), check=False)
    print("Claude may send to: " + (", ".join(k for k, v in config["allow"].items() if v) or "nothing"))
    print(f"waiting messages: {store.waiting()}")
    for t in store.db.execute("SELECT * FROM timers ORDER BY id"):
        print(f"timer {t['id']}: {t['due']}: {t['message'].splitlines()[0]}")


def main():
    p = argparse.ArgumentParser(prog="claude-manager", description="Passes messages to an isolated Claude, and Claude's wishes back.")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for name, fn, text in (
            ("setup", cmd_setup, "connect Telegram, build the container, log in and start"),
            ("run", cmd_run, "run in this terminal"),
            ("status", cmd_status, "show permissions, waiting messages and timers"),
            ("allow", cmd_allow, "allow Claude to send to a channel"),
            ("deny", cmd_allow, "forbid it"),
            ("build", cmd_build, "build the container again, after a change or to update Claude"),
            ("login", cmd_login, "log Claude in"),
            ("shell", cmd_shell, "open a terminal in the container")):
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(fn=fn)
        if fn is cmd_allow:
            s.add_argument("channel", choices=[c.name for c in CHANNELS])
    o = p.parse_args()
    try:
        o.fn(Store(), o)
    except (SandboxError, TelegramError, subprocess.CalledProcessError) as e:
        sys.exit(f"Error: {e}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled.")
