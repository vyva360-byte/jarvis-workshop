"""Real end-to-end check against the LIVE Jarvis (real brain, real PC). Run: python tests/e2e_actions.py [brain]
Asks Jarvis through /chat to (1) create a text file on the Desktop and open it in Notepad, (2) run one small background agent job,
(3) answer "what are you working on" and start/stop a long job by voice route. Verifies each result on disk / in the window list,
then closes Notepad and removes the test file (Recycle Bin). Pass 'uncensored' to run the same on the other brain."""
import json, os, sys, threading, time, urllib.request

BASE = "http://127.0.0.1:4733"
BRAIN = sys.argv[1] if len(sys.argv) > 1 else "normal"
DESK = os.path.join(os.path.expanduser("~"), "Desktop")
FILE = os.path.join(DESK, "jarvis-e2e-test.txt")
fails = 0


def check(label, ok, extra=""):
    global fails
    print(("PASS " if ok else "FAIL ") + label + ((" -> " + str(extra)[:300]) if extra else ""))
    fails += 0 if ok else 1


def post(path, body, timeout=300):
    r = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=timeout))


def get(path):
    return json.load(urllib.request.urlopen(BASE + path, timeout=60))


def ask(text, turn):
    """Like the page: send /chat and poll the turn for what Jarvis says as he goes."""
    heard, since, box = [], [0], {}
    t = threading.Thread(target=lambda: box.update(r=post("/chat", {"text": text, "turn": turn})))
    t.start()
    while t.is_alive():
        time.sleep(0.4)
        j = get(f"/api/turn?id={turn}&since={since[0]}")
        since[0] = j["next"]
        heard += [e["text"] for e in j["events"] if e["kind"] == "say"]
    j = get(f"/api/turn?id={turn}&since={since[0]}")
    heard += [e["text"] for e in j["events"] if e["kind"] == "say"]
    return box["r"], heard


if get("/api/state")["brain"] != BRAIN:
    post("/route", {"text": "switch to your uncensored brain" if BRAIN == "uncensored" else "switch back to your normal brain"})
print("brain:", get("/api/state"))
if os.path.exists(FILE):
    os.remove(FILE)

# 1. file + Notepad
r, heard = ask("Create a text file on my Desktop called jarvis-e2e-test.txt that says: Jarvis was here. Then open it in Notepad.", "e2e1" + BRAIN[:1])
print("said as he went:", heard)
print("final:", r["answer"], "| receipts:", [(x["tool"], x["ok"]) for x in r.get("actions", [])])
check("the file exists on the Desktop with the right text", os.path.isfile(FILE) and "Jarvis was here" in open(FILE, encoding="utf-8").read())
time.sleep(2)
win = post("/api/tool", {"tool": "list_windows", "args": {"query": "jarvis-e2e-test"}})
check("Notepad is open with that file", win["ok"] and any("jarvis-e2e-test" in w["title"] for w in win["windows"]), win)
check("he narrated before acting", len(heard) >= 1, heard)
check("receipts show a file write and a program open", {"write_file", "open_program"} <= {x["tool"] for x in r.get("actions", []) if x["ok"]} or any(x["tool"] == "run_command" for x in r.get("actions", [])), r.get("actions"))
check("the spoken answer is plain and short", 0 < len(r["answer"]) < 400 and "**" not in r["answer"], r["answer"])

# 2. one small agent job
marker = os.path.join(DESK, "jarvis-e2e-job.txt")
if os.path.exists(marker):
    os.remove(marker)
r, heard = ask(f"Start a background job with your coding agent: it should create the file {marker} containing exactly the word agent-ok, and then reply done.", "e2e2" + BRAIN[:1])
print("said as he went:", heard)
print("final:", r["answer"], "| receipts:", [(x["tool"], x["ok"]) for x in r.get("actions", [])])
check("he started a background job and said so", any(x["tool"] == "start_agent_job" and x["ok"] for x in r.get("actions", [])) and len(r["answer"]) > 5, r.get("actions"))
status = post("/route", {"text": "what are you working on"})
print("status route:", status["line"])
t0 = time.time()
job = None
while time.time() - t0 < 240:
    jobs = get("/api/actions")["jobs"]
    job = next((j for j in jobs if marker in j["task"]), None)
    if job and job["status"] != "running":
        break
    time.sleep(3)
print("job:", {k: job[k] for k in ("id", "agent", "status", "seconds", "summary")} if job else None)
check("the job finished successfully", job is not None and job["status"] == "done", job and job["summary"])
check("the agent really created the file", os.path.isfile(marker) and "agent-ok" in open(marker, encoding="utf-8").read())
ev = get("/api/events?since=0")["events"]
check("the finish was queued to be spoken", any(e["job"] == job["id"] and "finished" in e["line"] for e in ev) if job else False, [e["line"] for e in ev][-2:])

# 3. a long job, asked about and stopped by voice routes
j = post("/api/jobs/start", {"task": "Wait for 10 minutes doing nothing: run Start-Sleep 600 in PowerShell, then reply done."})["job"]
check("a long job is running", get("/api/actions")["jobs"][0]["status"] == "running" or any(x["status"] == "running" for x in get("/api/actions")["jobs"]))
print("status route:", post("/route", {"text": "what are you working on?"})["line"])
stop = post("/route", {"text": "stop that job"})
print("stop route:", stop["line"])
check("stop that job stops it", stop["line"].startswith("Stopped job " + j["id"]), stop["line"])

# cleanup
post("/api/tool", {"tool": "window_action", "args": {"title": "jarvis-e2e-test", "action": "close"}})
time.sleep(1.5)
post("/api/tool", {"tool": "window_action", "args": {"title": "jarvis-e2e-test", "action": "close"}})
for p in (FILE, marker):
    if os.path.exists(p):
        post("/api/tool", {"tool": "delete_path", "args": {"path": p}})
check("test files removed from the Desktop", not os.path.exists(FILE) and not os.path.exists(marker))
print(f"\n{fails} failure(s)")
sys.exit(1 if fails else 0)
