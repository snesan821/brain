"""Talk to one MCP entry by hand: python probe.py 'ENTRY JSON' [TOOL 'ARGUMENTS JSON']..., stdio only."""
import json
import os
import subprocess
import sys
import time

entry = json.loads(sys.argv[1])
start = time.time()
server = subprocess.Popen([entry["command"], *entry["args"]], env=dict(os.environ, **entry.get("env", {})), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True)


def send(method, params=None, number=None):
    message = dict(jsonrpc="2.0", method=method, params=params or {})
    if number is not None:
        message["id"] = number
    print(json.dumps(message), file=server.stdin, flush=True)
    while number is not None:
        line = server.stdout.readline()
        if not line:
            sys.exit("server ended")
        reply = json.loads(line)
        if reply.get("id") == number and "method" not in reply:
            return reply.get("result", reply.get("error"))


hello = send("initialize", dict(protocolVersion="2025-06-18", capabilities={}, clientInfo=dict(name="probe", version="1")), 1)
send("notifications/initialized")
print("instructions:", (hello.get("instructions") or "")[:1500])
tools = send("tools/list", number=2)["tools"]
print("tools", [t["name"] for t in tools], len(json.dumps(tools)), "characters", round(time.time() - start, 2), "s to list")
if len(sys.argv) == 2:
    for t in tools:
        print("-", t["name"], "|", t["description"][:700], "|", json.dumps(t["inputSchema"])[:500])
for i, (name, arguments) in enumerate(zip(sys.argv[2::2], sys.argv[3::2]), 3):
    start = time.time()
    result = send("tools/call", dict(name=name, arguments=json.loads(arguments)), i)
    text = "\n".join(c.get("text", "") for c in result.get("content", [])) or json.dumps(result)
    print("==", name, round(time.time() - start, 2), "s", len(text), "characters\n" + text[:3000])
server.stdin.close()
try:
    server.wait(10)
except subprocess.TimeoutExpired:
    server.kill()
