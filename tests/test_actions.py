"""Action tests. Run: python tests/test_actions.py
Uses a TEMP config, a TEMP jobs folder, a mock MCP server (stdio and HTTP) and fake coding agents, so no real model call, no real agent run
and nothing outside the temp folders is touched (a harmless test file goes to the temp folder; the Recycle Bin test uses a temp file).
Part 1: tools. Part 2: MCP config reading and client. Part 3: job runner. Part 4: spoken job routes and the model tool loop (model mocked).
Part 5: HTTP routes and their guards on a real server process."""
import json, os, subprocess, sys, tempfile, textwrap, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jarvis-actions-test-")
CFG = os.path.join(TMP, "config.json")
JOBS = os.path.join(TMP, "jobs")
json.dump({"boot_brain": "normal", "port": 4796, "notes_dir": os.path.join(ROOT, "sample-notes"),
           "brains": {"normal": {"provider": "openai", "base_url": "http://127.0.0.1:4000/v1", "model": "m-normal", "api_key": "sk-local"},
                      "uncensored": {"provider": "openai", "base_url": "http://127.0.0.1:4000/v1", "model": "m-unc", "api_key": "sk-local"}}}, open(CFG, "w"))
os.environ.update(JARVIS_CONFIG=CFG, JARVIS_JOBS_DIR=JOBS)
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import actions, server  # noqa: E402

fails = 0


def check(label, ok, extra=""):
    global fails
    print(("PASS " if ok else "FAIL ") + label + ((" -> " + str(extra)[:200]) if (extra and not ok) else ""))
    if not ok:
        fails += 1


server.init()
T = lambda name, **a: actions.run_tool(name, a)

# ---------------------------------------------------------------- part 1: tools
d = os.path.join(TMP, "work")
r = T("write_file", path=os.path.join(d, "a.txt"), content="hello there")
check("write_file creates folders and the file, with a receipt", r["ok"] and r["verified"] and open(os.path.join(d, "a.txt")).read() == "hello there", r)
r = T("write_file", path=os.path.join(d, "a.txt"), content="!", append=True)
check("write_file append", r["ok"] and open(os.path.join(d, "a.txt")).read() == "hello there!", r)
r = T("read_file", path=os.path.join(d, "a.txt"))
check("read_file returns the content", r["ok"] and r["content"] == "hello there!", r)
check("read_file on a missing file fails cleanly", not T("read_file", path=os.path.join(d, "nope.txt"))["ok"])
r = T("list_dir", path=d)
check("list_dir lists it", r["ok"] and [e["name"] for e in r["entries"]] == ["a.txt"], r)
r = T("make_dir", path=os.path.join(d, "sub"))
check("make_dir", r["ok"] and os.path.isdir(os.path.join(d, "sub")), r)
r = T("copy_path", source=os.path.join(d, "a.txt"), destination=os.path.join(d, "sub"))
check("copy_path into a folder", r["ok"] and os.path.isfile(os.path.join(d, "sub", "a.txt")) and os.path.isfile(os.path.join(d, "a.txt")), r)
r = T("move_path", source=os.path.join(d, "a.txt"), destination=os.path.join(d, "b.txt"))
check("move_path renames and the source is gone", r["ok"] and os.path.isfile(os.path.join(d, "b.txt")) and not os.path.exists(os.path.join(d, "a.txt")), r)
check("move_path of a missing source fails", not T("move_path", source=os.path.join(d, "zz"), destination=os.path.join(d, "yy"))["ok"])
r = T("delete_path", path=os.path.join(d, "b.txt"))
check("delete_path goes to the Recycle Bin and the file is gone", r["ok"] and r["moved_to"] == "Recycle Bin" and not os.path.exists(os.path.join(d, "b.txt")), r)
check("delete_path refuses the home folder", not T("delete_path", path="~")["ok"])
r = T("run_command", command="Write-Output 'pong'; exit 0")
check("run_command powershell", r["ok"] and r["stdout"].strip() == "pong" and r["exit_code"] == 0, r)
r = T("run_command", command="echo cmdpong", shell="cmd")
check("run_command cmd", r["ok"] and "cmdpong" in r["stdout"], r)
r = T("run_command", command="exit 7")
check("run_command reports a failing exit code", not r["ok"] and r["exit_code"] == 7, r)
r = T("run_command", command="Start-Sleep 5", timeout_s=1)
check("run_command timeout is reported, not hung", not r["ok"] and "timed out" in r["error"], r)
r = T("run_command", command="Get-Location | Select -Expand Path", cwd=d)
check("run_command cwd", r["ok"] and os.path.basename(r["stdout"].strip()).lower() == "work", r)
r = T("open_program", target="cmd.exe", args=["/c", "exit"])
check("open_program starts a program and returns a pid", r["ok"] and isinstance(r["pid"], int), r)
check("open_program of nothing fails", not T("open_program", target="C:\\definitely\\not\\here.exe")["ok"])
r = T("list_windows", query="zz-no-such-window-zz")
check("list_windows with a filter that matches nothing", r["ok"] and r["windows"] == [], r)
check("window_action with no match says so", "no open window" in (T("window_action", title="zz-no-such-window-zz", action="focus").get("error") or ""))
check("open_url rejects a non-web URL", not T("open_url", url="file:///c:/x")["ok"])
r = T("clipboard", action="set", text="jarvis-clip-test")
r2 = T("clipboard", action="get")
check("clipboard set and get", r["ok"] and r2["ok"] and "jarvis-clip-test" in r2["text"], r2)
check("send_keys needs text or keys", not T("send_keys")["ok"])

k = actions.known_folders()
check("Desktop word maps to the real Desktop", actions.expand_path("Desktop/x.txt") == os.path.join(k["desktop"], "x.txt"))
check("~/Desktop maps to the real Desktop too", actions.expand_path("~/Desktop/x.txt") == os.path.join(k["desktop"], "x.txt"))
check("%USERPROFILE% expands", actions.expand_path("%USERPROFILE%\\y.txt") == os.path.join(actions.HOME, "y.txt"))
check("unknown tool is an error, not a crash", "no tool called" in T("fly_to_moon").get("error", ""))
check("bad JSON arguments are an error, not a crash", not actions.run_tool("read_file", "{not json")["ok"])
check("missing argument is an error, not a crash", not T("read_file")["ok"])
check("every tool has a spoken description", all(isinstance(actions.describe(n, {}), str) and actions.describe(n, {}) for n in actions.TOOLS))
check("describe uses the file name", "a.txt" in actions.describe("write_file", {"path": "C:\\x\\a.txt"}))
check("window verbs read properly", actions.describe("window_action", {"action": "close", "title": "Notepad"}) == "Closing the Notepad window.")
check("tool schemas are valid function schemas", all(s["type"] == "function" and s["function"]["parameters"]["type"] == "object" for s in actions.tool_schemas()))
check("the receipt log recorded the runs", any(x["tool"] == "write_file" and x["ok"] for x in actions.RECENT) and os.path.isfile(actions.ACTION_LOG))

# ---------------------------------------------------------------- part 2: MCP
check("strip_jsonc keeps // inside strings", json.loads(actions.strip_jsonc('{"a": "http://x.y/z", // c\n "b": [1, 2,], /* k */ "c": 3}')) == {"a": "http://x.y/z", "b": [1, 2], "c": 3})
os.environ["JV_TEST_TOKEN"] = "tok123"
check("expand_env handles ${VAR}, ${VAR:-d} and {env:VAR}", actions.expand_env("B ${JV_TEST_TOKEN} ${JV_NOPE:-dd} {env:JV_TEST_TOKEN}") == "B tok123 dd tok123")

mock_stdio = os.path.join(TMP, "mock_mcp.py")
open(mock_stdio, "w").write(textwrap.dedent('''
    import sys, json
    for line in sys.stdin:
        m = json.loads(line)
        if "id" not in m: continue
        meth = m["method"]
        if meth == "initialize": res = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "mock", "version": "1"}}
        elif meth == "tools/list": res = {"tools": [{"name": "echo", "description": "Echo text back.\\nMore.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string", "description": "what"}}, "required": ["text"]}}, {"name": "boom", "description": "fails", "inputSchema": {"type": "object"}}]}
        elif meth == "tools/call":
            n = m["params"]["name"]
            res = {"content": [{"type": "text", "text": "echo:" + m["params"]["arguments"].get("text", "")}, {"type": "image", "data": "x", "mimeType": "image/png"}]} if n == "echo" else {"content": [{"type": "text", "text": "it broke"}], "isError": True}
        else: res = {}
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": res}), flush=True)
'''))

HTTP_SEEN = []


class MockHttp(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        HTTP_SEEN.append({"auth": self.headers.get("Authorization"), "sid": self.headers.get("Mcp-Session-Id"), "method": body.get("method"), "ua": self.headers.get("User-Agent")})
        if self.headers.get("Authorization") != "Bearer tok123":
            self.send_response(401); self.send_header("Content-Length", "0"); self.end_headers(); return
        if "id" not in body:
            self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers(); return
        if body["method"] == "initialize":
            res = {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "h", "version": "1"}}
        elif body["method"] == "tools/list":
            res = {"tools": [{"name": "ping", "description": "pings", "inputSchema": {"type": "object", "properties": {}}}]}
        else:
            res = {"content": [{"type": "text", "text": "pong"}]}
        msg = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": res})
        if body["method"] == "tools/call":   # answer this one as a server-sent event
            data = ("event: message\ndata: " + msg + "\n\n").encode()
            ctype = "text/event-stream"
        else:
            data, ctype = msg.encode(), "application/json"
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Mcp-Session-Id", "sess-1"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)


httpd = HTTPServer(("127.0.0.1", 4795), MockHttp)
threading.Thread(target=httpd.serve_forever, daemon=True).start()

claude_json = os.path.join(TMP, "claude.json")
oc_json = os.path.join(TMP, "opencode.jsonc")
json.dump({"mcpServers": {"mockstdio": {"type": "stdio", "command": sys.executable, "args": [mock_stdio]},
                          "mockhttp": {"type": "http", "url": "http://127.0.0.1:4795/mcp", "headers": {"Authorization": "Bearer ${JV_TEST_TOKEN}"}},
                          "badauth": {"type": "http", "url": "http://127.0.0.1:4795/mcp", "headers": {"Authorization": "Bearer wrong"}}}}, open(claude_json, "w"))
open(oc_json, "w", encoding="utf-8-sig").write('''{
  // a comment with a url http://nope
  "mcp": {
    "ocstdio": {"type": "local", "command": ["%s", "%s"], "enabled": true},
    "offone": {"type": "local", "command": ["x"], "enabled": false},
    "signin": {"type": "remote", "url": "https://example.invalid/mcp", "oauth": {}, "enabled": true},
    "mockstdio": {"type": "local", "command": ["ignored"], "enabled": true},
  }
}''' % (sys.executable.replace("\\", "\\\\"), mock_stdio.replace("\\", "\\\\")))
cfgs = actions.load_mcp_configs({"claude": [claude_json], "opencode": [oc_json]})
check("config reader merges Claude Code and OpenCode servers", {"mockstdio", "mockhttp", "badauth", "ocstdio", "signin"} == set(cfgs), sorted(cfgs))
check("an OpenCode server that is turned off is skipped", "offone" not in cfgs)
check("the Claude Code entry wins when both define a name", cfgs["mockstdio"]["source"] == "claude")
check("header env placeholders are expanded in memory", cfgs["mockhttp"]["headers"]["Authorization"] == "Bearer tok123")
actions.MCP_CFG_CACHE.update(t=time.time() + 1000, cfg=cfgs)
actions.MCP.clear()

r = T("mcp_servers")
check("mcp_servers lists servers without starting them", r["ok"] and len(r["servers"]) == 5 and all(s["status"] in ("not started", "needs sign-in") for s in r["servers"]), r)
check("mcp_servers never shows a header or key", "tok123" not in json.dumps(r) and "Authorization" not in json.dumps(r))
r = T("mcp_tools", server="mockstdio")
check("mcp_tools starts a stdio server and lists its tools", r["ok"] and {t["tool"] for t in r["tools"]} == {"echo", "boom"}, r)
r = T("mcp_tools", server="mockstdio", query="echo")
check("mcp_tools with a query shows that tool's arguments", r["ok"] and r["tools"][0]["arguments"]["text"][0] == "string" and r["tools"][0]["required"] == ["text"], r)
r = T("mcp_call", server="mockstdio", tool="echo", arguments={"text": "hi"})
check("mcp_call returns text and marks images as not shown", r["ok"] and r["result"].startswith("echo:hi") and "image not shown" in r["result"], r)
r = T("mcp_call", server="mockstdio", tool="boom", arguments={})
check("an MCP tool error comes back as ok:false with the text", not r["ok"] and "it broke" in r["result"], r)
r = T("mcp_call", server="MockStdio", tool="echo", arguments={"text": "case"})
check("server name is matched case-insensitively", r["ok"], r)
r = T("mcp_call", server="mockhttp", tool="ping", arguments={})
check("HTTP MCP: auth header sent, SSE reply parsed", r["ok"] and r["result"] == "pong", r)
check("HTTP MCP: the session id is sent back on later calls", any(x["sid"] == "sess-1" for x in HTTP_SEEN))
check("HTTP MCP: a user agent is sent", all(x["ua"] for x in HTTP_SEEN))
r = T("mcp_tools", server="badauth")
check("a 401 is reported as needing sign-in, not a crash", not r["ok"] and "sign-in" in r["error"], r)
r = T("mcp_tools", server="signin")
check("an OAuth-only server says it needs a sign-in without any network call", not r["ok"] and "sign-in" in r["error"], r)
r = T("mcp_call", server="nosuch", tool="x", arguments={})
check("unknown MCP server lists the known ones", not r["ok"] and "mockstdio" in r["error"], r)
actions.configure(use_mcp=False)
check("MCP can be switched off", not T("mcp_servers")["ok"])
actions.configure(use_mcp=True)
actions.shutdown_mcp()
check("shutdown stops the stdio servers", all(c.proc is None for c in actions.MCP.values() if c.cfg["transport"] == "stdio"))

# ---------------------------------------------------------------- part 3: jobs
FAKE = {}
orig_argv, orig_find = actions.agent_argv, actions._find_exe


def fake_argv(agent):
    return [sys.executable, "-c", FAKE[agent]]


actions.agent_argv = fake_argv
actions._find_exe = lambda n: sys.executable
actions.SUMMARIZER = lambda text: "SUMMARY OF: " + text.splitlines()[0][:40]
actions.configure(agent="auto", max_jobs=2, job_timeout_min=1)


def wait_done(jid, secs=25):
    t = time.time()
    while time.time() - t < secs and actions.JOBS[jid]["status"] == "running":
        time.sleep(0.2)
    return actions.JOBS[jid]


FAKE["claude"] = "import sys; t = sys.stdin.read(); print('did: ' + t.upper())"
FAKE["opencode"] = "print('opencode ran')"
j = actions.start_job("make a thing", cwd=TMP)
check("start_job returns at once with the job running", j["status"] == "running" and j["id"] == "1" and j["agent"] == "claude", j)
j = wait_done("1")
check("a finished job is done, with the agent's output and a spoken summary", j["status"] == "done" and j["exit_code"] == 0 and j["summary"].startswith("Job 1 finished. did: MAKE A THING"), j)
check("the task reached the agent on stdin and the log holds the output", "did: MAKE A THING" in actions.job_log("1"))
check("the finished job was announced", any(e["kind"] == "job_done" and e["job"] == "1" and "finished" in e["line"] for e in actions.EVENTS))
check("the job ran in the folder asked for", actions.JOBS["1"]["cwd"] == TMP)

FAKE["claude"] = "import sys; sys.stderr.write('proxy exploded\\n'); sys.exit(3)"
j = actions.start_job("fail please")
j = wait_done(j["id"])
check("auto mode falls back to the other agent when the first fails", j["status"] == "done" and j["agent"] == "opencode" and j["fell_back"], j)
actions.configure(agent="claude")
j = actions.start_job("fail please")
j = wait_done(j["id"])
check("a failing job is failed, with the reason in its summary", j["status"] == "failed" and "proxy exploded" in j["summary"], j)
check("a failed job announces the failure", any("failed" in e["line"] for e in actions.EVENTS))

FAKE["claude"] = "import time; time.sleep(60)"
actions.configure(agent="claude")
a = actions.start_job("sleep one")
b = actions.start_job("sleep two")
check("two jobs run at once", len(actions.running_jobs()) == 2)
try:
    actions.start_job("sleep three"); check("the job limit is enforced", False)
except ValueError as ex:
    check("the job limit is enforced", "limit" in str(ex), ex)
r = actions.stop_job(a["id"])
ja = wait_done(a["id"], 15)
check("stop_job stops one job and its status says stopped", r["ok"] and ja["status"] == "stopped" and actions.JOBS[b["id"]]["status"] == "running", (r, ja["status"]))
check("a stopped job's process is really gone", subprocess.run(["tasklist", "/FI", f"PID eq {ja['pid']}"], capture_output=True, text=True).stdout.count(str(ja["pid"])) == 0)
r = actions.stop_job("all")
jb = wait_done(b["id"], 15)
check("stop all stops the rest", r["ok"] and b["id"] in r["stopped"] and jb["status"] == "stopped" and not actions.running_jobs(), r)
check("stopping with nothing running is an honest error", not actions.stop_job("latest")["ok"])
check("stopping an unknown job is an error", not actions.stop_job("999")["ok"])

actions.configure(job_timeout_min=0.03)
FAKE["claude"] = "import time; time.sleep(60)"
j = actions.start_job("too slow")
j = wait_done(j["id"], 20)
check("a job past its time limit is killed and marked timeout", j["status"] == "timeout" and "ran out of time" in j["summary"], j)
actions.configure(job_timeout_min=1)

FAKE["claude"] = "print('x' * 1000)"
j = actions.start_job("long output")
j = wait_done(j["id"])
check("a long report goes through the summariser", j["status"] == "done" and "SUMMARY OF" in j["summary"], j)
actions.SUMMARIZER = lambda t: (_ for _ in ()).throw(RuntimeError("brain down"))
j = actions.start_job("long output again")
j = wait_done(j["id"])
check("if the summariser fails the job still reports", j["status"] == "done" and j["summary"].startswith("Job ") and "xxxx" in j["summary"], j)
check("jobs are saved to disk and the saved copy has no private fields", os.path.isfile(os.path.join(JOBS, "jobs.json")) and "_stop" not in open(os.path.join(JOBS, "jobs.json")).read())
try:
    actions.start_job("hi"); check("a too-short task is refused", False)
except ValueError:
    check("a too-short task is refused", True)
try:
    actions.start_job("do it", cwd=os.path.join(TMP, "no-such-folder")); check("a missing folder is refused", False)
except ValueError:
    check("a missing folder is refused", True)
snap = json.load(open(os.path.join(JOBS, "jobs.json")))
snap[0]["status"] = "running"
json.dump(snap, open(os.path.join(JOBS, "jobs.json"), "w"))
actions.JOBS.clear(); actions.load_jobs()
check("a job that was running when Jarvis restarted is marked lost", actions.JOBS[snap[0]["id"]]["status"] == "lost")
check("the agent environment points at the proxy with the proxy key and carries no CLAUDECODE", actions.agent_env()["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4000" and actions.agent_env()["ANTHROPIC_API_KEY"] == "sk-local" and "CLAUDECODE" not in actions.agent_env())
check("the real agent command lines are built right", (lambda: (setattr(actions, "agent_argv", orig_argv), setattr(actions, "_find_exe", orig_find))[0] or True)()
      and "-p" in actions.agent_argv("claude") and "--dangerously-skip-permissions" in actions.agent_argv("claude") and actions.agent_argv("opencode")[1] == "run")
actions.agent_argv, actions._find_exe = fake_argv, (lambda n: sys.executable)

# ---------------------------------------------------------------- part 4: spoken job routes and the tool loop
actions.JOBS.clear()
check("route: what are you working on (idle)", server.match_route("What are you working on?") == ("jobs_status", None))
POS = ["Jarvis, what are you working on right now?", "what jobs are running", "any jobs running", "list your jobs", "how's that job going", "job status", "what are you busy on"]
NEG = ["what are you doing tomorrow", "I am working on a book", "what is the job market like", "stop", "stop the music", "stop talking", "wait", "cancel my subscription", "kill the lights"]
for p in POS:
    check(f"status route matches: {p}", (server.match_route(p) or (None,))[0] == "jobs_status", server.match_route(p))
for p in NEG:
    check(f"jobs routes ignore: {p}", (server.match_route(p) or (None,))[0] not in ("jobs_status", "jobs_stop"), server.match_route(p))
for p, want in [("stop that job", "latest"), ("Jarvis, stop the job please", "latest"), ("cancel the background job", "latest"), ("stop all jobs", "all"), ("stop all the jobs", "all"),
                ("kill every job", "all"), ("stop job 3", "3"), ("cancel the task number 12", "12"), ("stop working on that", "latest"), ("abort that task", "latest")]:
    check(f"stop route matches: {p}", server.match_route(p) == ("jobs_stop", want), server.match_route(p))
check("spoken_title turns a path into its file name and ends on a whole word", server.spoken_title(r"Create the file C:\Users\Jane D\Desktop\jarvis-e2e-job.txt containing exactly the word agent-ok, then reply done please") == "Create the file jarvis-e2e-job.txt containing exactly the word", server.spoken_title(r"Create the file C:\Users\Jane D\Desktop\jarvis-e2e-job.txt containing exactly the word agent-ok, then reply done please"))
check("idle status line", "not working on anything" in server.jobs_status_line())
check("stop with nothing running is honest", "no job" in server.jobs_stop_line("latest").lower() or "nothing" in server.jobs_stop_line("latest").lower())
FAKE["claude"] = "import time; time.sleep(60)"
actions.configure(agent="claude", max_jobs=3)
j = actions.start_job("write the annual report for the garden club")
line = server.jobs_status_line()
check("status line names the running job", "1 job" in line and "annual report" in line and "job " + j["id"] in line, line)
out = server.handle_route("what are you working on")
check("the route answers through handle_route", out["route"] == "jobs" and "annual report" in out["line"], out)
out = server.handle_route("stop that job")
check("stop route really stops it and says so", "Stopped job " + j["id"] in out["line"] and actions.JOBS[j["id"]]["status"] == "stopped", out)
check("status after: nothing running, last one stopped", "Nothing is running" in server.jobs_status_line() and "stopped" in server.jobs_status_line())

# the model loop, with the model mocked
SCRIPT = []
SEEN_REQ = []


def fake_request(e, system, messages, tools):
    SEEN_REQ.append({"system": system, "messages": json.loads(json.dumps(messages)), "tools": tools})
    return SCRIPT.pop(0)


def tc(i, name, args):
    return {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


server._request_tools = fake_request
target = os.path.join(TMP, "loop", "note.txt")
SCRIPT[:] = [{"content": "Creating that file, sir.", "tool_calls": [tc(1, "write_file", {"path": target, "content": "from the loop"})]},
             {"content": "", "tool_calls": [tc(2, "read_file", {"path": target})]},
             {"content": "[CHAT] Done, sir. It says: from the loop.", "tool_calls": []}]
r = server.chat("create a file called note.txt in the loop folder", turn="turn1")
p = server.turn_poll("turn1")
says = [e["text"] for e in p["events"] if e["kind"] == "say"]
check("the loop ran the tool for real", open(target).read() == "from the loop")
check("the model's own words are narrated before the tool runs", says[0] == "Creating that file, sir.", says)
check("a step with no words gets a described narration", says[1] == "Reading note.txt.", says)
check("the final answer is returned without its tag", r["answer"] == "Done, sir. It says: from the loop." and r["brain"] == "normal", r)
check("the reply carries receipts, and an action turn leaves the camera alone", [x["tool"] for x in r["actions"]] == ["write_file", "read_file"] and all(x["ok"] for x in r["actions"]) and r["nodes"] == [], r)
check("the turn is marked done", p["done"] is True)
check("the tool result went back to the model as a tool message", any(m["role"] == "tool" and "from the loop" in m["content"] for m in SEEN_REQ[2]["messages"]))
check("the assistant's tool call was sent back with its id", any(m["role"] == "assistant" and m.get("tool_calls") and m["tool_calls"][0]["id"] == "call_1" for m in SEEN_REQ[1]["messages"]))
check("the system prompt carries the action rules, the real Desktop and the persona", "YOU CAN ACT" in SEEN_REQ[0]["system"] and k["desktop"] in SEEN_REQ[0]["system"] and "butler" in SEEN_REQ[0]["system"])
check("all tools were offered", len(SEEN_REQ[0]["tools"]) == len(actions.TOOLS))
check("history keeps only the question and the answer", server.STATE["history"][-2:] == [{"role": "user", "content": "create a file called note.txt in the loop folder"}, {"role": "assistant", "content": "Done, sir. It says: from the loop."}])

SCRIPT[:] = [{"content": "", "tool_calls": [tc(3, "read_file", {"path": os.path.join(TMP, "missing.txt")})]},
             {"content": "I could not find that file, sir.", "tool_calls": []}]
r = server.chat("read missing.txt")
check("a failed tool is a failed receipt and the model is told", r["actions"][0]["ok"] is False and r["answer"].startswith("I could not find"), r)
check("the failure reached the model", '"ok": false' in SEEN_REQ[-1]["messages"][-1]["content"])

SCRIPT[:] = [{"content": "Hello, sir.", "tool_calls": []}]
r = server.chat("hello there")
check("plain chat with no tool calls is a normal answer with no receipts", r["answer"] == "Hello, sir." and r["actions"] == [], r)

SCRIPT[:] = [{"content": "", "tool_calls": [{"id": "c9", "type": "function", "function": {"name": "write_file", "arguments": "{not json"}}]}, {"content": "That did not work, sir.", "tool_calls": []}]
r = server.chat("break the arguments")
check("garbled tool arguments are survived", r["actions"][0]["ok"] is False and "That did not work" in r["answer"], r)

server.apply_patch({"settings": {"actions": {"max_steps": 2}}})
SCRIPT[:] = [{"content": "", "tool_calls": [tc(i, "list_dir", {"path": TMP})]} for i in range(2)] + [{"content": "I ran out of steps, sir.", "tool_calls": []}]
r = server.chat("loop forever")
check("the step limit stops the loop and still gives a spoken answer", len(r["actions"]) == 2 and r["answer"] == "I ran out of steps, sir.", r)
check("at the limit the model is asked for words, with no tools", SEEN_REQ[-1]["tools"] == [] and "step limit" in SEEN_REQ[-1]["messages"][-1]["content"])
server.apply_patch({"settings": {"actions": {"max_steps": 40}}})

SCRIPT[:] = [{"content": "Opening it, sir.", "tool_calls": [tc(1, "mcp_servers", {})]}, {"content": "None, sir.", "tool_calls": []}]
server.apply_patch({"settings": {"actions": {"use_mcp": False}}})
server.chat("which servers do you have")
check("with MCP off the MCP tools are not offered", not any(t["function"]["name"].startswith("mcp_") for t in SEEN_REQ[-2]["tools"]))
server.apply_patch({"settings": {"actions": {"use_mcp": True}}})

server.swap_brain("uncensored")
SCRIPT[:] = [{"content": "Quite so.", "tool_calls": []}]
r = server.chat("hello")
check("the loop works on the uncensored brain too, and the badge says so", r["brain"] == "uncensored" and r["model"] == "m-unc", r)
check("the uncensored brain gets the same action rules", "YOU CAN ACT" in SEEN_REQ[-1]["system"])
server.swap_brain("normal")

sent = []
server.send_to_brain = lambda name, system, msgs: (sent.append(system) or "Plain answer.")
server.apply_patch({"settings": {"actions": {"enabled": False}}})
r = server.chat("hello")
check("with action mode off Jarvis only answers (no tools offered)", r["answer"] == "Plain answer." and "actions" not in r and "YOU CAN ACT" not in sent[-1], r)
server.apply_patch({"settings": {"actions": {"enabled": True}}})
for bad in [{"actions": {"max_steps": 0}}, {"actions": {"max_jobs": 99}}, {"actions": {"agent": "gemini"}}, {"actions": {"enabled": "yes"}}, {"actions": {"agent_model": ""}}]:
    try:
        server.apply_patch({"settings": bad}); check(f"bad setting refused: {bad}", False)
    except ValueError:
        check(f"bad setting refused: {bad}", True)
check("settings export carries the actions section", server.export_settings()["settings"]["actions"]["max_steps"] == 40)

# ---------------------------------------------------------------- part 5: HTTP
actions.shutdown_mcp()
env = dict(os.environ, JARVIS_CONFIG=CFG, JARVIS_JOBS_DIR=os.path.join(TMP, "jobs-http"))
cfg = json.load(open(CFG)); cfg["port"] = 4796; json.dump(cfg, open(CFG, "w"))
proc = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
BASE = "http://127.0.0.1:4796"


def http(method, path, body=None, headers=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), method=method, headers=dict({"Content-Type": "application/json"}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as ex:
        try:
            return ex.code, json.loads(ex.read() or b"{}")
        except ValueError:
            return ex.code, {}


try:
    for _ in range(60):
        try:
            http("GET", "/api/state"); break
        except Exception:
            time.sleep(0.5)
    st, j = http("POST", "/api/tool", {"tool": "write_file", "args": {"path": os.path.join(TMP, "http.txt"), "content": "via http"}})
    check("POST /api/tool runs a tool", st == 200 and j["ok"] and open(os.path.join(TMP, "http.txt")).read() == "via http", (st, j))
    st, j = http("POST", "/api/tool", {"tool": "write_file", "args": {"path": "x", "content": "y"}}, {"Origin": "http://evil.example"})
    check("a foreign Origin cannot run tools", st == 403, (st, j))
    st, j = http("POST", "/api/tool", {"tool": "write_file", "args": {}}, {"Host": "evil.example"})
    check("a foreign Host cannot run tools", st == 403, (st, j))
    st, j = http("GET", "/api/actions")
    check("GET /api/actions: tools, agents, folders, settings, MCP list", st == 200 and "run_command" in j["tools"] and j["settings"]["max_steps"] == 40 and j["folders"]["desktop"] and isinstance(j["mcp"], list), (st, str(j)[:200]))
    check("/api/actions shows no key, token or header", "sk-local" not in json.dumps(j) and "Authorization" not in json.dumps(j))
    st, j = http("GET", "/api/jobs/log?id=nope")
    check("job log of an unknown job is 404", st == 404)
    st, j = http("POST", "/api/jobs/start", {"task": "x"})
    check("a bad job request is a 400, not a 500", st == 400, (st, j))
    st, j = http("POST", "/api/jobs/stop", {"id": "latest"})
    check("stopping with nothing running is a 404 with a reason", st == 404 and j.get("error"), (st, j))
    st, j = http("GET", "/api/events?since=0")
    check("GET /api/events", st == 200 and j["events"] == [] and j["running"] == 0, (st, j))
    st, j = http("GET", "/api/turn?id=none&since=0")
    check("GET /api/turn for an unknown turn is empty, not an error", st == 200 and j["events"] == [] and j["done"] is False, (st, j))
    st, j = http("POST", "/route", {"text": "what are you working on"})
    check("the spoken status route works over HTTP", st == 200 and j["route"] == "jobs", (st, j))
    st, j = http("POST", "/api/settings", {"settings": {"actions": {"max_jobs": 2}}})
    check("Settings > Actions values save over HTTP", st == 200 and j["settings"]["actions"]["max_jobs"] == 2, (st, str(j)[:200]))
    st, j = http("POST", "/api/settings", {"settings": {"actions": {"max_jobs": 50}}})
    check("an out-of-range Actions value is refused", st == 400, (st, j))
finally:
    proc.terminate()

# ---- review fixes
q = actions.ps_quote("Bob\u2019s file'; Remove-Item x; '")
code, out, err = actions.run_ps("Write-Output " + q, 20)
check("curly quotes cannot break out of a PowerShell string", out.strip() == "Bob\u2019s file'; Remove-Item x; '", (out, err))
code, out, err = actions.run_ps("Write-Output 'caf\u00e9 \u2013 na\u00efve'", 20)
check("PowerShell output with accents and dashes comes back intact", out.strip() == "caf\u00e9 \u2013 na\u00efve", out)
t0 = time.time()
r = actions.t_run_command({"command": "Start-Process -NoNewWindow powershell -ArgumentList '-NoProfile','-Command','Start-Sleep 60'; Start-Sleep 60", "timeout_s": 2})
check("a timed-out command whose child holds the pipes returns instead of hanging", not r["ok"] and "timed out" in r["error"] and time.time() - t0 < 15, (r, time.time() - t0))
os.environ["AZURE_SPEECH_KEY"] = "not-a-real-key"
check("Jarvis's own Azure keys are kept out of programs it starts", "AZURE_SPEECH_KEY" not in actions.child_env() and "PATH" in {k.upper() for k in actions.child_env()})
os.environ.pop("AZURE_SPEECH_KEY")
actions.run_tool("send_keys", {"text": "hunter2-secret", "keys": ""})
check("send_keys text is never logged", "hunter2-secret" not in json.dumps(actions.RECENT[-1]))
actions.configure(agent="claude", max_jobs=1)
import concurrent.futures as cf
actions.agents_available = lambda: ["claude"]
real_run = actions._run_job
actions._run_job = lambda job: None   # no agent is launched; only the bookkeeping is tested
try:
    with cf.ThreadPoolExecutor(6) as ex:
        futs = [ex.submit(actions.start_job, f"race task {i}") for i in range(6)]
        outs = [f.exception() or f.result() for f in futs]
finally:
    actions._run_job = real_run
started = [o for o in outs if isinstance(o, dict)]
check("jobs started at the same moment cannot pass the limit or share an id", len(started) == 1 and all(isinstance(o, ValueError) for o in outs if o not in started), outs)
for j in started:
    actions.JOBS[j["id"]]["status"] = "stopped"
actions._save_jobs()

actions.shutdown_mcp()
print(f"\n{fails} failure(s)")
sys.exit(1 if fails else 0)
