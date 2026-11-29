"""Settings tests. Run: python tests/test_settings.py
Part 1 runs in-process against a TEMP copy of config.json (spoken commands, brains, validation, export/import).
Part 2 starts its own server.py on port 4799 with that temp config and exercises the HTTP API and its guards.
Never touches the real config.json or the running Jarvis. Needs a model server for the live model list (see tests/_env.py)."""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jarvis-test-")
CFG = os.path.join(TMP, "config.json")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _env import config, KEY, M_NORMAL, M_FALLBACK, M_UNC, M_UNC2
json.dump(config(), open(CFG, "w", encoding="utf-8"))
os.environ["JARVIS_CONFIG"] = CFG
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import server

fails = 0
total = 0


def check(label, ok, extra=""):
    global fails, total
    total += 1
    fails += 0 if ok else 1
    print(("PASS " if ok else "FAIL ") + label + (f"  [{extra}]" if extra and not ok else ""))


def saved():
    return json.load(open(CFG, encoding="utf-8"))


def route(text):
    return server.handle_route(text)


server.init()

# ---------------------------------------------------------------- part 1: spoken settings
r = route("use a deeper voice")
check("deeper voice: pitch 1.0 -> 0.8, confirmed, saved to file", r["changed"] and server.S("voice.pitch") == 0.8 and saved()["settings"]["voice"]["pitch"] == 0.8 and "0.8" in r["line"], r["line"])
route("use a deeper voice"); route("use a deeper voice"); route("use a deeper voice"); route("use a deeper voice")
r = route("use a deeper voice")
check("deeper voice at the floor: says so, no change", not r["changed"] and server.S("voice.pitch") == 0.0 and "NOT" in r["line"], r["line"])
r = route("Jarvis, use a higher voice")
check("higher voice raises pitch", r["changed"] and server.S("voice.pitch") == 0.2)
r = route("talk faster")
check("talk faster: rate 1.15", r["changed"] and server.S("voice.rate") == 1.15 and "faster" in r["line"], r["line"])
r = route("speak slower"); r = route("talk slower")
check("talk slower twice: rate 0.85", server.S("voice.rate") == 0.85)
r = route("speak louder")
check("louder at full volume: refused honestly", not r["changed"] and "already at full" in r["line"] and server.S("voice.volume") == 1.0, r["line"])
r = route("speak quieter")
check("quieter: volume 0.8", r["changed"] and server.S("voice.volume") == 0.8)
r = route("mute")
check("mute on", server.S("voice.mute") is True and r["settings"]["voice"]["mute"] is True)
r = route("unmute")
check("mute off", server.S("voice.mute") is False and "Voice back on" in r["line"])
r = route("reset your voice")
check("reset your voice restores speed, pitch, volume", (server.S("voice.rate"), server.S("voice.pitch"), server.S("voice.volume")) == (1.0, 1.0, 1.0))
r = route("change your voice to Sonia")
check("voice name goes to the browser to resolve", r["route"] == "voice_name" and r["name"] == "Sonia")

r = route("call me Boss")
check("call me Boss: address saved, spoken", server.address() == "Boss" and "Boss" in r["line"] and saved()["settings"]["persona"]["address"] == "Boss", r["line"])
r = route("which brain are you on")
check("scripted lines use the new form of address", "sir" not in r["line"].lower() and "Boss" in r["line"], r["line"])
check("call me later is not a command", route("call me later") is None)
check("persona prompt uses the address and name", 'Address the user as "Boss"' in server.persona_text() and "You are Jarvis" in server.persona_text())
r = route("change your wake word to Friday")
check("wake word saved", server.S("listen.wake_word") == "Friday" and "Friday" in r["line"], r["line"])
m = server.match_route("Friday, switch back to your normal brain")
check("new wake word is stripped from spoken sentences", m == ("normal", None), repr(m))
check("old name still works as a wake word", server.match_route("Jarvis, switch back") == ("normal", None))
r = route("change your name to Friday")
check("name changed", server.S("persona.name") == "Friday" and "You are Friday" in server.persona_text())
server.apply_patch({"settings": {"persona": {"name": "Jarvis"}}})
r = route("give shorter answers")
check("reply length short reaches the system prompt", server.S("persona.reply_length") == "short" and "REPLY LENGTH: one short sentence" in server.build_system("normal"))
route("give longer answers")
check("reply length long reaches the system prompt", "up to six sentences" in server.build_system("normal"))
route("keep it short"); server.apply_patch({"settings": {"persona": {"reply_length": "normal"}}})
check("normal reply length adds no rule", "REPLY LENGTH" not in server.build_system("normal"))

r = route("what are your settings")
check("what are your settings reads them out", all(w in r["line"] for w in ("Boss", "Brains", "Wake word Friday", f"pause {server.S('listen.finish_ms')}")), r["line"])
r = route("open settings")
check("open settings route", r["route"] == "open_settings")

ids = server.live_models()
check("live model list reachable", bool(ids) and M_UNC2 in ids, str(ids)[:80])
r = route(f"use {M_UNC2} as your uncensored brain")
check("model as uncensored brain: confirmed and saved", r["changed"] and server.brains()["uncensored"]["model"] == M_UNC2 and saved()["brains"]["uncensored"]["model"] == M_UNC2, r["line"])
check("system prompt names the new model", f"Your current underlying model is {M_UNC2}." in server.build_system("uncensored"))
r = route("use nonexistent-model-9 as your uncensored brain")
check("unknown model refused, nothing changed", not r["changed"] and "did NOT change" in r["line"] and server.brains()["uncensored"]["model"] == M_UNC2, r["line"])
r = route("use gpt-oss-120b as your fictional brain")
check("unknown brain refused", not r["changed"] and "no brain called" in r["line"], r["line"])
route(f"use {M_UNC} as your uncensored brain")
check("model restored", server.brains()["uncensored"]["model"] == M_UNC)

# ---- validation is all-or-nothing
before = json.dumps(saved(), sort_keys=True)
bad = [{"settings": {"voice": {"rate": 99}}}, {"settings": {"voice": {"rate": "fast"}}}, {"settings": {"nope": {"x": 1}}}, {"settings": {"look": {"link_color": "red"}}},
       {"settings": {"persona": {"name": ""}}}, {"settings": {"voice": {"mute": "yes"}}}, {"port": 80}, {"port": True}, {"notes_dir": os.path.join(TMP, "missing")}, {"boot_brain": "ghost"},
       {"settings": {"voice": {"pitch": 1.5}, "listen": {"finish_ms": 5}}}, {"settings": {"notes": {"captures_dir": os.path.join(server.DEFAULT_NOTES_DIR, "x")}}}]
for b in bad:
    try:
        server.apply_patch(b); ok = False
    except ValueError:
        ok = True
    check(f"rejected: {json.dumps(b)[:70]}", ok)
check("rejected patches changed nothing (incl. the half-valid one)", json.dumps(saved(), sort_keys=True) == before and server.S("voice.pitch") != 1.5)

# ---- brains
server.brain_action({"action": "add", "name": "spare", "model": "gpt-oss-120b"})
check("add brain", "spare" in server.brains() and server.brains()["spare"]["api_key"] == KEY)
check("phrase for a custom brain", server.match_route("switch to your spare brain") == ("swapto", "spare"))
r = route("switch to your spare brain")
check("custom brain swap", r["changed"] and server.STATE["brain"] == "spare" and "gpt-oss-120b" in r["line"], r["line"])
server.brain_action({"action": "update", "name": "spare", "triggers": ["bring in the spare", "spare brain please now"]})
check("custom trigger phrases replace the default", server.match_route("Jarvis, bring in the spare") == ("swapto", "spare") and server.match_route("switch to your spare brain") is None)
server.brain_action({"action": "update", "name": "uncensored", "triggers": ["go wild"]})
check("editable switch phrase for uncensored brain", server.match_route("go wild") == ("uncensored", None) and server.match_route("go uncensored") is None)
server.brain_action({"action": "rename", "name": "spare", "new_name": "backup"})
check("rename follows the active brain and keeps phrases", server.STATE["brain"] == "backup" and "backup" in server.brains() and server.match_route("bring in the spare") == ("swapto", "backup"))
try:
    server.brain_action({"action": "remove", "name": "normal"}); ok = False
except ValueError:
    ok = True
check("cannot remove the brain it boots on", ok and "normal" in server.brains())
try:
    server.brain_action({"action": "add", "name": "bad", "model": "no-such-model"}); ok = False
except ValueError:
    ok = True
check("add brain with a model outside the live list is refused", ok)
try:
    server.brain_action({"action": "update", "name": "normal", "base_url": "https://evil.example/v1"}); ok = False
except ValueError:
    ok = True
check("brain address must stay on this computer", ok)
server.apply_patch({"boot_brain": "uncensored"})
check("boot brain saved to file", saved()["boot_brain"] == "uncensored")
server.apply_patch({"boot_brain": "normal"})
if "backup" in server.brains():
    server.brain_action({"action": "remove", "name": "backup"})
check("custom brain removed; active brain falls back to the boot brain", "backup" not in server.brains() and server.STATE["brain"] == "normal")
server.brain_action({"action": "update", "name": "uncensored", "triggers": server.DEFAULT_TRIGGERS["uncensored"]})

# ---- don't-hold-back phrases are editable
server.apply_patch({"settings": {"triggers": {"fury": ["go nuclear", "let rip"]}}})
check("custom fury phrase triggers", bool(server.FURY_RE.search("What do you think? Go nuclear.")) and bool(server.FURY_ONLY_RE.match("let rip")))
check("old fury phrase no longer triggers", not server.FURY_RE.search("don't hold back"))
server.apply_patch({"settings": {"triggers": {"fury": server.DEFAULT_SETTINGS["triggers"]["fury"]}}})
check("fury defaults restored", bool(server.FURY_RE.search("Don’t hold back")))

# ---- export / import / reset
exp = server.export_settings()
check("export has no API keys and is marked", KEY not in json.dumps(exp) and exp["jarvis_settings"] == 1 and "api_key" not in json.dumps(exp))
server.apply_patch({"settings": {"voice": {"pitch": 1.7}, "look": {"hue_shift": 200}}})
server.reset_settings()
check("reset to defaults: settings, brains, boot brain", server.S("voice.pitch") == 1.0 and server.S("persona.address") == "sir" and server.S("look.hue_shift") == 0 and server.brains()["normal"]["model"] == M_NORMAL and server.brains()["normal"]["fallback"] == M_FALLBACK and saved()["boot_brain"] == "normal")
server.import_settings(exp)
check("import restores the exported settings", server.S("persona.address") == "Boss" and server.S("listen.wake_word") == "Friday")
try:
    server.import_settings({"jarvis_settings": 1, "settings": {"voice": {"rate": 99}}}); ok = False
except ValueError:
    ok = True
check("bad import refused and nothing changed", ok and server.S("persona.address") == "Boss")
try:
    server.import_settings({"nope": 1}); ok = False
except ValueError:
    ok = True
check("non-settings file refused", ok)
server.reset_settings()

# ---------------------------------------------------------------- part 2: HTTP API on its own server
cfg = saved(); cfg["port"] = 4799
json.dump(cfg, open(CFG, "w", encoding="utf-8"), indent=2)
env = dict(os.environ, JARVIS_CONFIG=CFG)
proc = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
BASE = "http://127.0.0.1:4799"


def call(path, body=None, headers=None, method=None):
    h = {"Content-Type": "application/json"}; h.update(headers or {})
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


try:
    for _ in range(60):
        try:
            if call("/api/state")[0] == 200:
                break
        except Exception:
            time.sleep(0.5)
    st, raw = call("/api/settings")
    j = json.loads(raw)
    check("GET /api/settings works", st == 200 and j["settings"]["voice"]["rate"] == 1.0 and j["running_port"] == 4799)
    check("no API key ever leaves the server", KEY not in raw.decode() and "api_key" not in raw.decode())
    check("brains listed with models and phrases", [b["name"] for b in j["brains"]] == ["normal", "uncensored"] and j["brains"][0]["triggers"])
    check("config.json is not served", call("/config.json")[0] == 404 and call("/../config.json")[0] in (404, 403) and call("/%2e%2e/config.json")[0] in (404, 403))
    st, raw = call("/api/models"); m = json.loads(raw)
    check("GET /api/models lists the live models", st == 200 and M_UNC in m["models"] and M_NORMAL in m["models"])
    st, raw = call("/api/settings", {"settings": {"voice": {"rate": 1.4, "name": "Test Voice"}}})
    check("POST /api/settings applies live and persists", st == 200 and json.loads(raw)["settings"]["voice"]["rate"] == 1.4 and saved()["settings"]["voice"]["rate"] == 1.4)
    st, raw = call("/api/settings", {"settings": {"voice": {"rate": 50}}})
    check("out-of-range value is a 400 with a reason", st == 400 and "between" in json.loads(raw)["error"])
    check("unchanged after the failed save", json.loads(call("/api/settings")[1])["settings"]["voice"]["rate"] == 1.4)
    st, raw = call("/api/settings", {"settings": {"persona": {"address": "Boss"}}})
    st, raw = call("/route", {"text": "which brain are you on"})
    check("the very next spoken line uses the new address (no restart)", "Boss" in json.loads(raw)["line"], raw.decode()[:120])
    st, raw = call("/route", {"text": "talk faster"})
    check("POST /route spoken setting: confirmed + new settings returned", json.loads(raw)["route"] == "setting" and json.loads(raw)["settings"]["voice"]["rate"] == 1.55)
    st, raw = call("/api/brains", {"action": "update", "name": "uncensored", "model": M_UNC2})
    check("POST /api/brains update", st == 200 and [b for b in json.loads(raw)["brains"] if b["name"] == "uncensored"][0]["model"] == M_UNC2)
    st, raw = call("/api/brains", {"action": "update", "name": "uncensored", "model": "nope-9"})
    check("model outside the live list is refused", st == 400)
    st, raw = call("/api/brains", {"action": "use", "name": "uncensored"})
    check("brain 'use now'", st == 200 and json.loads(raw)["result"]["brain"] == "uncensored" and json.loads(call("/api/state")[1])["model"] == M_UNC2)
    # guards
    check("foreign Origin is refused (cross-site POST)", call("/api/settings", {"settings": {"voice": {"rate": 1.0}}}, {"Origin": "http://evil.example"})[0] == 403)
    check("foreign Origin is refused on GET", call("/api/settings", None, {"Origin": "https://evil.example"})[0] == 403)
    check("same Origin is accepted", call("/api/settings", None, {"Origin": BASE})[0] == 200)
    check("wrong Host header is refused", call("/api/settings", None, {"Host": "evil.example"})[0] == 403)
    check("unknown API route", call("/api/nothing", {})[0] == 404)
    # export/import over HTTP
    st, raw = call("/api/export")
    check("export over HTTP has no keys", st == 200 and KEY not in raw.decode() and json.loads(raw)["settings"]["persona"]["address"] == "Boss")
    exp = json.loads(raw)
    check("reset over HTTP", call("/api/reset", {})[0] == 200 and json.loads(call("/api/settings")[1])["settings"]["persona"]["address"] == "sir")
    check("import over HTTP", call("/api/import", exp)[0] == 200 and json.loads(call("/api/settings")[1])["settings"]["persona"]["address"] == "Boss")
    # start with windows: on, check, off
    st, raw = call("/api/settings", {"settings": {"server": {"start_with_windows": True}}})
    lnk = server.STARTUP_LNK
    check("start with Windows ON creates the Startup shortcut", st == 200 and os.path.isfile(lnk), raw.decode()[:100])
    st, raw = call("/api/settings", {"settings": {"server": {"start_with_windows": False}}})
    check("start with Windows OFF removes it", st == 200 and not os.path.isfile(lnk))
    # notes folder: validation and the read-only guarantee
    check("notes folder must exist", call("/api/settings", {"notes_dir": os.path.join(TMP, "missing")})[0] == 400)
    vault = json.loads(call("/api/settings")[1])["notes_dir"]
    check("captures folder cannot be inside the notes folder", call("/api/settings", {"settings": {"notes": {"captures_dir": os.path.join(vault, "caps")}}})[0] == 400 and not os.path.exists(os.path.join(vault, "caps")))
    # re-index first with the default captures folder (rewrites the shared graph files with identical content), then a custom captures folder
    st, raw = call("/api/reindex", {})
    n_default = json.loads(raw)["notes"]
    check("re-index returns counts", st == 200 and n_default >= 20, raw.decode()[:100])
    capdir = os.path.join(TMP, "caps")
    st, raw = call("/api/settings", {"settings": {"notes": {"captures_dir": capdir}}})
    check("custom captures folder is created", st == 200 and os.path.isdir(capdir))
    call("/api/settings", {"settings": {"notes": {"captures_dir": ""}}})
    call("/api/reindex", {})  # leave the shared graph files as they were
finally:
    proc.terminate()
    try:
        proc.wait(10)
    except Exception:
        proc.kill()
    if os.path.isfile(server.STARTUP_LNK) and "jarvis-test" in str(TMP):
        pass
shutil.rmtree(TMP, ignore_errors=True)
print(f"{total - fails} pass, {fails} fail")
sys.exit(1 if fails else 0)
