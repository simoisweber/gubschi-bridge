"""The isolated environment: a Docker container that keeps running, with a home folder that survives rebuilds.

Files go in and out through `docker exec`, never through a folder of the computer. A link that Claude makes
in the container can therefore never lead the manager to a file outside.
"""
import json
import os
import subprocess
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent / "container"
HOME = "/home/claude"
PID = "/tmp/claude-manager.pid"
SOCKET_DIR = "/run/claude-manager"
MAX_FILE = 50_000_000  # Telegram's limit for bots


class SandboxError(Exception):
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
        for tag, folder in (("claude-manager", BASE), (f"{self.name}-environment", config["environment"])):
            if folder:
                subprocess.run(["docker", "build", "-t", tag, "--build-arg", f"UID={os.getuid()}",
                                os.path.expanduser(folder)], check=True)
        docker("rm", "-f", self.name, check=False)

    def start(self):
        """Start the container, create it first if necessary."""
        if docker("container", "inspect", self.name, check=False).returncode == 0:
            docker("start", self.name)
            return
        config = self.store.config
        if docker("network", "inspect", self.name, check=False).returncode:
            docker("network", "create", self.name)  # of its own, away from other containers
        docker("run", "-d", "--init", "--name", self.name, "--hostname", self.name, "--network", self.name,
               "-v", f"{self.name}-home:{HOME}", "-v", f"{self.store.run}:{SOCKET_DIR}:ro",
               "-v", "/etc/localtime:/etc/localtime:ro", *config["docker_args"],
               f"{self.name}-environment" if config["environment"] else "claude-manager")

    def claude(self, *args):
        """Start Claude in the container. Returns the process; its input is the prompt."""
        tools = {"mcpServers": {"manager": {"command": "socat", "args": ["STDIO", f"UNIX-CONNECT:{SOCKET_DIR}/socket"]}}}
        return subprocess.Popen(
            ["docker", "exec", "-i", "-w", HOME, self.name, "sh", "-c", f'echo $$ > {PID}; exec "$@"', "sh",
             "claude", "-p", "--output-format", "json", "--dangerously-skip-permissions",
             "--mcp-config", json.dumps(tools), *self.store.config["claude_args"], *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def kill(self):
        """Stop the running Claude and the commands it started. Killing `docker exec` alone would leave them running."""
        docker("exec", self.name, "sh", "-c", f"""
            p=$(cat {PID} 2>/dev/null) || exit 0
            rm -f {PID}
            kill -TERM $p 2>/dev/null
            for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 $p 2>/dev/null || break; sleep 0.3; done
            kill -KILL -$p 2>/dev/null; true""", check=False)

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
