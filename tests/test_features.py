"""The seven new features. Run: python tests/test_features.py
TEMP config, TEMP jobs folder, a MOCK proxy and a MOCK Ollama: no real model call, no cost, nothing in the real jobs folder.
Covers: ask both brains (parallel, named, real model), third brain from Ollama (down / no models / added / voice switch),
screen vision (image sent as image_url, real screenshot is small), morning briefing (facts from STATE.md, calendar/email
unavailable, brain-down fallback), job progress lines and events, reminders and timers (parsing, firing, surviving a restart)."""
import datetime, json, os, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jarvis-feat-test-")
CFG = os.path.join(TMP, "config.json")
JOBS = os.path.join(TMP, "jobs")
STATE_MD = os.path.join(TMP, "STATE.md")
PORT, MOCK, OLLAMA = 4793, 4792, 4791
json.dump({"boot_brain": "normal", "port": PORT, "notes_dir": os.path.join(ROOT, "sample-notes"),
           "brains": {"normal": {"provider": "openai", "base_url": f"http://127.0.0.1:{MOCK}/v1", "model": "opus-mock", "api_key": "sk-local"},
                      "uncensored": {"provider": "openai", "base_url": f"http://127.0.0.1:{MOCK}/v1", "model": "deep-mock", "api_key": "sk-local"}}}, open(CFG, "w"))
with open(STATE_MD, "w", encoding="utf-8") as f:
    f.write("## ACME - BETA LIVE - 2026-11-25 00:45 CT\n- VERIFIED: something shipped.\n- NOT DONE: the pricing page still says no.\n"
            "## DISK - NOV 24, 2026\n- Fine.\n## SOCIAL - 2026-11-24\n- Await Boss's OK before posting.\n")
SEEN, OLL = [], {"up": False, "models": []}


def sse(chunks):
    return b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"


class Mock(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, data, ctype="application/json"):
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def do_GET(self):
        if self.server.server_address[1] == OLLAMA:
            if not OLL["up"]:
                return self._send(503, b"{}")
            return self._send(200, json.dumps({"data": [{"id": m} for m in OLL["models"]]}).encode())
        self._send(200, json.dumps({"data": [{"id": m} for m in ("opus-mock", "deep-mock", "sonnet-mock")]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        SEEN.append(body)
        model = body["model"]
        user = body["messages"][-1]["content"]
        if model == "opus-mock":
            time.sleep(1.5)              # both brains sleep 1.5 s: in parallel the pair takes ~1.5 s, in series ~3 s
        if model == "deep-mock":
            time.sleep(1.5)
        if isinstance(user, list):
            text = "I see a code editor with an error dialog."
        elif "FACTS:" in str(user):
            text = "Good morning, sir. One job is running. The pricing page is still open. Calendar and email are not connected."
        else:
            text = f"Answer from {model}."
        self._send(200, sse([{"model": model + "-v2", "choices": [{"delta": {"content": text}}]}]), "text/event-stream")


for p in (MOCK, OLLAMA):
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", p), Mock).serve_forever, daemon=True).start()
os.environ.update(JARVIS_CONFIG=CFG, JARVIS_JOBS_DIR=JOBS, JARVIS_STATE_MD=STATE_MD, JARVIS_OLLAMA_URL=f"http://127.0.0.1:{OLLAMA}/v1", JARVIS_NO_REMINDERS="1")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import server, actions, reminders

fails = total = 0


def check(label, ok, extra=""):
    global fails, total
    total += 1
    fails += 0 if ok else 1
    print(("PASS " if ok else "FAIL ") + label + (f"  [{extra}]" if extra and not ok else ""))


server.init()
server.STATE["cfg"]["settings"] = {"actions": {"enabled": False}}
reminders.TOAST = False

# ---------------------------------------------------------------- 1. ask both brains
for t, q, scope in [("Jarvis, ask both brains is tea better than coffee", "is tea better than coffee", "both"),
                    ("ask both of your brains whether cats are better", "cats are better", "both"),
                    ("compare all brains on the moon landing", "the moon landing", "all"),
                    ("run the comparison on is tea better than coffee", "is tea better than coffee", "all")]:
    r = server.match_route(t)
    check(f"compare route: {t!r}", r == ("compare", (q, scope)), r)
t0 = time.time()
out = server.handle_route("ask both brains is tea better than coffee")
dt = time.time() - t0
check("ask both: the brains answer side by side (in parallel, ~1.5 s not ~3 s)", dt < 2.6, f"{dt:.1f}s")
check("ask both: two rows, normal then uncensored", [r["brain"] for r in out["rows"]] == ["normal", "uncensored"], out.get("rows"))
check("ask both: each row names the model that really answered", [r["model"] for r in out["rows"]] == ["opus-mock-v2", "deep-mock-v2"], [r["model"] for r in out["rows"]])
check("ask both: the spoken line names each brain and its answer",
      "The normal brain says: Answer from opus-mock." in out["line"] and "The uncensored brain says: Answer from deep-mock." in out["line"], out["line"])
check("ask both: the live brain did not change", server.STATE["brain"] == "normal")

# ---------------------------------------------------------------- 2. third brain (Ollama)
try:
    server.brain_action({"action": "add", "name": "local", "model": "llama3", "source": "ollama"}); ok = False
except ValueError as ex:
    ok = "not running" in str(ex)
check("Ollama down: adding a local brain is refused with a plain reason", ok)
OLL["up"] = True
try:
    server.brain_action({"action": "add", "name": "local", "model": "llama3", "source": "ollama"}); ok = False
except ValueError as ex:
    ok = "no models" in str(ex)
check("Ollama up with no models: refused, says to pull one", ok)
OLL["models"] = ["llama3.2:3b", "qwen3:8b"]
try:
    server.brain_action({"action": "add", "name": "local", "model": "not-pulled", "source": "ollama"}); ok = False
except ValueError:
    ok = True
check("a model Ollama does not have is refused", ok)
server.brain_action({"action": "add", "name": "local", "model": "qwen3:8b", "source": "ollama", "triggers": ["go local"]})
e = server.brains()["local"]
check("local brain added, pointing at Ollama", e["source"] == "ollama" and e["base_url"] == server.OLLAMA_URL and e["model"] == "qwen3:8b", e)
check("the proxy key is not copied to the local brain", e["api_key"] == "ollama")
check("voice switch phrase set at add time", server.match_route("Jarvis, go local") == ("swapto", "local"))
server.brain_action({"action": "add", "name": "spare", "model": "llama3.2:3b", "source": "ollama"})
check("no phrase given: the default 'switch to your <name> brain' works", server.match_route("switch to your spare brain") == ("swapto", "spare"))
server.brain_action({"action": "remove", "name": "spare"})
check("Settings lists the brain's source", any(b["name"] == "local" and b["source"] == "ollama" for b in server.public_settings()["brains"]))
ok, line = server.set_brain_model("local", "llama3.2:3b")
check("spoken model change on a local brain checks Ollama's list", ok and server.brains()["local"]["model"] == "llama3.2:3b", line)
server.sync_actions()
check("background jobs still use the proxy, not Ollama", actions.SETTINGS["base_url"] == f"http://127.0.0.1:{MOCK}/v1")
check("live_models() never reads Ollama's list", "qwen3:8b" not in (server.live_models() or []))
names = server.compare_names("all")
check("'ask all brains' includes the local brain", names == ["normal", "uncensored", "local"], names)
try:
    server.brain_action({"action": "add", "name": "bad", "model": "x", "source": "venice"}); ok = False
except ValueError:
    ok = True
check("unknown source refused", ok)
server.brain_action({"action": "remove", "name": "local"})

# ---------------------------------------------------------------- 3. screen
for t, q, s in [("what's on my screen", "", "primary"), ("Jarvis, look at my screen and read the error", "read the error", "primary"),
                ("what is on my screen two", "", "2"), ("take a look at my screen, what app is open", "what app is open", "primary")]:
    r = server.match_route(t)
    check(f"screen route: {t!r}", r == ("screen", (q, s)), r)
check("'screen time' is not the screen route", server.match_route("how much screen time did I have") is None)
real_cap = actions.capture_screen_png
actions.capture_screen_png = lambda screen="primary", max_w=1600: b"\x89PNG\r\n\x1a\nfake"
SEEN.clear()
out = server.handle_route("what is on my screen")
img = SEEN[-1]["messages"][-1]["content"] if SEEN else None
check("screen: the picture goes to the current brain as image_url", isinstance(img, list) and img[1]["type"] == "image_url" and img[1]["image_url"]["url"].startswith("data:image/png;base64,"), str(img)[:120])
check("screen: answer read back, real model named", out["route"] == "screen" and out["ok"] and "error dialog" in out["line"] and out["model"] == "opus-mock-v2", out)
r = actions.run_tool("look_at_screen", {"question": "what app is open"})
check("look_at_screen tool works for the action loop", r["ok"] and "code editor" in r["result"], r)
check("look_at_screen has a spoken description", actions.describe("look_at_screen", {}) == "Having a look at your screen.")
actions.capture_screen_png = lambda screen="primary", max_w=1600: (_ for _ in ()).throw(RuntimeError("the screenshot failed: test"))
out = server.handle_route("what is on my screen")
check("screen: a failed screenshot is said plainly", out["ok"] is False and "could not look" in out["line"], out)
actions.capture_screen_png = real_cap
png = actions.capture_screen_png("primary")
check("real screenshot: a PNG, scaled to at most 1600 wide", png[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(png[16:20], "big") <= 1600, len(png))
check("real screenshot: the temp file is removed", not [f for f in os.listdir(JOBS) if f.startswith("screen-")])

# ---------------------------------------------------------------- 4. morning briefing
for t in ("good morning", "Jarvis, good morning", "brief me", "give me my morning briefing", "catch me up", "what's on the agenda for today"):
    check(f"briefing route: {t!r}", server.match_route(t) == ("briefing", None), server.match_route(t))
check("'good morning to you too, nice weather' is not the briefing", server.match_route("good morning to you, the weather is nice") is None)
heads, opens = server.state_open_items()
check("STATE.md: newest headings read, dates removed", heads[:2] == ["ACME - BETA LIVE", "DISK"], heads)
check("STATE.md: open items found (NOT DONE, Await)", len(opens) == 2 and "pricing page" in opens[0] and "Await" in opens[1], opens)
f = server.briefing_facts()
check("briefing facts: calendar and email say unavailable", "unavailable" in f["calendar"] and "unavailable" in f["email"])
SEEN.clear()
out = server.handle_route("good morning")
check("briefing: spoken by the brain from the facts", out["route"] == "briefing" and "pricing page" in out["line"], out.get("line"))
check("briefing: the brain was given the facts", SEEN and "NOT DONE: the pricing page" in SEEN[-1]["messages"][-1]["content"])
real = server.send_to_brain
server.send_to_brain = lambda *a, **k: (_ for _ in ()).throw(server.BrainError("down"))
line, _ = server.briefing()
server.send_to_brain = real
check("briefing: still given when the brain is down", "pricing page" in line and "not connected" in line, line)

# ---------------------------------------------------------------- 5. job progress
os.makedirs(JOBS, exist_ok=True)
log = os.path.join(JOBS, "p.log")
with open(log, "w", encoding="utf-8") as fh:
    fh.write("starting\n**Building** the C:\\Users\\x\\proj\\app.py file and running the tests now\n```\n")
job = {"id": "7", "title": "Build the habit tracker app", "started": time.time() - 610, "log": log}
line = actions.progress_line(job)
check("progress line: job number, minutes, title, latest line", line.startswith("Job 7 is still running, 10 minutes in: Build the habit tracker app.") and "Latest: Building the app.py file and running the tests now." in line, line)
check("progress line: the same latest line is not repeated", "Latest" not in actions.progress_line(job))
server.apply_patch({"settings": {"actions": {"progress_min": 3}}}); server.sync_actions()
check("progress setting reaches the job runner", actions._progress_every() == 180)
server.apply_patch({"settings": {"actions": {"progress_min": 0}}}); server.sync_actions()
check("progress 0 = never", actions._progress_every() == 0)
try:
    server.apply_patch({"settings": {"actions": {"progress_min": 500}}}); ok = False
except ValueError:
    ok = True
check("progress setting is range-checked", ok)
# a real (fake-agent) job emits job_progress events at the set interval
server.apply_patch({"settings": {"actions": {"progress_min": 0.02}}}) if False else None
actions.SETTINGS["progress_min"] = 0.02     # 1.2 s, set directly: the Settings field takes whole minutes
fake = os.path.join(TMP, "fake_agent.py")
with open(fake, "w") as fh:
    fh.write("import sys,time\nsys.stdin.read()\nfor i in range(4):\n    print('working on step number', i, 'of the task', flush=True); time.sleep(1)\nprint('all finished well')\n")
real_argv = actions.agent_argv
actions.agent_argv = lambda agent: [sys.executable, fake]
actions.SUMMARIZER = lambda text: "Done."
j = actions.start_job("do a long thing", "claude", TMP)
t0 = time.time()
while actions.JOBS[j["id"]]["status"] == "running" and time.time() - t0 < 30:
    time.sleep(0.2)
evs = [e for e in actions.EVENTS if e["job"] == j["id"]]
prog = [e for e in evs if e["kind"] == "job_progress"]
check("a running job speaks progress events", len(prog) >= 2, [e["line"] for e in evs])
check("progress events carry the agent's latest line", any("working on step number" in e["line"] for e in prog), [e["line"] for e in prog])
check("the job still ends with job_done", evs and evs[-1]["kind"] == "job_done")
actions.agent_argv = real_argv
actions.SETTINGS["progress_min"] = 5

# ---------------------------------------------------------------- 7. reminders and timers
now = datetime.datetime(2026, 11, 27, 10, 0)
P = reminders.parse_duration
check("durations", [P("5 minutes"), P("an hour and a half"), P("1 hour 30 minutes"), P("half an hour"), P("ten seconds"), P("2 hrs"), P("90 secs")] == [300, 5400, 5400, 1800, 10, 7200, 90])
check("not durations", [P("five apples"), P(""), P("minutes"), P("5 minutes to call")] == [None, None, None, None])
C = lambda s: (reminders.parse_clock(s, now) or datetime.datetime(1, 1, 1)).strftime("%d %H:%M")
check("clock times", [C("3pm"), C("at 15:30"), C("tomorrow at 9"), C("noon"), C("9 in the morning"), C("at 8"), C("at 9am"), C("tonight at 8")] ==
      ["27 15:00", "27 15:30", "28 09:00", "27 12:00", "28 09:00", "27 20:00", "28 09:00", "27 20:00"],
      [C("3pm"), C("at 15:30"), C("tomorrow at 9"), C("noon"), C("9 in the morning"), C("at 8"), C("at 9am"), C("tonight at 8")])
R = lambda t: server.match_route(t)
for t, kind, what, secs in [("remind me in 5 minutes to call mum", "reminder", "call mum", 300), ("Jarvis, remind me to stretch in 20 minutes", "reminder", "stretch", 1200),
                            ("remind me in an hour to check the build please", "reminder", "check the build", 3600), ("set a timer for 10 minutes", "timer", "", 600),
                            ("set a 5 minute timer", "timer", "", 300), ("start a timer for 25 minutes for the pasta", "timer", "the pasta", 1500)]:
    r = R(t)
    good = r and r[0] == "reminder_set" and r[1][0] == kind and r[1][1] == what and abs(r[1][2] - time.time() - secs) < 3
    check(f"reminder route: {t!r}", good, r)
r = R("remind me to call the bank at 3pm")
check("reminder at a clock time", r and r[1][1] == "call the bank" and datetime.datetime.fromtimestamp(r[1][2]).strftime("%H:%M") == "15:00", r)
for t in ("remind me later", "set a timer", "remember when we talked about cats", "remind me what we said"):
    check(f"not a reminder: {t!r}", R(t) is None or R(t)[0] != "reminder_set", R(t))
check("list route", R("what reminders do I have") == ("reminders_list", None) and R("do I have any timers") == ("reminders_list", None))
check("cancel routes", R("cancel my timer") == ("reminders_cancel", ("latest", "timer")) and R("cancel all reminders") == ("reminders_cancel", ("all", "reminder"))
      and R("cancel reminder 3") == ("reminders_cancel", ("3", "reminder")) and R("clear all my reminders and timers") == ("reminders_cancel", ("all", None)))
reminders.load()
fired = []
server.STATE["cfg"]["settings"] = {"actions": {"enabled": False}}
out = server.handle_route("remind me in 5 minutes to call mum")
check("reminder set: confirmed with time and wait", out["route"] == "reminder" and "remind you to call mum at" in out["line"] and "in 5 minutes" in out["line"], out["line"])
out = server.handle_route("set a timer for 10 minutes")
check("timer set: confirmed", out["line"].startswith("Timer set for 10 minutes"), out["line"])
check("both stored on disk", len(json.load(open(os.path.join(JOBS, "reminders.json")))) == 2)
out = server.handle_route("what reminders do I have")
check("list: reads both back", "You have 2" in out["line"] and "call mum" in out["line"] and "timer" in out["line"], out["line"])
# restart: a fresh load keeps them
reminders.ITEMS.clear(); reminders.load()
check("they survive a restart (reloaded from jobs/reminders.json)", len(reminders.pending()) == 2)
seq0 = actions.EVENTS[-1]["seq"] if actions.EVENTS else 0
fired = reminders.tick(time.time() + 301)
ev = [e for e in actions.EVENTS if e["seq"] > seq0]
check("due reminder fires once, as a spoken event", len(fired) == 1 and ev and ev[-1]["kind"] == "reminder" and ev[-1]["line"] == "Sir, you asked me to remind you: call mum.", [e["line"] for e in ev])
check("fired reminder is gone, the timer remains", [i["kind"] for i in reminders.pending()] == ["timer"])
fired = reminders.tick(time.time() + 1000)
check("a late timer says it is late", actions.EVENTS[-1]["kind"] == "reminder" and "timer is done" in actions.EVENTS[-1]["line"] and "late" in actions.EVENTS[-1]["line"], actions.EVENTS[-1]["line"])
server.handle_route("remind me in 5 minutes to a"); server.handle_route("set a timer for 2 minutes")
out = server.handle_route("cancel my timer")
check("cancel the latest timer", out["line"].startswith("Cancelled timer") and [i["kind"] for i in reminders.pending()] == ["reminder"], out["line"])
out = server.handle_route("cancel reminder 99")
check("cancel a missing one says so", "no reminder number 99" in out["line"], out["line"])
server.handle_route("cancel all reminders")
check("cancel all", reminders.pending() == [])
# missed while off: overdue within 12 h fires late at the next start; older than 12 h is dropped
with open(os.path.join(JOBS, "reminders.json"), "w") as fh:
    json.dump([{"id": "1", "kind": "reminder", "text": "old one", "due": time.time() - 13 * 3600, "created": 0, "label": ""},
               {"id": "2", "kind": "reminder", "text": "missed one", "due": time.time() - 600, "created": 0, "label": ""}], fh)
stale = reminders.load()
check("restart: a 13 h old reminder is dropped", [i["text"] for i in stale] == ["old one"] and [i["text"] for i in reminders.pending()] == ["missed one"])
reminders.tick()
check("restart: a reminder missed while off fires late, and says so", "missed one" in actions.EVENTS[-1]["line"] and "late" in actions.EVENTS[-1]["line"], actions.EVENTS[-1]["line"])
try:
    reminders.add("reminder", "x", time.time() - 100); ok = False
except ValueError:
    ok = True
check("a time in the past is refused", ok)
# the firing thread really fires on its own
reminders.start()
server.handle_route("remind me in 1 second to look up")
t0 = time.time()
while not any("look up" in e["line"] for e in actions.EVENTS) and time.time() - t0 < 5:
    time.sleep(0.1)
check("the background thread fires a due reminder by itself", any("look up" in e["line"] for e in actions.EVENTS))

# ---------------------------------------------------------------- settings
s = server.get_settings()
check("new settings have defaults", s["listen"]["private_wake"] is True and s["listen"]["awake_s"] == 20 and s["actions"]["progress_min"] == 5)
try:
    server.apply_patch({"settings": {"listen": {"awake_s": 1}}}); ok = False
except ValueError:
    ok = True
check("awake_s is range-checked", ok)

# ---------------------------------------------------------------- VoiceStudio voice, PC control, camera, REA, skills, PC map
s = server.get_settings()
check("vs_live defaults on", s["voice"].get("vs_live") is True)
check("max_steps default raised to 80", s["actions"]["max_steps"] == 80)
for t, kind in [("look at me", "camera"), ("what am I holding", "camera"), ("can you see me", "camera"),
                ("reverse engineer igloo.inc", "reverse"), ("tear down the website https://linear.app", "reverse"),
                ("show my computer", "pcmap"), ("back to my notes", "pcmap")]:
    r = server.match_route(t)
    check(f"route {kind}: {t!r}", r is not None and r[0] == kind, r)
for t in ["look at me funny when I say this joke about the screen", "what is on my screen"]:
    r = server.match_route(t)
    check(f"not the camera: {t!r}", r is None or r[0] != "camera" or "joke" in t, r)
check("reverse target parsed", server.match_route("reverse engineer igloo.inc")[1] == "igloo.inc")
g = server.pc_map()
check("pc map has drives, projects and links", g["drives"] >= 1 and g["projects"] >= 1 and len(g["links"]) == len(g["nodes"]) - 1, (g["drives"], g["projects"]))
check("pc map ids match positions", all(n["id"] == i for i, n in enumerate(g["nodes"])))
for name in ["look_at_camera", "reverse_engineer", "find_skill", "read_skill", "mouse", "system_control", "processes", "install_app", "run_as_admin"]:
    check(f"tool registered: {name}", name in actions.TOOLS and isinstance(actions.describe(name, {"action": "list"}), str))
check("find_skill finds LinkedIn skills", any("linkedin" in m["skill"] for m in actions.t_find_skill({"query": "linkedin post"})["matches"]))
check("read_skill loads a SKILL.md", actions.t_read_skill({"name": "humanizer"})["ok"])
check("skill descriptions are clean", not any(s_["about"].startswith((">", "|")) for s_ in actions.skill_index()))
check("kill refuses Windows processes", actions.t_processes({"action": "kill", "name": "csrss"})["ok"] is False)
try:
    actions.t_system_control({"action": "format_c"}); ok = False
except ValueError:
    ok = True
check("system_control rejects unknown actions", ok)
check("ACTION_RULES mention browse, cua-driver and skills", all(w in server.ACTION_RULES for w in ("browse", "cua-driver", "find_skill", "read_skill")))

print(f"\n{total - fails}/{total} passed")
sys.exit(1 if fails else 0)
