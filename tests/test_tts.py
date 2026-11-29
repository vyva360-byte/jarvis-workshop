"""Azure voice tests. Run: python tests/test_tts.py
Uses a TEMP config and a local MOCK of the Azure endpoint (JARVIS_AZURE_TTS_URL), so no real Azure call and no cost.
Part 1: SSML, voice picking, spoken voice commands. Part 2: the /api/tts HTTP route, its guards and the failure statuses
(the browser falls back to its own voice on any non-200; that half is in tests/browser_tts_test.js)."""
import json, os, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jarvis-tts-test-")
CFG = os.path.join(TMP, "config.json")
KEYFILE = os.path.join(TMP, "azure-speech.json")
SECRET = "test-key-not-real-0123456789"
json.dump({"boot_brain": "normal", "port": 4798, "notes_dir": os.path.join(ROOT, "sample-notes"),
           "brains": {"normal": {"provider": "openai", "base_url": "http://127.0.0.1:4000/v1", "model": "m", "api_key": "sk-local"}}}, open(CFG, "w"))
json.dump({"key": SECRET, "region": "eastus"}, open(KEYFILE, "w"))

SEEN = []
MODE = {"status": 200}


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        SEEN.append({"body": self.rfile.read(n).decode(), "key": self.headers.get("Ocp-Apim-Subscription-Key"), "ct": self.headers.get("Content-Type"),
                     "fmt": self.headers.get("X-Microsoft-OutputFormat")})
        if MODE["status"] != 200:
            self.send_response(MODE["status"]); self.send_header("Content-Length", "0"); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", "audio/mpeg"); self.send_header("Content-Length", "6"); self.end_headers(); self.wfile.write(b"ID3fak")


mock = HTTPServer(("127.0.0.1", 4797), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()
MOCK_URL = "http://127.0.0.1:4797/v1"
os.environ.update(JARVIS_CONFIG=CFG, JARVIS_AZURE_KEY_FILE=KEYFILE, JARVIS_AZURE_TTS_URL=MOCK_URL)
os.environ.pop("AZURE_SPEECH_KEY", None)
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import server

fails = total = 0


def check(label, ok, extra=""):
    global fails, total
    total += 1
    fails += 0 if ok else 1
    print(("PASS " if ok else "FAIL ") + label + (f"  [{extra}]" if extra and not ok else ""))


server.init()

# ---------------------------------------------------------------- part 1
check("default voice is the browser's own (nothing to install)", server.S("voice.name") == "")
check("every offered Azure voice is en-GB", all(v.startswith("en-GB-") for v in server.AZURE_VOICES) and "en-GB-ThomasNeural" in server.AZURE_VOICES)
s = server.build_ssml("Good evening, sir & <madam>.", "en-GB-RyanNeural")
check("SSML: voice, tuning, escaped text", "<voice name='en-GB-RyanNeural'>" in s and "rate='+4%' pitch='-4%'" in s and "sir &amp; &lt;madam&gt;" in s, s)
check("SSML: style only when the voice has it", "express-as style='chat'" in server.build_ssml("x", "en-GB-RyanNeural", "chat") and "express-as" not in server.build_ssml("x", "en-GB-ThomasNeural", "chat"))
check("SSML: Settings speed and pitch multiply on top", "rate='+19%' pitch='-14%'" in server.build_ssml("x", "en-GB-RyanNeural", "", 1.15, 0.8), server.build_ssml("x", "en-GB-RyanNeural", "", 1.15, 0.8))
check("SSML: extreme settings are clamped", "rate='+100%'" in server.build_ssml("x", "en-GB-RyanNeural", "", 3.0, 1.0) and "pitch='-50%'" in server.build_ssml("x", "en-GB-RyanNeural", "", 1.0, 0.0))
check("SSML: HD voice gets no prosody", "prosody" not in server.build_ssml("x", "en-GB-Ryan:DragonHDLatestNeural"))

JV = "vs:" + server.VS_DEFAULT if server.voicestudio_voices() and server.VS_DEFAULT in server.voicestudio_voices() else "azure:en-GB-RyanNeural"
for phrase, want in [("use the Jarvis voice", JV), ("Jarvis, switch to your Jarvis voice", JV),
                     ("change your voice to Thomas", "azure:en-GB-ThomasNeural"), ("use the Alfie voice", "azure:en-GB-AlfieNeural"),
                     ("use the Ryan HD voice", "azure:en-GB-Ryan:DragonHDLatestNeural"), ("use your old voice", ""), ("go back to your old voice", ""),
                     ("switch back to your old voice please", "")]:
    r = server.handle_route(phrase)
    check(f"spoken: {phrase!r} -> {want!r}", r and r["changed"] and server.S("voice.name") == want and r["line"], r)
r = server.handle_route("use the Jarvis voice")
check("spoken Jarvis voice confirms with no missing-key warning", "key is missing" not in r["line"], r["line"])
r = server.handle_route("change your voice to Sonia")
check("a non-Azure name still goes to the browser to resolve", r["route"] == "voice_name" and r["name"] == "Sonia")
for phrase in ["what is the old voice like", "tell me about your voice", "the Jarvis voice is great", "I want to use the new voice of the company today", "switch to your old brain"]:
    r = server.match_route(phrase)
    check(f"not hijacked: {phrase!r}", r is None or r[0] not in ("voice_old", "voice_jarvis"), r)
try:
    server.apply_patch({"settings": {"voice": {"name": "azure:en-GB-NobodyNeural"}}}); ok = False
except ValueError:
    ok = True
check("unknown Azure voice is refused, setting unchanged", ok and server.S("voice.name") == JV)
try:
    server.apply_patch({"settings": {"voice": {"style": "angry"}}}); ok = False
except ValueError:
    ok = True
check("unknown style is refused", ok)

# synth against the mock
server.apply_patch({"settings": {"voice": {"name": "azure:en-GB-RyanNeural"}}})
SEEN.clear()
data = server.synth_azure("Good evening, sir.")
check("synth returns the audio bytes", data == b"ID3fak")
check("synth sends key, SSML type and mp3 format", SEEN[0]["key"] == SECRET and SEEN[0]["ct"] == "application/ssml+xml" and SEEN[0]["fmt"].endswith("mp3"), SEEN[0])
for status in (401, 500, 429):
    MODE["status"] = status
    try:
        server.synth_azure("x"); ok = False
    except server.TTSError as ex:
        ok = ex.status == 502 and str(status) in str(ex)
    check(f"Azure answering {status} -> TTSError 502", ok)
MODE["status"] = 200
server.AZURE_URL_OVERRIDE = "http://127.0.0.1:1/v1"
try:
    server.synth_azure("x"); ok = False
except server.TTSError as ex:
    ok = ex.status == 502
check("Azure unreachable -> TTSError 502", ok)
server.AZURE_URL_OVERRIDE = MOCK_URL
for bad, code in [("", 400), ("   ", 400), ("x" * 1500, 400)]:
    try:
        server.synth_azure(bad); ok = False
    except server.TTSError as ex:
        ok = ex.status == code
    check(f"bad text refused ({len(bad)} chars)", ok)
server.AZURE_KEY_FILE = os.path.join(TMP, "missing.json")
try:
    server.synth_azure("x"); ok = False
except server.TTSError as ex:
    ok = ex.status == 503
check("no key configured -> TTSError 503", ok)
check("public settings report azure_ready false then no key leak", server.public_settings()["azure_ready"] is False and SECRET not in json.dumps(server.public_settings()))
server.AZURE_KEY_FILE = KEYFILE
check("public settings list the voices and say ready", server.public_settings()["azure_ready"] is True and len(server.public_settings()["azure_voices"]) == len(server.AZURE_VOICES) and SECRET not in json.dumps(server.public_settings()))
check("export never contains the key", SECRET not in json.dumps(server.export_settings()))

# ---------------------------------------------------------------- part 2: the HTTP route on its own server
env = dict(os.environ, JARVIS_CONFIG=CFG)
proc = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
BASE = "http://127.0.0.1:4798"


def call(path, body=None, headers=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as ex:
        return ex.code, ex.headers.get("Content-Type"), ex.read()


try:
    for _ in range(60):
        try:
            call("/api/state"); break
        except Exception:
            time.sleep(0.5)
    st, ct, raw = call("/api/tts", {"text": "Good evening, sir."})
    check("POST /api/tts returns audio/mpeg bytes", st == 200 and ct == "audio/mpeg" and raw == b"ID3fak", (st, ct))
    check("the key is not in the response", SECRET.encode() not in raw)
    SEEN.clear()
    st, ct, raw = call("/api/tts", {"text": "Hello.", "voice": "azure:en-GB-ThomasNeural", "rate": 1.2, "pitch": 1.0})
    check("voice and rate from the request reach the SSML", st == 200 and "en-GB-ThomasNeural" in SEEN[0]["body"] and "+24%" in SEEN[0]["body"], SEEN)
    st, ct, raw = call("/api/tts", {"text": "Hello.", "voice": "azure:en-GB-NobodyNeural"})
    check("unknown Azure voice in the request -> 400", st == 400, st)
    st, ct, raw = call("/api/tts", {"text": "Hello.", "voice": "Microsoft Sonia"})
    check("a browser voice name in the request uses the default Azure voice", st == 200 and "en-GB-RyanNeural" in SEEN[-1]["body"], SEEN[-1:])
    st, ct, raw = call("/api/tts", {"text": ""})
    check("empty text -> 400", st == 400)
    MODE["status"] = 500
    st, ct, raw = call("/api/tts", {"text": "Hello."})
    check("Azure failing -> 502 JSON (browser falls back)", st == 502 and "json" in (ct or "") and b"azure said 500" in raw and SECRET.encode() not in raw, (st, raw))
    MODE["status"] = 200
    st, ct, raw = call("/api/tts", {"text": "x"}, {"Origin": "http://evil.example"})
    check("foreign Origin refused (another website cannot spend the Azure quota)", st == 403)
    st, ct, raw = call("/api/tts", {"text": "x"}, {"Host": "evil.example"})
    check("wrong Host refused", st == 403)
    st, ct, raw = call("/api/tts")
    check("GET /api/tts is not a route", st in (404, 405) or st == 403 or st == 501, st)
    for p in ("/azure-speech.json", "/../azure-speech.json", "/%2e%2e/azure-speech.json", "/config.json"):
        st, ct, raw = call(p)
        check(f"key file not served: {p}", st in (403, 404) and SECRET.encode() not in raw, st)
    st, ct, raw = call("/api/settings")
    j = json.loads(raw)
    check("GET /api/settings carries azure_ready and the voice list, no key", j["azure_ready"] is True and j["azure_voices"] and SECRET not in raw.decode())
finally:
    proc.kill()
    mock.shutdown()

print(f"\n{total - fails} pass, {fails} fail")
sys.exit(1 if fails else 0)
