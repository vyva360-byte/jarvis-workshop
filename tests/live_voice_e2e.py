"""REAL end-to-end check of the live voice (costs a few seconds of Azure realtime audio). Run: python tests/live_voice_e2e.py
A test server (temp config, port 4794) and headless Chrome whose microphone is a WAV made with Azure TTS.
Case 1: small talk, answered by the live voice itself. Case 2: a question the live voice must hand to the brain tool (-> /chat).
Case 3: a spoken route ("which brain are you on") goes to the route, not the live voice."""
import json, os, subprocess, sys, tempfile, time, urllib.request, wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _env import BRAINS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jarvis-live-e2e-")
PORT = 4794
CFG = os.path.join(TMP, "config.json")
json.dump({"boot_brain": "normal", "port": PORT, "notes_dir": os.path.join(ROOT, "sample-notes"),
           "brains": BRAINS,
           "settings": {"actions": {"enabled": True}}}, open(CFG, "w"))
sys.path.insert(0, ROOT)


def wav(text, path):
    import server
    key, region = server.azure_creds()
    ssml = f"<speak version='1.0' xml:lang='en-US'><voice name='en-US-GuyNeural'>{text}</voice></speak>"
    req = urllib.request.Request(f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1", data=ssml.encode(),
                                 headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": "riff-48khz-16bit-mono-pcm"})
    data = urllib.request.urlopen(req, timeout=20).read()
    src = os.path.join(TMP, "raw.wav")
    open(src, "wb").write(data)
    with wave.open(src) as w:
        frames, rate = w.readframes(w.getnframes()), w.getframerate()
    with wave.open(path, "wb") as o:   # 1.5 s silence, the sentence, 6 s silence
        o.setnchannels(1); o.setsampwidth(2); o.setframerate(rate)
        o.writeframes(b"\0\0" * int(rate * 1.5) + frames + b"\0\0" * rate * 6)


CASES = [("Jarvis, how are you feeling tonight?", "live"),
         ("Jarvis, how many background jobs are you running right now? Check properly.", "brain"),
         ("Which brain are you on?", "route")]

srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=dict(os.environ, JARVIS_CONFIG=CFG, JARVIS_JOBS_DIR=os.path.join(TMP, "jobs")),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
fails = 0
try:
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=2); break
        except Exception:
            time.sleep(0.5)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        for text, want in CASES:
            path = os.path.join(TMP, f"{want}.wav")
            wav(text, path)
            b = p.chromium.launch(channel="chrome", headless=True, args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                                                         f"--use-file-for-fake-audio-capture={path}%noloop", "--autoplay-policy=no-user-gesture-required"])
            pg = b.new_context(permissions=["microphone"]).new_page()
            log = []
            pg.on("console", lambda m: log.append(m.text))
            pg.goto(f"http://127.0.0.1:{PORT}/")
            pg.wait_for_function("window.__jarvis && document.getElementById('badge').textContent.length > 3")
            pg.evaluate("""() => { window.__ev = []; const rt = window.__jarvis.rt; const orig = RTCDataChannel.prototype.send;
                            const t0 = performance.now(); window.__t0 = t0;
                            setInterval(() => { if (rt.dc && !rt.dc.__w) { rt.dc.__w = 1; rt.dc.addEventListener('message', m => { const e = JSON.parse(m.data); window.__ev.push([Math.round(performance.now() - t0), e.type, e.transcript || (e.response && e.response.status) || '']); }); } }, 20); }""")
            pg.mouse.click(5, 300)
            t0 = time.time()
            pg.click("#mic")
            ok = False
            deadline = time.time() + 60
            while time.time() < deadline:
                st = pg.evaluate("() => ({answer: document.getElementById('answer').textContent, badge: document.getElementById('badge').textContent, status: document.getElementById('status').textContent, ev: window.__ev, on: window.__jarvis.rt.on})")
                types = [e[1] for e in st["ev"]]
                if want == "live" and "response.done" in types and st["answer"] and "output_audio_buffer.stopped" in types:
                    ok = st["badge"].startswith("gpt-realtime"); break
                # text-only live session (a VoiceStudio voice is chosen): the live engine answers, the Jarvis voice says it
                utt = pg.evaluate("() => window.__lastUtt || null")
                if want == "live" and "response.done" in types and st["answer"] and utt and str(utt.get("voice", "")).startswith("vs:") and st["answer"][:20] in utt.get("text", ""):
                    ok = st["badge"].startswith("gpt-realtime") and pg.evaluate("() => window.__rtInfo && window.__rtInfo.text_only === true"); break
                if want == "brain" and pg.evaluate("() => !!window.__lastBrain") and st["badge"].startswith("claude") and st["answer"] == pg.evaluate("() => window.__lastBrain.answer"):
                    ok = True; break
                if want == "route" and "brain" in st["answer"].lower() and "normal" in st["answer"].lower():
                    ok = True; break
                time.sleep(0.25)
            took = round(time.time() - t0, 1)
            heard = next((e[2] for e in st["ev"] if e[1] == "conversation.item.input_audio_transcription.completed"), "")
            audio = next((e[0] for e in st["ev"] if e[1] == "output_audio_buffer.started"), None)
            stop = max((e[0] for e in st["ev"] if e[1] == "input_audio_buffer.speech_stopped" and (audio is None or e[0] < audio)), default=None)
            fails += 0 if ok else 1
            print(("PASS " if ok else "FAIL ") + f"{want}: heard {heard!r} -> {st['answer'][:110]!r} badge={st['badge']} "
                  f"voice-after-you-stop={(audio - stop) / 1000 if audio and stop else None}s connected={st['on']} total={took}s")
            if not ok:
                print("   events:", st["ev"][-25:], "\n   console:", log[-8:], "\n   status:", st["status"])
            b.close()
finally:
    srv.terminate()
print("live voice e2e:", "all passed" if not fails else f"{fails} failed")
sys.exit(1 if fails else 0)
