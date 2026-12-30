#!/usr/bin/python3
"""Stand-in for Claude. "RUN command" runs a shell command, "CALL json" uses the manager's tool send."""
import json
import subprocess
import sys

args, message = sys.argv[1:], json.loads(sys.stdin.read())
session = args[args.index("--resume") + 1] if "--resume" in args else None
text = message["content"]
if text.startswith("RUN "):
    r = subprocess.run(text[4:], shell=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    answer = f"exit {r.returncode}: {r.stdout}"
elif text.startswith("CALL "):
    server = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["manager"]
    p = subprocess.Popen([server["command"], *server["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "send", "arguments": json.loads(text[5:])}}) + "\n")
    p.stdin.flush()
    answer = "tool: " + json.loads(p.stdout.readline())["result"]["content"][0]["text"]
    p.kill()
else:
    answer = f"[{'resumed' if session else 'fresh'}] {message['source']}: {text} {message.get('files', '')}"
print(json.dumps({"is_error": False, "result": answer, "session_id": session or "s1"}))
