"""The isolated environment: a Docker container that keeps running, with a home folder that survives rebuilds.

Files go in and out through `docker exec`, never through a folder of the computer. A link that Claude makes
in the container can therefore never lead the bridge to a file outside.
"""
import json
import os
import re
import subprocess
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent / "container"
HOME = "/home/claude"
PIDS = "/tmp/gubschi-bridge-pid"  # one file per run
SOCKET_DIR = "/run/gubschi-bridge"
MAX_FILE = 50_000_000  # Telegram's limit for bots


class SandboxError(Exception):
    pass


class Failed(Exception):
    def __init__(self, text, retry=True):
        super().__init__(text)
        self.retry = retry


class Stopped(Exception):
    pass


def docker(*args, input=None, check=True, timeout=120):
    r = subprocess.run(["docker", *args], input=input, capture_output=True, timeout=timeout)
    if check and r.returncode:
        raise SandboxError(f"docker {args[0]}: {(r.stderr or r.stdout).decode(errors='replace').strip()[-800:]}")
    return r


class Sandbox:
    def __init__(self, store):
        self.store = store

    @property
    def name(self):
        return self.store.config["name"]

    def build(self):
        """Build the image and remove the old container. The home folder stays."""
        config = self.store.config
        for tag, folder in (("gubschi-bridge", BASE), (f"{self.name}-environment", config["environment"])):
            if folder:
                subprocess.run(["docker", "build", "-t", tag, "--build-arg", f"UID={os.getuid()}",
                                os.path.expanduser(folder)], check=True)
        docker("stop", self.name, check=False)  # the browser saves its logins
        docker("rm", "-f", self.name, check=False)

    def start(self):
        """Start the container, create it first if necessary."""
        running = docker("container", "inspect", "-f", "{{.State.Running}}", self.name, check=False)
        if running.returncode == 0:
            if running.stdout.strip() != b"true":
                docker("start", self.name)
                docker("exec", self.name, "sh", "-c", f"rm -f {PIDS}-*")  # these numbers mean other programs now
            return
        config = self.store.config
        if docker("network", "inspect", self.name, check=False).returncode:
            docker("network", "create", self.name)  # of its own, away from other containers
        docker("run", "-d", "--init", "--name", self.name, "--hostname", self.name, "--network", self.name,
               "-v", f"{self.name}-home:{HOME}", "-v", f"{self.store.run}:{SOCKET_DIR}:ro",
               "-v", "/etc/localtime:/etc/localtime:ro", *config["docker_args"],
               f"{self.name}-environment" if config["environment"] else "gubschi-bridge")

    def run(self, name, prompt, args, minutes, stopped, tools=False):
        """Run Claude once and return its result. name: of this run, stopped: asked regularly, tools: give it the bridge's tools."""
        self.start()
        servers = {"browser": {"command": "playwright-mcp", "args": ["--cdp-endpoint", "http://127.0.0.1:9222", "--output-dir", "/tmp/browser"]}}
        if tools:
            servers["bridge"] = {"command": "socat", "args": ["STDIO", f"UNIX-CONNECT:{SOCKET_DIR}/socket"]}
        args = ["--mcp-config", json.dumps({"mcpServers": servers}), *args]
        proc = subprocess.Popen(self.command(name, args), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        end, send = time.monotonic() + minutes * 60, prompt
        while True:
            try:
                out, err = proc.communicate(send, timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                send = None
            late = time.monotonic() > end
            if stopped() or late:  # again every time, because it may only just be starting
                self.kill(name)
            if late:
                try:
                    proc.communicate(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise Failed(f"Claude was stopped after {minutes} minutes.", retry=False)
        if stopped():
            raise Stopped
        try:
            result = json.loads(out)
        except ValueError:
            raise Failed((err or out).strip()[-1000:] or f"claude exited with {proc.returncode}") from None
        if result.get("is_error"):
            text = result.get("result") or "\n".join(map(str, result.get("errors") or [])) or result.get("subtype", "unknown error")
            hint = f"\nLog in with: ./gubschi login {self.store.dir.name}" if re.search("log ?in|authenticat|oauth", text, re.I) else ""
            raise Failed(text + hint)
        return result

    def command(self, name, args):
        # Claude waits for its connectors (calendar, mail) before it starts. Otherwise they are often missing in the first seconds
        return ["docker", "exec", "-i", "-e", "MCP_CONNECTION_NONBLOCKING=0", "-e", "MCP_CONNECT_TIMEOUT_MS=15000", "-w", HOME, self.name,
                "sh", "-c", f'echo $$ > {PIDS}-{name}; "$@"; r=$?; rm -f {PIDS}-{name}; exit $r', "sh",
                "claude", "-p", "--output-format", "json", "--dangerously-skip-permissions", *self.store.config["claude_args"], *args]

    def kill(self, name="*"):
        """Stop a run, or all, with the commands it started. Killing `docker exec` alone would leave them running."""
        docker("exec", self.name, "sh", "-c", f"""
            for f in {PIDS}-{name}; do
                p=$(cat $f 2>/dev/null) || continue
                rm -f $f
                kill -TERM -$p 2>/dev/null
                for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 -$p 2>/dev/null || break; sleep 0.3; done
                kill -KILL -$p 2>/dev/null
            done; true""", check=False)

    def put(self, name, data):
        """Save a file in the inbox folder of the container and return its path there."""
        path = f"{HOME}/inbox/{name}"
        docker("exec", "-i", self.name, "sh", "-c", 'mkdir -p "$(dirname "$1")" && cat > "$1"', "sh", path, input=data)
        return path

    def read(self, path):
        data = docker("exec", "-w", HOME, self.name, "head", "-c", str(MAX_FILE + 1), "--", path).stdout
        if len(data) > MAX_FILE:
            raise SandboxError(f"{path} is larger than {MAX_FILE // 1_000_000} MB")
        return os.path.basename(path), data
