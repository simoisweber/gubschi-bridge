#!/usr/bin/python3
"""Stand-in for Claude. "RUN command" runs a shell command, "CALL json" uses the bridge's tool send."""
import json
import subprocess
import sys

args, prompt = sys.argv[1:], sys.stdin.read()
session = args[args.index("--resume") + 1] if "--resume" in args else None


def act(message):
    text = message["content"]
    if message["source"] == "agent":  # pass the result on
        text = "CALL " + json.dumps({"to": "telegram", "text": f"{message['sender'].split(',')[0]} says {text}"})
    if text.startswith("RUN "):
        r = subprocess.run(text[4:], shell=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return f"exit {r.returncode}: {r.stdout}"
    if text.startswith("CALL "):
        server = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["bridge"]
        p = subprocess.Popen([server["command"], *server["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "send", "arguments": json.loads(text[5:])}}) + "\n")
        p.stdin.flush()
        answer = json.loads(p.stdout.readline())["result"]["content"][0]["text"]
        p.kill()
        return "tool: " + answer
    return f"[{'resumed' if session else 'fresh'}] {message['source']}: {text} {message.get('files', '')}"


# The main Claude gets a list of messages, a helper gets plain text
messages = json.loads(prompt) if '"bridge"' in args[args.index("--mcp-config") + 1] else [{"source": "task", "content": prompt}]
print(json.dumps({"is_error": False, "result": "\n".join(map(act, messages)), "session_id": session or "s1"}))
