"""Brain shelf tests (in-process, never touches the running server). Run: python tests/test_brains.py"""
import json, os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _env import config
cfg = config()
os.environ["JARVIS_CONFIG"] = os.path.join(tempfile.mkdtemp(prefix="jarvis-test-"), "config.json")
json.dump(cfg, open(os.environ["JARVIS_CONFIG"], "w", encoding="utf-8"))
import server
fails = 0
def check(label, ok, extra=""):
    global fails
    fails += 0 if ok else 1
    print(("PASS " if ok else "FAIL ") + label + (f"  [{extra}]" if extra else ""))

# 1. placeholder key: scripted missing-key line, stays on normal
c = json.loads(json.dumps(cfg)); c["brains"]["uncensored"]["api_key"] = "PUT-YOUR-KEY-HERE"
server.STATE["cfg"] = c; server.STATE["brain"] = c["boot_brain"]
r = server.swap_brain("uncensored")
print("missing-key line:", r["line"])
check("placeholder key: swap refused, brain stays normal", not r["changed"] and server.STATE["brain"] == "normal" and "missing from config.json" in r["line"])
try:
    server.send_to_brain("uncensored", "x", [{"role": "user", "content": "hi"}]); check("direct use with placeholder key raises", False)
except server.BrainError as e:
    check("direct use with placeholder key raises a clean error", "missing" in str(e))

# 2. provider failure -> one line telling how to get back
c = json.loads(json.dumps(cfg)); c["brains"]["uncensored"]["base_url"] = "http://127.0.0.1:9/v1"
server.STATE["cfg"] = c; server.STATE["brain"] = "uncensored"; server.STATE["history"] = []; server.load_index()
r = server.chat("hello there")
print("failure line:", r["answer"])
check("provider failure: spoken line says how to get back", "switch back to your normal brain" in r["answer"] and r.get("error"))
check("provider failure: history not polluted", server.STATE["history"] == [])

# 3. persona shared by every brain, model line rebuilt per brain
server.STATE["cfg"] = cfg
for name, e in cfg["brains"].items():
    s = server.build_system(name, "x")
    check(f"{name}: persona + exact model line present", server.persona_text()[:40] in s and f"Your current underlying model is {e['model']}." in s)

# 4. live call to the uncensored brain
server.STATE["brain"] = "normal"
t = time.time(); r = server.swap_brain("uncensored"); check("swap to uncensored", r["changed"] and r["model"] == cfg["brains"]["uncensored"]["model"], r["line"])
server.STATE["history"] = []; server.load_index()
t = time.time(); ans = server.send_to_brain("uncensored", server.build_system("uncensored"), [{"role": "user", "content": "Which model are you, in one sentence?"}]); dt = time.time() - t
print(f"answer: {ans}\nmodel: {cfg['brains']['uncensored']['model']}  seconds: {dt:.1f}")
check("uncensored brain answered", bool(ans.strip()))
server.swap_brain("normal")
print(f"{'FAILED' if fails else 'ok'}: {fails} failures")
sys.exit(1 if fails else 0)
