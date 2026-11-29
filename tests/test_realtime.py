"""Live voice + brain fallback tests. Run: python tests/test_realtime.py
Uses a TEMP config and local MOCKS of the proxy (streaming chat) and of Azure realtime, so no real model call and no cost.
Covers: first-token fallback (slow model -> backup, badge model is the one that answered), streamed tool calls,
persona placeholders, the /api/realtime/connect handshake (key never reaches the page), /api/realtime/log, /route dry run."""
import json, os, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jarvis-rt-test-")
CFG = os.path.join(TMP, "config.json")
RTKEY = os.path.join(TMP, "azure-realtime.json")
SECRET = "rt-test-key-not-real-0123456789"
PORT, MOCK = 4796, 4795
json.dump({"boot_brain": "normal", "port": PORT, "notes_dir": os.path.join(ROOT, "sample-notes"),
           "brains": {"normal": {"provider": "openai", "base_url": f"http://127.0.0.1:{MOCK}/v1", "model": "slow-model", "fallback": "fast-model", "api_key": "sk-local"},
                      "uncensored": {"provider": "openai", "base_url": f"http://127.0.0.1:{MOCK}/v1", "model": "fast-model", "api_key": "sk-local"}}}, open(CFG, "w"))
json.dump({"endpoint": "https://example-res.openai.azure.com", "key": SECRET, "deployment": "gpt-realtime-2.1"}, open(RTKEY, "w"))
SEEN = []


def sse(chunks):
    return b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"


class Mock(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        SEEN.append({"path": self.path, "auth": self.headers.get("Authorization"), "key": self.headers.get("api-key"), "body": raw.decode(errors="replace")})
        if self.path.endswith("/realtime/client_secrets"):
            out = json.dumps({"value": "ek_test", "expires_at": 0}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out); return
        if self.path.endswith("/realtime/calls"):
            out = b"v=0\r\no=answer\r\n"
            self.send_response(201); self.send_header("Content-Type", "application/sdp"); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out); return
        body = json.loads(raw)
        model = body["model"]
        if model == "slow-model":
            time.sleep(6)   # never produces a first token inside the 4 s window
        if model == "broken-model":
            self.send_response(500); self.send_header("Content-Length", "0"); self.end_headers(); return
        if body.get("tools") and "make a file" in json.dumps(body["messages"][-1]):
            chunks = [{"model": model, "choices": [{"delta": {"content": "Making it, sir."}}]},
                      {"model": model, "choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "list_jobs", "arguments": ""}}]}}]},
                      {"model": model, "choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]}}]}]
        else:
            chunks = [{"model": model + "-v1", "choices": [{"delta": {"content": "[CHAT] Hello "}}]}, {"model": model + "-v1", "choices": [{"delta": {"content": "from " + model + "."}}]}]
        out = sse(chunks)
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Content-Length", str(len(out))); self.end_headers()
        try:
            self.wfile.write(out)
        except OSError:
            pass


mock = ThreadingHTTPServer(("127.0.0.1", MOCK), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()
os.environ.update(JARVIS_CONFIG=CFG, JARVIS_REALTIME_KEY_FILE=RTKEY)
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
server.realtime_creds = (lambda orig: (lambda: dict(orig(), endpoint=f"http://127.0.0.1:{MOCK}") if orig() else None))(server.realtime_creds)
server.STATE["cfg"]["settings"] = {"actions": {"enabled": False}}

# ---- first-token fallback
t0 = time.time()
ans = server.send_to_brain("normal", "sys", [{"role": "user", "content": "hi"}])
dt = time.time() - t0
check("slow model abandoned after ~4 s, backup answers", "from fast-model" in ans and 3.5 < dt < 5.5, f"{dt:.1f}s {ans!r}")
check("badge model is the one that really answered", server.STATE["last_reply_model"] == "fast-model-v1", server.STATE.get("last_reply_model"))
t0 = time.time()
r = server.chat("hello there")
check("/chat on the normal brain reports the backup model", r["model"] == "fast-model-v1" and "from fast-model" in r["answer"], json.dumps(r)[:200])
check("after a stall the backup answers at once (no second 4 s wait)", time.time() - t0 < 2, f"{time.time() - t0:.1f}s")
server.STATE["benched"].clear()
server.brains()["normal"]["model"] = "broken-model"
ans = server.send_to_brain("normal", "sys", [{"role": "user", "content": "hi"}])
check("a failing model also falls through to the backup", "from fast-model" in ans)
server.brains()["normal"]["model"] = "fast-model"; server.brains()["normal"].pop("fallback")
t0 = time.time(); server.send_to_brain("normal", "sys", [{"role": "user", "content": "hi"}])
check("no backup set: one direct call", time.time() - t0 < 2)

# ---- streamed tool calls
msg = server._request_tools(server.brains()["uncensored"], "sys", [{"role": "user", "content": "make a file"}], [{"type": "function", "function": {"name": "list_jobs", "parameters": {}}}])
tc = (msg.get("tool_calls") or [{}])[0]
check("streamed tool call is reassembled", msg["content"] == "Making it, sir." and tc.get("id") == "c1" and tc["function"]["name"] == "list_jobs" and tc["function"]["arguments"] == "{}", json.dumps(msg))
last = json.loads(SEEN[-1]["body"])
check("requests are streamed", last.get("stream") is True)
server._request_tools(server.brains()["uncensored"], "sys", [{"role": "user", "content": "x"}], [])
check("an empty tool list is not sent (forces words)", "tools" not in json.loads(SEEN[-1]["body"]))

# ---- persona placeholders
server.apply_patch({"settings": {"persona": {"name": "Friday", "address": "Boss", "prompt": "You are {Jarvis}. Call me {Sir}. Also {name} / {address} / {JARVIS}."}}})
p = server.persona_text()
check("persona: {Jarvis}/{Sir} and {name}/{address} all filled", p == "You are Friday. Call me Boss. Also Friday / Boss / Friday.", p)

# ---- fallback editable, validated
server.apply_patch({"settings": {"persona": {"prompt": server.PERSONA.strip(), "name": "Jarvis", "address": "sir"}}})
server.live_models = lambda: ["fast-model", "slow-model"]
server.brain_action({"action": "update", "name": "normal", "fallback": "slow-model"})
check("backup model can be set", server.brains()["normal"]["fallback"] == "slow-model")
try:
    server.brain_action({"action": "update", "name": "normal", "fallback": "nope"}); ok = False
except ValueError:
    ok = True
check("backup model must be in the live list", ok)
server.brain_action({"action": "update", "name": "normal", "fallback": ""})
check("backup model can be cleared", "fallback" not in server.brains()["normal"])
check("export keeps the backup, never the key", "sk-local" not in json.dumps(server.export_settings()))

# ---- settings
check("default talking engine is live voice, voice cedar", server.S("voice.engine") == "realtime" and server.S("voice.live_voice") == "cedar")
try:
    server.apply_patch({"settings": {"voice": {"live_voice": "bob"}}}); ok = False
except ValueError:
    ok = True
check("unknown live voice refused", ok)
ps = server.public_settings()
check("settings say live voice is ready and which model, never the key", ps["realtime_ready"] and ps["realtime_model"] == "gpt-realtime-2.1" and SECRET not in json.dumps(ps))

# ---- session config
server.STATE["history"] = [{"role": "user", "content": "my cat is called Biscuit"}, {"role": "assistant", "content": "Noted."}]
sc = server.realtime_session_config()
check("session: persona + brain tool + recent history + no auto reply", "dry, impeccably polite" in sc["instructions"] and sc["tools"][0]["name"] == "brain"
      and "Biscuit" in sc["instructions"] and sc["audio"]["input"]["turn_detection"]["create_response"] is False and sc["audio"]["output"]["voice"] == "cedar")

# ---- HTTP
srv = ThreadingHTTPServer(("127.0.0.1", PORT), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()


def post(path, body, origin=None):
    h = {"Content-Type": "application/json", "Host": f"127.0.0.1:{PORT}"}
    if origin:
        h["Origin"] = origin
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=json.dumps(body).encode(), headers=h)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as ex:
        return ex.code, ex.read().decode()


SEEN.clear()
st, out = post("/api/realtime/connect", {"sdp": "v=0\r\no=offer\r\n"})
j = json.loads(out) if st == 200 else {}
check("connect: SDP answer comes back with the model", st == 200 and j.get("sdp", "").startswith("v=0") and j.get("model") == "gpt-realtime-2.1", out[:200])
check("connect: neither key nor token reaches the page", SECRET not in out and "ek_test" not in out)
check("connect: key used for the token, token used for the call", SEEN[0]["key"] == SECRET and SEEN[1]["auth"] == "Bearer ek_test" and SEEN[1]["key"] is None)
check("connect: session sent with the brain tool", json.loads(SEEN[0]["body"])["session"]["tools"][0]["name"] == "brain")
st, _ = post("/api/realtime/connect", {"sdp": "hello"})
check("connect: junk SDP refused", st == 400)
st, _ = post("/api/realtime/connect", {"sdp": "v=0\r\n"}, origin="https://evil.example")
check("connect: foreign page refused", st == 403)
server.STATE["history"] = []
st, _ = post("/api/realtime/log", {"user": "how are you", "assistant": "Splendid, sir."})
check("log: live-voice turn joins the shared history", st == 200 and server.STATE["history"][-1]["content"] == "Splendid, sir.")
st, out = post("/route", {"text": "switch to your uncensored brain", "dry": True})
check("route dry run: matches without swapping", json.loads(out)["route"] == "uncensored" and server.STATE["brain"] == "normal", out)
st, out = post("/route", {"text": "how are you today", "dry": True})
check("route dry run: small talk is not a route", json.loads(out)["route"] is None)
for p in ("/azure-realtime.json", "/../azure-realtime.json", "/%2e%2e/azure-realtime.json"):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{p}", headers={"Host": f"127.0.0.1:{PORT}"})
    try:
        urllib.request.urlopen(req, timeout=5); served = True
    except urllib.error.HTTPError:
        served = False
    check("key file not served: " + p, not served)
server.realtime_creds = lambda: None
st, out = post("/api/realtime/connect", {"sdp": "v=0\r\n"})
check("connect without a key file: 503, page falls back to the old voice", st == 503)

# ---- streaming: sentences are spoken while the brain is still writing
sp = server.Speaker("sp1")
for piece in ["[CH", "AT] Good evening, sir. The weather ", "is fine today! And Mr. Smith ", "called twice", "."]:
    sp.feed(piece)
mid = [e["text"] for e in server.turn_poll("sp1")["events"]]
sp.flush()
said = [e["text"] for e in server.turn_poll("sp1")["events"]]
check("speaker: tag stripped, whole sentences emitted as they complete", mid == ["Good evening, sir. The weather is fine today!"], mid)
check("speaker: the rest is spoken at the end, short 'Mr.' not split off", said[-1] == "And Mr. Smith called twice." and len(said) == 2, said)
check("speaker: events are marked as streamed", all(e.get("stream") for e in server.turn_poll("sp1")["events"]))

t0 = time.time()
threading.Timer(0.5, lambda: server.turn_event("lp1", "say", "hello")).start()
p = server.turn_poll("lp1", 0, wait=5)
check("long poll returns the moment an event arrives", p["events"] and 0.3 < time.time() - t0 < 2, f"{time.time() - t0:.2f}s")
t0 = time.time()
threading.Timer(0.4, lambda: server.turn_done("lp1")).start()
p = server.turn_poll("lp1", 1, wait=5)
check("long poll returns when the turn ends", p["done"] and time.time() - t0 < 2)
t0 = time.time(); server.turn_poll("lp-none", 0, wait=0.5)
check("long poll gives up after its wait", 0.4 < time.time() - t0 < 1.5)

server.brains()["normal"]["model"] = "fast-model"
st, out = post("/chat", {"text": "hello there", "turn": "st1", "stream": True})
j = json.loads(out)
ev = server.turn_poll("st1")
check("/chat stream: answer streamed and marked so the page does not repeat it", st == 200 and j.get("streamed") is True and ev["done"]
      and [e["text"] for e in ev["events"]] == ["Hello from fast-model."], (out[:200], ev))
st, out = post("/chat", {"text": "hello again", "turn": "st2"})
check("/chat without stream: no streamed flag, nothing pre-spoken", st == 200 and not json.loads(out).get("streamed") and not server.turn_poll("st2")["events"])
req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/turn?id=lp1&since=0&wait=2", headers={"Host": f"127.0.0.1:{PORT}"})
check("GET /api/turn with wait works over HTTP", json.loads(urllib.request.urlopen(req, timeout=5).read())["done"] is True)
req = urllib.request.Request(f"http://127.0.0.1:{PORT}/graph-data.js", headers={"Host": f"127.0.0.1:{PORT}", "Sec-Fetch-Site": "cross-site"})
try:
    urllib.request.urlopen(req, timeout=5); blocked = False
except urllib.error.HTTPError as ex:
    blocked = ex.code == 403
check("another website cannot load our files with a script tag", blocked)
req = urllib.request.Request(f"http://127.0.0.1:{PORT}/index.html", headers={"Host": f"127.0.0.1:{PORT}", "Sec-Fetch-Site": "same-origin"})
check("our own page still loads its files", urllib.request.urlopen(req, timeout=5).status == 200)
req = urllib.request.Request(f"http://127.0.0.1:{PORT}/chat", data=b"{}", headers={"Host": f"127.0.0.1:{PORT}", "Content-Type": "application/json", "Content-Length": "-5"})
try:
    urllib.request.urlopen(req, timeout=5); code = 200
except urllib.error.HTTPError as ex:
    code = ex.code
check("a bad Content-Length is refused", code == 413, code)

srv.shutdown()
print(f"\n{total - fails}/{total} passed")
sys.exit(1 if fails else 0)
