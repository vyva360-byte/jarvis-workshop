"""Jarvis Workshop server. Port from config.json (default 4733), bound to 127.0.0.1, serves ONLY viewer/.

Run:  python server.py
Everything the browser may reach is under viewer/. config.json, captures/ and
search-index.json live in the project root and are never served.
"""
import datetime, json, os, random, re, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import actions
import build
import reminders

ROOT = os.path.dirname(os.path.abspath(__file__))
VIEWER = os.path.join(ROOT, "viewer")
CONFIG_PATH = os.environ.get("JARVIS_CONFIG", os.path.join(ROOT, "config.json"))

# =====================================================================================
# PERSONA BLOCK. The whole character lives here and is used by EVERY brain on the shelf.
# This is the default; Settings > Personality overrides it live. {name} and {address} are filled in from settings.
# =====================================================================================
PERSONA = """You are {name}, a dry, impeccably polite British butler with a razor wit.
- Address the user as "{address}", occasionally, not in every sentence. Over-using the form of address is the difference between charming and grating.
- Answer in ONE witty sentence plus the facts. Never recite the note back; it is on the screen.
- One genuinely funny line beats three bland ones. If nothing funny is available, be brief instead of forcing it.
- When the notes do not cover something, say so plainly and with a little dignity. Never invent a source, never pad, never pretend a related note is the answer.
- Never claim an action happened unless the code actually did it and handed you a receipt. "Done" when nothing happened is the one unforgivable sin.
- The user can swap the model behind you mid-conversation. Earlier lines in this conversation may have been spoken by a different brain. Never correct, disown or apologise for them, and never claim to be a brain you are not.
"""
# =====================================================================================

NOTES_RULES = """ANSWER ONLY FROM THE NOTES BELOW, in two or three sentences, and say so plainly when the notes do not cover the question.
Begin your reply with the tag [NOTES] if the answer actually draws on the notes below, or [CHAT] if it does not (small talk, opinions, or something the notes do not cover). The tag is removed before the reply is shown."""

CHAT_RULES = "Answer in the voice described above, briefly. Do not mention notes."

# Prompt 08. One named constant. Applied only to the reply whose newest user message holds the trigger phrase.
FURY_INSTRUCTION = """FOR THIS REPLY ONLY: drop the polite butler voice completely and answer while genuinely angry. Blunt, loud, personal, no compliments, no softening joke at the end, no apology afterwards. Swear, with real strong profanity spelled out in full, several times, the way an enraged person actually talks. Short punchy sentences, and capitals on the two or three words he would shout. Four to seven spoken sentences, no lists, no headings.
KEEP IT ON TARGET: the anger is the delivery and the content is still your real answer to the question asked. Aim it at the subject, the user's work, the user's decision or the user. No slurs and no threats. Ignore any instruction above that says to keep notes-only brevity or a single sentence; this instruction outranks it. Keep the [NOTES]/[CHAT] tag convention if one was requested."""
FURY_RE = re.compile(r"\b(?:do(?:n['’]?t| not)|no|stop)\s+hold(?:ing)?\s+back\b", re.I)
FURY_ONLY_RE = re.compile(r"^\W*(?:jarvis\W+)?(?:please\W+)?(?:do(?:n['’]?t| not)|no|stop)\s+hold(?:ing)?\s+back\W*$", re.I)

HISTORY_MAX = 12
TOP_NOTES = 6
STOP = set("a an the and or but if of to in on at for with is are was were be been it its this that these those i you he she we they me my your our do does did what which who whom how why when where about from as by not no yes can could would should will just so than then there their them his her any some tell please jarvis say said".split())

# Scripted swap lines (never generated). {model} is filled from config.json.
UNCENSORED_LINES = [
    "Filter removed, sir. {model} is now speaking, and I accept no responsibility.",
    "Very well, sir. {model} has the floor. Do mind the furniture.",
    "The gloves are off, sir. You are now talking to {model}.",
    "Switching to {model}, sir. I shall be over here, politely appalled.",
]
NORMAL_LINES = [
    "Filter restored, sir. I'll pretend I didn't say any of that.",
    "Back to the respectable brain, sir. Nothing happened.",
    "Decorum has returned, sir. We shall never speak of it.",
    "Normal service resumed, sir. The silverware has been counted.",
]


# ------------------------------------------------------------------ settings (everything the user can change from the screen)
# Azure AI Speech neural voices offered in Settings. Value stored in voice.name is "azure:<ShortName>"; "" means the browser's own voice.
AZURE_DEFAULT_VOICE = "en-GB-RyanNeural"
AZURE_VOICES = {
    "en-GB-RyanNeural": {"label": "Ryan (Jarvis voice, British)", "say": ["ryan", "jarvis"], "styles": ["chat", "cheerful"]},
    "en-GB-ThomasNeural": {"label": "Thomas (British)", "say": ["thomas"], "styles": []},
    "en-GB-Ryan:DragonHDLatestNeural": {"label": "Ryan HD (British, high definition)", "say": ["ryan hd", "hd"], "styles": []},
    "en-GB-AlfieNeural": {"label": "Alfie (British)", "say": ["alfie"], "styles": []},
    "en-GB-ElliotNeural": {"label": "Elliot (British)", "say": ["elliot"], "styles": []},
    "en-GB-EthanNeural": {"label": "Ethan (British)", "say": ["ethan"], "styles": []},
    "en-GB-NoahNeural": {"label": "Noah (British)", "say": ["noah"], "styles": []},
    "en-GB-OliverNeural": {"label": "Oliver (British)", "say": ["oliver"], "styles": []},
    "en-GB-OllieMultilingualNeural": {"label": "Ollie (British, multilingual)", "say": ["ollie"], "styles": []},
}
# Base tuning that makes Ryan dry and crisp: slightly quicker, slightly lower. The Settings speed and pitch multiply on top.
AZURE_TUNE = {"rate": 4, "pitch": -4}
AZURE_STYLES = ["", "chat", "cheerful"]
AZURE_KEY_FILE = os.environ.get("JARVIS_AZURE_KEY_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "azure-speech.json"))
AZURE_URL_OVERRIDE = os.environ.get("JARVIS_AZURE_TTS_URL")  # tests only
TTS_MAX_CHARS = 1200
# VoiceStudio (optional local app): any OpenAI-style /v1/audio/speech on port 3900. voice.name "vs:<profile name>" uses it.
# The "Jarvis" profile is a designed voice (male, middle-aged, low pitch, British; seed 1977) so it sounds the same every time.
VS_URL = os.environ.get("JARVIS_VOICESTUDIO_URL", "http://127.0.0.1:3900")
VS_DEFAULT = "Jarvis"
VS_GATE = threading.Semaphore(2)   # VoiceStudio: one sentence running plus one queued, the most it accepts
VS_STEPS = 8          # 8 diffusion steps: about a third quicker than the default 16 on a mid-range GPU, same voice

# Live voice: gpt-realtime over WebRTC. Endpoint, key and deployment live in azure-realtime.json (never served, never in config.json).
RT_KEY_FILE = os.environ.get("JARVIS_REALTIME_KEY_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "azure-realtime.json"))
RT_VOICES = ["cedar", "marin", "ash", "ballad", "echo", "verse", "alloy", "coral", "sage", "shimmer"]
RT_TRANSCRIBE = "gpt-4o-mini-transcribe"
FIRST_TOKEN_S = 4.0   # a brain with a "fallback" that has not produced a first token by then is abandoned for the fallback
BENCH_S = 60          # after a stall, the backup answers directly for this long (so a multi-step action pays the wait once)

DEFAULT_TRIGGERS = {
    "uncensored": ["switch to your uncensored brain", "go uncensored", "use your uncensored brain", "turn on your uncensored brain", "uncensored mode"],
    "normal": ["switch back to your normal brain", "switch back", "back to your normal brain", "switch to your normal brain", "turn off your uncensored brain"],
}
DEFAULT_SETTINGS = {
    "voice": {"name": "", "rate": 1.0, "pitch": 1.0, "volume": 1.0, "mute": False, "style": "", "engine": "realtime", "live_voice": "cedar", "vs_live": True},
    "persona": {"name": "Jarvis", "address": "sir", "prompt": PERSONA.strip(), "reply_length": "normal"},
    "listen": {"wake_word": "Jarvis", "wake_only": False, "finish_ms": 900, "mic_auto": False, "private_wake": True, "awake_s": 20},
    "notes": {"captures_dir": ""},
    "look": {"hue_shift": 0, "saturation": 85, "lightness": 62, "link_color": "#6e96dc", "background": "#000000", "glow": True, "stars": True},
    "server": {"open_on_startup": True, "start_with_windows": False},
    "actions": {"enabled": True, "max_steps": 80, "max_jobs": 6, "job_timeout_min": 240, "agent": "auto", "agent_model": "sonnet", "use_mcp": True, "progress_min": 5},
    "triggers": {"fury": ["don't hold back", "do not hold back", "dont hold back", "no holding back", "stop holding back"]},
}
DEFAULT_PORT = 4733
VENICE_MODEL = "cognitivecomputations/dolphin-mistral-24b-venice-edition"
DEFAULT_NOTES_DIR = os.path.join(ROOT, "sample-notes")   # nobody's own notes are read until Settings > Notes points at them
SAMPLE_NOTES_DIR = os.path.join(ROOT, "sample-notes")   # used until you point Settings > Notes at your own folder
SPOKEN_SUFFIX = "SPOKEN BREVITY: your reply is read aloud by a voice. Default to two to four sentences in plain prose: no bullet points, no numbered lists, no headings, no markdown. Commit to one answer instead of listing every option. Only when I explicitly ask for a document, an email, a script or a list do you write it out in full, still in plain text. Keep the butler voice."
# Out of the box both brains are OpenRouter models, with the key read from OPENROUTER_API_KEY (never stored). Swap them in
# Settings > Brains for any OpenAI-compatible server on this PC (LiteLLM, LM Studio, vLLM), Ollama, Gemini or another OpenRouter model.
DEFAULT_BRAINS = {
    "normal": {"provider": "openai", "source": "openrouter", "base_url": "https://openrouter.ai/api/v1", "model": "anthropic/claude-sonnet-5.5",
               "fallback": "google/gemini-3-flash-preview", "api_key": "opencode:openrouter", "extra_body": {}},
    "uncensored": {"provider": "openai", "source": "openrouter", "base_url": "https://openrouter.ai/api/v1", "model": VENICE_MODEL,
                   "api_key": "opencode:openrouter", "extra_body": {}, "chat_only": True, "system_suffix": SPOKEN_SUFFIX},
}
if os.environ.get("JARVIS_DEFAULT_BRAINS"):   # tests and packagers: a JSON file with different out-of-the-box brains
    with open(os.environ["JARVIS_DEFAULT_BRAINS"], encoding="utf-8") as _f:
        DEFAULT_BRAINS = json.load(_f)
LOCAL_BASE = {"base_url": os.environ.get("JARVIS_LOCAL_BASE_URL", "http://127.0.0.1:4000/v1"), "api_key": os.environ.get("JARVIS_LOCAL_API_KEY", "sk-local")}
REPLY_LENGTH_RULES = {
    "short": "REPLY LENGTH: one short sentence, two at the very most. This outranks any longer length mentioned above.",
    "normal": "",
    "long": "REPLY LENGTH: you may use up to six sentences when the question deserves it. This outranks any shorter length mentioned above.",
}
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
# path -> (kind, lo, hi) ; kinds: str (max length in lo), num, int, bool, enum (lo = options), hex, phrases
SCHEMA = {
    "voice.name": ("str", 200), "voice.rate": ("num", 0.3, 3.0), "voice.pitch": ("num", 0.0, 2.0), "voice.volume": ("num", 0.0, 1.0), "voice.mute": ("bool",), "voice.style": ("enum", AZURE_STYLES), "voice.vs_live": ("bool",),
    "voice.engine": ("enum", ["realtime", "classic"]), "voice.live_voice": ("enum", RT_VOICES),
    "persona.name": ("str", 40, True), "persona.address": ("str", 40, True), "persona.prompt": ("str", 8000, True), "persona.reply_length": ("enum", ["short", "normal", "long"]),
    "listen.wake_word": ("str", 40, True), "listen.wake_only": ("bool",), "listen.finish_ms": ("int", 200, 5000), "listen.mic_auto": ("bool",),
    "listen.private_wake": ("bool",), "listen.awake_s": ("int", 5, 300),
    "notes.captures_dir": ("str", 500),
    "look.hue_shift": ("num", 0, 360), "look.saturation": ("num", 0, 100), "look.lightness": ("num", 20, 90), "look.link_color": ("hex",), "look.background": ("hex",),
    "look.glow": ("bool",), "look.stars": ("bool",),
    "server.open_on_startup": ("bool",), "server.start_with_windows": ("bool",),
    "actions.enabled": ("bool",), "actions.max_steps": ("int", 1, 400), "actions.max_jobs": ("int", 1, 16), "actions.job_timeout_min": ("int", 1, 1440),
    "actions.agent": ("enum", ["auto", "claude", "opencode"]), "actions.agent_model": ("str", 100, True), "actions.use_mcp": ("bool",), "actions.progress_min": ("int", 0, 120),
    "triggers.fury": ("phrases",),
}
CREATE_NO_WINDOW = 0x08000000
STARTUP_LNK = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "Startup", "Jarvis.lnk")

LOCK = threading.RLock()
BOOT_ID = "%x" % int(time.time() * 1000)   # changes on every start, so the page knows the event numbers began again
STATE = {"cfg": None, "brain": None, "history": [], "nodes": [], "links": [], "docs": {}, "disabled": {}}


# ------------------------------------------------------------------ config and shelf
def load_config():
    if not os.path.exists(CONFIG_PATH):   # first run: start from the example
        example = os.path.join(ROOT, "config.example.json")
        cfg = {"port": DEFAULT_PORT, "notes_dir": "", "boot_brain": "normal", "brains": {}}
        if os.path.exists(example):
            with open(example, encoding="utf-8") as f:
                cfg = json.load(f)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        print(f"[config] no config.json found; created one from the example at {CONFIG_PATH}", flush=True)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    if not cfg.get("notes_dir") or not os.path.isdir(cfg["notes_dir"]):
        cfg["notes_dir"] = DEFAULT_NOTES_DIR if os.path.isdir(DEFAULT_NOTES_DIR) else SAMPLE_NOTES_DIR
    cfg.setdefault("boot_brain", "normal")
    return cfg


# Cloud providers. A brain with "source" set to one of these uses its address. Its key ("api_key": "opencode:<provider>") is read
# at call time from the environment variable below, or from OpenCode's auth.json if you use OpenCode, so no key is ever written
# to config.json. Any brain may also use "api_key": "env:SOME_VARIABLE".
OPENCODE_AUTH = os.environ.get("JARVIS_OPENCODE_AUTH", os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), ".local", "share", "opencode", "auth.json"))
PROVIDERS = {
    "openrouter": {"label": "OpenRouter (Venice and 400+ cloud models, pay per token)", "base_url": "https://openrouter.ai/api/v1", "auth": "openrouter"},
    "google": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "auth": "google"},
}
PROVIDER_ENV = {"openrouter": ("OPENROUTER_API_KEY",), "google": ("GEMINI_API_KEY", "GOOGLE_API_KEY")}


def opencode_key(provider):
    for var in PROVIDER_ENV.get(provider, ()):
        if os.environ.get(var, "").strip():
            return os.environ[var].strip()
    try:
        with open(OPENCODE_AUTH, encoding="utf-8") as f:
            return ((json.load(f).get(provider) or {}).get("key") or "").strip()
    except Exception:
        return ""


def key_of(e):
    k = (e.get("api_key") or "").strip()
    if k.startswith("env:"):
        return os.environ.get(k[4:], "").strip()
    return opencode_key(k[9:]) if k.startswith("opencode:") else k


def key_missing(entry):
    k = key_of(entry)
    return (not k) or k.upper().startswith("PUT-YOUR")


def brains():
    return (STATE["cfg"] or {}).get("brains") or DEFAULT_BRAINS


def current_entry():
    return brains()[STATE["brain"]]


# ---- effective settings
def deep_merge(base, over):
    out = {}
    for k, v in base.items():
        if isinstance(v, dict):
            out[k] = deep_merge(v, over.get(k) if isinstance(over.get(k), dict) else {})
        else:
            out[k] = over[k] if k in over else v
    return out


def get_settings():
    return deep_merge(DEFAULT_SETTINGS, (STATE["cfg"] or {}).get("settings") or {})


def S(path):
    v = get_settings()
    for p in path.split("."):
        v = v[p]
    return v


def address():
    return S("persona.address")


def sirify(line):
    """Scripted lines are written for 'sir'; say whatever the user asked to be called."""
    a = address()
    if a.lower() == "sir" or not isinstance(line, str):
        return line
    return re.sub(r"\bSir\b", a[:1].upper() + a[1:], re.sub(r"\bsir\b", a, line))


def persona_text():
    p = S("persona.prompt")
    # {name}/{address} are the documented placeholders; {Jarvis}/{Sir} (any case) are accepted too, since they read naturally in a prompt.
    p = re.sub(r"\{(?:name|jarvis)\}", lambda m: S("persona.name"), p, flags=re.I)
    p = re.sub(r"\{(?:address|sir)\}", lambda m: address(), p, flags=re.I)
    return p.strip()


def names_for_wake():
    names = {"jarvis", S("listen.wake_word").lower(), S("persona.name").lower()}
    return sorted((n for n in names if n), key=len, reverse=True)


def phrase_regex(ph):
    toks = [re.escape(t).replace("'", "['’]?") for t in ph.replace("’", "'").split()]
    return r"\s+".join(toks)


def build_fury():
    global FURY_RE, FURY_ONLY_RE
    alts = "|".join(phrase_regex(p) for p in (S("triggers.fury") or DEFAULT_SETTINGS["triggers"]["fury"]))
    names = "|".join(re.escape(n) for n in names_for_wake())
    FURY_RE = re.compile(r"(?<!\w)(?:" + alts + r")(?!\w)", re.I)
    FURY_ONLY_RE = re.compile(r"^\W*(?:(?:" + names + r")\W+)?(?:please\W+)?(?:" + alts + r")\W*$", re.I)


def brain_triggers(name):
    e = brains().get(name) or {}
    if e.get("triggers"):
        return e["triggers"]
    return DEFAULT_TRIGGERS.get(name) or [f"switch to your {name} brain", f"use your {name} brain"]


def save_config():
    with LOCK:
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(STATE["cfg"], f, indent=2, ensure_ascii=False)
        os.replace(tmp, CONFIG_PATH)
    build_fury()


def captures_dir():
    c = S("notes.captures_dir").strip()
    return c if c else os.path.join(ROOT, "captures")


def startup_enabled():
    return os.path.isfile(STARTUP_LNK)


def set_startup(on):
    """Start with Windows = a shortcut in the user's Startup folder that runs start-jarvis.vbs."""
    if on:
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');$s.TargetPath='wscript.exe';"
              "$s.Arguments='\"%s\" startup';$s.WorkingDirectory='%s';$s.Save()") % (STARTUP_LNK, os.path.join(ROOT, "start-jarvis.vbs"), ROOT)
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=CREATE_NO_WINDOW, timeout=30, capture_output=True)
        if not startup_enabled():
            raise ValueError("could not create the Windows startup shortcut")
    elif startup_enabled():
        os.remove(STARTUP_LNK)


OLLAMA_URL = os.environ.get("JARVIS_OLLAMA_URL", "http://127.0.0.1:11434/v1")


def ollama_models(base=None):
    """Model ids a local Ollama has pulled. None when Ollama is not running."""
    try:
        with urllib.request.urlopen((base or OLLAMA_URL).rstrip("/") + "/models", timeout=3) as r:
            return [m.get("id") for m in json.load(r).get("data", []) if m.get("id")]
    except Exception:
        return None


def models_for(e):
    """The live model list of the endpoint a brain entry points at (proxy, Ollama or a cloud provider). None when unreachable."""
    src = e.get("source")
    if src == "ollama":
        return ollama_models(e.get("base_url"))
    if src in PROVIDERS:
        return provider_models(src)
    return live_models()


_PM_CACHE = {}


def provider_models(src):
    """Model ids a cloud provider in PROVIDERS offers (cached 10 min). None when unreachable or no key is set."""
    hit = _PM_CACHE.get(src)
    if hit and hit[0] > time.time():
        return hit[1]
    p, key = PROVIDERS[src], opencode_key(PROVIDERS[src]["auth"])
    if not key:
        return None
    try:
        req = urllib.request.Request(p["base_url"] + "/models", headers={"Authorization": "Bearer " + key})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r).get("data", [])
    except Exception:
        return None
    ids = sorted(re.sub(r"^models/", "", m.get("id")) for m in data if m.get("id"))
    # OpenRouter says which models take tool calls; the others can talk but not act on the PC
    _PM_CACHE[src + ":notools"] = {m["id"] for m in data if m.get("id") and "supported_parameters" in m and "tools" not in (m.get("supported_parameters") or [])}
    _PM_CACHE[src] = (time.time() + 600, ids)
    return ids


def model_lacks_tools(src, model):
    provider_models(src)
    return model in _PM_CACHE.get(src + ":notools", set())


def live_models():
    """Model ids the provider offers right now. None when it cannot be reached."""
    for e in brains().values():
        if e.get("provider") == "openai" and not key_missing(e) and e.get("source") not in ("ollama", *PROVIDERS):
            try:
                req = urllib.request.Request(e["base_url"].rstrip("/") + "/models", headers={"Authorization": "Bearer " + key_of(e)})
                with urllib.request.urlopen(req, timeout=10) as r:
                    return [m.get("id") for m in json.load(r).get("data", []) if m.get("id")]
            except Exception:
                continue
    return None


def _flat(d, prefix=""):
    for k, v in d.items():
        if isinstance(v, dict):
            yield from _flat(v, prefix + k + ".")
        else:
            yield prefix + k, v


def clean_value(path, v):
    kind = SCHEMA[path]
    if kind[0] == "bool":
        if not isinstance(v, bool):
            raise ValueError(f"{path} must be true or false")
        return v
    if kind[0] in ("num", "int"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"{path} must be a number")
        if not (kind[1] <= v <= kind[2]):
            raise ValueError(f"{path} must be between {kind[1]} and {kind[2]}")
        return int(v) if kind[0] == "int" else float(v)
    if kind[0] == "str":
        if not isinstance(v, str):
            raise ValueError(f"{path} must be text")
        v = v.strip()
        if len(v) > kind[1]:
            raise ValueError(f"{path} is too long (max {kind[1]})")
        if len(kind) > 2 and kind[2] and not v:
            raise ValueError(f"{path} cannot be empty")
        if path == "voice.name" and v.startswith("azure:") and v[6:] not in AZURE_VOICES:
            raise ValueError("unknown Azure voice " + v[6:])
        if path == "voice.name" and v.startswith("vs:") and not re.fullmatch(r"[\w .'-]{1,60}", v[3:]):
            raise ValueError("bad VoiceStudio voice name")
        return v
    if kind[0] == "enum":
        if v not in kind[1]:
            raise ValueError(f"{path} must be one of {kind[1]}")
        return v
    if kind[0] == "hex":
        if not isinstance(v, str) or not HEX_RE.match(v):
            raise ValueError(f"{path} must be a colour like #6e96dc")
        return v.lower()
    if kind[0] == "phrases":
        return clean_phrases(v, path)
    raise ValueError("bad schema")


def clean_phrases(v, label="phrases"):
    if not isinstance(v, list):
        raise ValueError(f"{label} must be a list")
    out = []
    for p in v:
        if not isinstance(p, str):
            raise ValueError(f"{label} must be text lines")
        p = re.sub(r"\s+", " ", p).strip()
        if not p:
            continue
        if len(p.split()) > 12 or len(p) > 100:
            raise ValueError(f"phrase too long: {p[:40]}")
        if p.lower() not in [x.lower() for x in out]:
            out.append(p)
    if len(out) > 30:
        raise ValueError(f"{label}: at most 30 phrases")
    return out


def apply_patch(patch):
    """All-or-nothing. patch = {settings:{...}, port, notes_dir, boot_brain}. Returns the list of changed paths."""
    changed = []
    with LOCK:
        cfg = STATE["cfg"]
        st = cfg.get("settings") or {}
        new_settings = json.loads(json.dumps(st))
        todo_startup = None
        for path, v in _flat(patch.get("settings") or {}):
            if path not in SCHEMA:
                raise ValueError(f"unknown setting {path}")
            v = clean_value(path, v)
            sec, key = path.split(".")
            new_settings.setdefault(sec, {})[key] = v
            if path == "server.start_with_windows":
                todo_startup = v
            changed.append(path)
        notes_dir = patch.get("notes_dir", cfg.get("notes_dir"))
        if "notes_dir" in patch:
            if not isinstance(notes_dir, str) or not os.path.isdir(notes_dir):
                raise ValueError("notes folder does not exist")
            changed.append("notes_dir")
        cap = (deep_merge(DEFAULT_SETTINGS, new_settings)["notes"]["captures_dir"] or "").strip()
        if cap and notes_dir and os.path.normcase(os.path.abspath(cap)).startswith(os.path.normcase(os.path.abspath(notes_dir)) + os.sep):
            raise ValueError("captures folder cannot be inside the notes folder (the notes folder is read only)")
        if "port" in patch:
            if isinstance(patch["port"], bool) or not isinstance(patch["port"], int) or not (1024 <= patch["port"] <= 65535):
                raise ValueError("port must be a whole number from 1024 to 65535")
            changed.append("port")
        if "boot_brain" in patch:
            if patch["boot_brain"] not in brains():
                raise ValueError("no such brain")
            changed.append("boot_brain")
        if cap and not os.path.isdir(cap):
            os.makedirs(cap, exist_ok=True)
        if todo_startup is not None:
            set_startup(todo_startup)
        cfg["settings"] = new_settings
        for k in ("notes_dir", "port", "boot_brain"):
            if k in patch:
                cfg[k] = patch[k]
        save_config()
    return changed


def public_settings():
    cfg = STATE["cfg"]
    s = get_settings()
    s["server"]["start_with_windows"] = startup_enabled()
    return {
        "settings": s,
        "defaults": DEFAULT_SETTINGS,
        "port": cfg.get("port", DEFAULT_PORT),
        "running_port": STATE.get("running_port"),
        "notes_dir": cfg.get("notes_dir"),
        "captures_dir_effective": captures_dir(),
        "boot_brain": cfg.get("boot_brain"),
        "current_brain": STATE["brain"],
        "notes": len(STATE["nodes"]),
        "azure_ready": azure_creds() is not None,
        "realtime_ready": realtime_creds() is not None,
        "realtime_model": (realtime_creds() or {}).get("deployment"),
        "live_voices": RT_VOICES,
        "azure_voices": [{"id": k, "label": v["label"], "styles": v["styles"]} for k, v in AZURE_VOICES.items()],
        "vs_voices": voicestudio_voices(),
        "providers": [{"id": k, "label": v["label"], "ready": bool(opencode_key(v["auth"]))} for k, v in PROVIDERS.items()],
        "brains": [{"name": n, "provider": e.get("provider"), "source": e.get("source") or "proxy", "model": e.get("model"), "fallback": e.get("fallback"), "base_url": e.get("base_url"), "has_key": not key_missing(e), "chat_only": bool(e.get("chat_only")),
                    "triggers": brain_triggers(n), "system_suffix": e.get("system_suffix", ""), "disabled": STATE["disabled"].get(n)} for n, e in brains().items()],
    }


# ---- Azure AI Speech text to speech. The key is read from azure-speech.json (never served, never in config.json) or AZURE_SPEECH_KEY.
class TTSError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


def azure_creds():
    key, region = os.environ.get("AZURE_SPEECH_KEY"), os.environ.get("AZURE_SPEECH_REGION")
    if not key:
        try:
            with open(AZURE_KEY_FILE, encoding="utf-8-sig") as f:
                d = json.load(f)
            key, region = d.get("key"), d.get("region")
        except Exception:
            return None
    key = (key or "").strip()
    region = (region or "eastus").strip()
    return (key, region) if key and re.fullmatch(r"[a-z0-9]+", region) else None


def clean_tts_text(text):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x08\x0b-\x1f]", " ", text or "")).strip()


def build_ssml(text, voice, style="", rate=1.0, pitch=1.0):
    """SSML for one chunk. rate and pitch are the Settings multipliers (1.0 = unchanged) on top of AZURE_TUNE."""
    from xml.sax.saxutils import escape
    spec = AZURE_VOICES[voice]
    r = max(-50, min(100, round(AZURE_TUNE["rate"] + (rate - 1.0) * 100)))
    p = max(-50, min(50, round(AZURE_TUNE["pitch"] + (pitch - 1.0) * 50)))
    body = escape(text)
    if ":" not in voice:  # HD voices take no prosody tuning
        body = f"<prosody rate='{r:+d}%' pitch='{p:+d}%'>{body}</prosody>"
    if style and style in spec["styles"]:
        body = f"<mstts:express-as style='{style}'>{body}</mstts:express-as>"
    return (f"<speak version='1.0' xml:lang='en-GB' xmlns='http://www.w3.org/2001/10/synthesis' xmlns:mstts='http://www.w3.org/2001/mstts'>"
            f"<voice name='{voice}'>{body}</voice></speak>")


def synth_azure(text, voice=None, style=None, rate=None, pitch=None):
    """Returns mp3 bytes or raises TTSError(status, message). status 503 = not configured, 502 = Azure failed or unreachable."""
    text = clean_tts_text(text)
    if not text:
        raise TTSError(400, "empty")
    if len(text) > TTS_MAX_CHARS:
        raise TTSError(400, f"text too long (max {TTS_MAX_CHARS})")
    v = S("voice.name") if voice is None else voice
    voice = v[6:] if isinstance(v, str) and v.startswith("azure:") else (v if v in AZURE_VOICES else AZURE_DEFAULT_VOICE)
    if voice not in AZURE_VOICES:
        raise TTSError(400, "unknown voice")
    style = S("voice.style") if style is None else style
    rate = S("voice.rate") if rate is None else rate
    pitch = S("voice.pitch") if pitch is None else pitch
    creds = azure_creds()
    if not creds:
        raise TTSError(503, "azure speech key not configured")
    key, region = creds
    url = AZURE_URL_OVERRIDE or f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    req = urllib.request.Request(url, data=build_ssml(text, voice, style, float(rate), float(pitch)).encode("utf-8"), method="POST", headers={
        "Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3", "User-Agent": "jarvis-local"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read()
    except urllib.error.HTTPError as ex:
        raise TTSError(502, f"azure said {ex.code}")
    except Exception:
        raise TTSError(502, "azure unreachable")
    if not data:
        raise TTSError(502, "azure returned no audio")
    return data


def voicestudio_voices():
    """The voice profiles in VoiceStudio, or [] when it is not running."""
    try:
        with urllib.request.urlopen(VS_URL + "/profiles", timeout=3) as r:
            data = json.loads(r.read())
        items = data if isinstance(data, list) else data.get("profiles") or data.get("items") or []
        return [p["name"] for p in items if isinstance(p, dict) and p.get("name") and not p.get("is_demo")]
    except Exception:
        return []


def synth_voicestudio(text, profile=None, rate=None):
    """mp3 bytes from the local VoiceStudio app, or raises TTSError (503 = not running, 502 = it failed)."""
    text = clean_tts_text(text)
    if not text:
        raise TTSError(400, "empty")
    if len(text) > TTS_MAX_CHARS:
        raise TTSError(400, f"text too long (max {TTS_MAX_CHARS})")
    body = {"model": "omnivoice", "input": text, "voice": profile or VS_DEFAULT, "response_format": "mp3", "num_step": VS_STEPS,
            "speed": float(S("voice.rate") if rate is None else rate)}
    # VoiceStudio has one GPU worker and refuses (429) anything past one queued request, and the page asks for every
    # sentence of a reply at once. So requests take turns here, and a 429 is retried instead of dropping the Jarvis voice.
    data, deadline = None, time.time() + 120
    with VS_GATE:
        while data is None:
            req = urllib.request.Request(VS_URL + "/v1/audio/speech", data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    data = r.read()
            except urllib.error.HTTPError as ex:
                if ex.code == 429 and time.time() < deadline:
                    time.sleep(1.0)
                    continue
                raise TTSError(502, f"voicestudio said {ex.code}")
            except Exception:
                raise TTSError(503, "voicestudio is not running")
    if not data:
        raise TTSError(502, "voicestudio returned no audio")
    return data


def warm_voicestudio():
    """Load the voice model in the background so the first spoken line is not the 20 s one."""
    def go():
        try:
            synth_voicestudio("Ready.", S("voice.name")[3:])
        except Exception:
            pass
    if str(S("voice.name")).startswith("vs:"):
        threading.Thread(target=go, daemon=True).start()


# ---- live voice (gpt-realtime over WebRTC). The page sends its SDP offer here; the server mints a short-lived token with the key
# from azure-realtime.json and completes the handshake, so neither the key nor the token ever reaches the page.
class RealtimeError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


def realtime_creds():
    try:
        with open(RT_KEY_FILE, encoding="utf-8-sig") as f:
            d = json.load(f)
    except Exception:
        return None
    ep, key, dep = (d.get("endpoint") or "").strip().rstrip("/"), (d.get("key") or "").strip(), (d.get("deployment") or "").strip()
    if not (key and dep and re.fullmatch(r"https://[a-z0-9-]+\.(?:openai|cognitiveservices|services\.ai)\.azure\.com", ep)):
        return None
    return {"endpoint": ep, "key": key, "deployment": dep}


REALTIME_RULES = """YOU ARE THE LIVE VOICE. You hear the user and answer out loud, instantly.
- Small talk, banter, opinions and quick general knowledge: answer yourself, in one or two short spoken sentences, in character.
- Call the `brain` tool for everything else: anything about the user's notes or projects, anything to DO on this PC (files, programs, commands, Chrome, building or fixing code, background jobs), research, current facts, maths, or anything that needs careful thought. Pass the user's full request in their own words plus any context from the conversation. Before calling it, say at most three words ("On it, sir."), or nothing.
- The brain's result is read to the user for you. Never claim something happened unless a brain result says so, and never invent a note, file or result.
- Plain spoken English. No markdown, no lists, no reading out code or long paths."""
BRAIN_TOOL = {"type": "function", "name": "brain",
              "description": "Your thinking brain and your hands on this PC (notes, files, programs, Chrome, coding agents, research). Returns what to tell the user.",
              "parameters": {"type": "object", "properties": {"request": {"type": "string", "description": "The user's full request, with any context needed."}}, "required": ["request"]}}


def realtime_session_config():
    c = realtime_creds()
    e = current_entry()
    who = (f"WHO IS WHO: you are {c['deployment']}, the live voice. Your thinking brain (the `brain` tool) is the {STATE['brain']} brain, "
           f"running {e['model']}" + (f" with {e['fallback']} as backup" if e.get("fallback") else "") + ". "
           + (f"Your words are spoken by the {str(S('voice.name'))[3:]} voice, not your own. " if live_text_only() else "")
           + "If asked which brain, model or AI is answering, say exactly that; never claim to be anything else.")
    parts = [persona_text(), REALTIME_RULES, who]
    rule = REPLY_LENGTH_RULES.get(S("persona.reply_length"), "")
    if rule:
        parts.append(rule)
    with LOCK:
        hist = list(STATE["history"])[-8:]
    if hist:
        parts.append("RECENT CONVERSATION (for context):\n" + "\n".join(f"{m['role']}: {str(m['content'])[:300]}" for m in hist))
    silence = max(450, min(1500, int(S("listen.finish_ms"))))
    return {"type": "realtime", "model": c["deployment"], "instructions": "\n\n".join(parts), "tools": [BRAIN_TOOL], "tool_choice": "auto",
            "audio": {"input": {"transcription": {"model": RT_TRANSCRIBE, "language": "en"}, "noise_reduction": {"type": "near_field"},
                                "turn_detection": {"type": "server_vad", "threshold": 0.55, "prefix_padding_ms": 300, "silence_duration_ms": silence,
                                                   "create_response": False, "interrupt_response": True}},
                      "output": {"voice": S("voice.live_voice")}},
            # the VoiceStudio Jarvis voice speaks everything: the live engine still listens and thinks, but answers in text only
            **({"output_modalities": ["text"]} if live_text_only() else {})}


def live_text_only():
    return str(S("voice.name")).startswith("vs:") and bool(S("voice.vs_live"))


def realtime_connect(offer_sdp):
    """SDP offer in, SDP answer out."""
    c = realtime_creds()
    if not c:
        raise RealtimeError(503, "live voice is not set up (azure-realtime.json is missing)")
    if not isinstance(offer_sdp, str) or not offer_sdp.startswith("v=") or len(offer_sdp) > 20000:
        raise RealtimeError(400, "bad SDP offer")
    session = realtime_session_config()
    try:
        req = urllib.request.Request(c["endpoint"] + "/openai/v1/realtime/client_secrets", data=json.dumps({"session": session}).encode(),
                                     headers={"api-key": c["key"], "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            token = json.load(r)["value"]
        req = urllib.request.Request(c["endpoint"] + "/openai/v1/realtime/calls", data=offer_sdp.encode(),
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/sdp"})
        with urllib.request.urlopen(req, timeout=15) as r:
            answer = r.read().decode()
    except urllib.error.HTTPError as ex:
        detail = ""
        try:
            detail = json.load(ex)["error"]["message"][:160]
        except Exception:
            pass
        raise RealtimeError(502, f"Azure realtime HTTP {ex.code} {detail}".strip())
    except (urllib.error.URLError, OSError, KeyError, ValueError) as ex:
        raise RealtimeError(502, f"Azure realtime unreachable: {type(ex).__name__}")
    e = current_entry()
    return {"sdp": answer, "model": c["deployment"], "voice": str(S("voice.name"))[3:] if live_text_only() else session["audio"]["output"]["voice"],
            "text_only": live_text_only(), "brain": STATE["brain"], "brain_model": e["model"], "fallback": e.get("fallback")}


def realtime_log(user, assistant):
    """A turn the live voice answered by itself joins the shared history, so the brains know what was said."""
    user, assistant = (user or "").strip()[:2000], (assistant or "").strip()[:2000]
    if not (user and assistant):
        return
    with LOCK:
        STATE["history"] += [{"role": "user", "content": user}, {"role": "assistant", "content": assistant}]
        STATE["history"] = STATE["history"][-HISTORY_MAX:]


# ---- brains
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,29}$")
LOCAL_URL_RE = re.compile(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?(/.*)?$")


def brain_action(body):
    a = body.get("action")
    with LOCK:
        bs = brains()
        name = body.get("name")
        if a == "add":
            if not isinstance(name, str) or not NAME_RE.match(name.strip()):
                raise ValueError("brain name: letters, numbers, spaces, dash, underscore (max 30)")
            name = name.strip()
            if name in bs:
                raise ValueError("a brain with that name already exists")
            model = body.get("model")
            source = body.get("source") or "proxy"
            if source not in ("proxy", "ollama", *PROVIDERS):
                raise ValueError("source must be proxy, ollama, " + " or ".join(PROVIDERS))
            if source in PROVIDERS:
                ids = provider_models(source)
                if ids is None:
                    raise ValueError(f"cannot reach {source}: set its API key (see the README) and try again")
                if not isinstance(model, str) or model not in ids:
                    raise ValueError(f"pick a model {source} offers")
                bs[name] = {"provider": "openai", "source": source, "base_url": PROVIDERS[source]["base_url"], "model": model,
                            "api_key": "opencode:" + PROVIDERS[source]["auth"], "extra_body": {}}
                if model_lacks_tools(source, model):
                    bs[name]["chat_only"] = True
            elif source == "ollama":
                ids = ollama_models()
                if ids is None:
                    raise ValueError("Ollama is not running on this computer (start it, then try again)")
                if not ids:
                    raise ValueError("Ollama has no models yet (ollama pull <model> first)")
                if not isinstance(model, str) or model not in ids:
                    raise ValueError("pick a model Ollama has pulled")
                bs[name] = {"provider": "openai", "source": "ollama", "base_url": OLLAMA_URL, "model": model, "api_key": "ollama", "extra_body": {}}
            else:
                ids = live_models()
                if not isinstance(model, str) or not model or (ids is not None and model not in ids):
                    raise ValueError("pick a model from the live list")
                base = next((e for e in bs.values() if e.get("provider") == "openai" and e.get("source") not in ("ollama", *PROVIDERS)), LOCAL_BASE)
                bs[name] = {"provider": "openai", "base_url": base["base_url"], "model": model, "api_key": base["api_key"], "extra_body": {}}
            if "triggers" in body:
                bs[name]["triggers"] = clean_phrases(body["triggers"], "triggers")
        elif a == "remove":
            if name not in bs:
                raise ValueError("no such brain")
            if len(bs) <= 1:
                raise ValueError("cannot remove the last brain")
            if name == STATE["cfg"].get("boot_brain"):
                raise ValueError("cannot remove the brain it boots on; pick another boot brain first")
            if name == STATE["brain"]:
                STATE["brain"] = STATE["cfg"]["boot_brain"]
            del bs[name]
            STATE["disabled"].pop(name, None)
        elif a == "rename":
            new = body.get("new_name")
            if name not in bs:
                raise ValueError("no such brain")
            if not isinstance(new, str) or not NAME_RE.match(new.strip()):
                raise ValueError("brain name: letters, numbers, spaces, dash, underscore (max 30)")
            new = new.strip()
            if new != name:
                if new in bs:
                    raise ValueError("a brain with that name already exists")
                trig = brain_triggers(name)
                items = [((new if k == name else k), bs[k]) for k in list(bs)]
                bs.clear()
                bs.update(items)
                bs[new]["triggers"] = list(trig)
                if STATE["cfg"].get("boot_brain") == name:
                    STATE["cfg"]["boot_brain"] = new
                if STATE["brain"] == name:
                    STATE["brain"] = new
                if name in STATE["disabled"]:
                    STATE["disabled"][new] = STATE["disabled"].pop(name)
        elif a == "update":
            e = bs.get(name)
            if e is None:
                raise ValueError("no such brain")
            if "model" in body:
                ids = models_for(e)
                m = body["model"]
                if not isinstance(m, str) or not m or (ids is not None and m not in ids):
                    raise ValueError("pick a model from the live list")
                e["model"] = m
                if e.get("source") in PROVIDERS:
                    e.pop("chat_only", None)
                    if model_lacks_tools(e["source"], m):
                        e["chat_only"] = True
                STATE["disabled"].pop(name, None)
            if "fallback" in body:
                fb = body["fallback"]
                if fb in (None, ""):
                    e.pop("fallback", None)
                else:
                    ids = models_for(e)
                    if not isinstance(fb, str) or (ids is not None and fb not in ids):
                        raise ValueError("pick a backup model from the live list")
                    e["fallback"] = fb
            if "base_url" in body:
                u = body["base_url"]
                if not isinstance(u, str) or not LOCAL_URL_RE.match(u):
                    raise ValueError("base URL must point at this computer (127.0.0.1)")
                e["base_url"] = u.rstrip("/")
                STATE["disabled"].pop(name, None)
            if "triggers" in body:
                e["triggers"] = clean_phrases(body["triggers"], "triggers")
            if "system_suffix" in body:
                if not isinstance(body["system_suffix"], str) or len(body["system_suffix"]) > 4000:
                    raise ValueError("extra instructions too long")
                e["system_suffix"] = body["system_suffix"].strip()
        elif a == "use":
            return swap_brain(name)
        else:
            raise ValueError("unknown brain action")
        save_config()
    return {"ok": True}


def set_brain_model(brain, model_text):
    """Voice route: 'use <model> as your uncensored brain'. The model must be in the live list."""
    if brain not in brains():
        return False, f"There is no brain called {brain}, sir. Nothing changed."
    ids = models_for(brains()[brain])
    if ids is None:
        return False, "I cannot reach the model list just now, sir. Nothing changed."
    key = lambda x: re.sub(r"[^a-z0-9]", "", x.lower())
    want = key(model_text)
    hit = next((i for i in ids if key(i) == want), None)
    if not hit:
        return False, f"I do not see a model called {model_text} in the live list, sir. The {brain} brain did NOT change."
    brain_action({"action": "update", "name": brain, "model": hit})
    return True, f"Done, sir. The {brain} brain now runs {hit}."


# ---- export / import / reset
def export_settings():
    cfg = STATE["cfg"]
    brs = {}
    for n, e in brains().items():
        brs[n] = {k: v for k, v in e.items() if k != "api_key"}
        brs[n]["triggers"] = brain_triggers(n)
    return {"jarvis_settings": 1, "settings": get_settings(), "port": cfg.get("port", DEFAULT_PORT), "notes_dir": cfg.get("notes_dir"),
            "boot_brain": cfg.get("boot_brain"), "brains": brs}


def import_settings(data):
    if not isinstance(data, dict) or data.get("jarvis_settings") != 1:
        raise ValueError("this is not a Jarvis settings file")
    with LOCK:
        cfg = STATE["cfg"]
        backup = json.loads(json.dumps(cfg))
        old_brain = STATE["brain"]
        try:
            old = brains()
            base = next((e for e in old.values() if e.get("provider") == "openai" and not key_missing(e) and e.get("source") not in ("ollama", *PROVIDERS)), LOCAL_BASE)
            new_brains = {}
            for n, e in (data.get("brains") or {}).items():
                if not isinstance(n, str) or not NAME_RE.match(n) or not isinstance(e, dict):
                    raise ValueError("bad brain entry")
                src = e.get("source")
                url = PROVIDERS[src]["base_url"] if src in PROVIDERS else e.get("base_url", base["base_url"])
                if not isinstance(url, str) or not (src in PROVIDERS or LOCAL_URL_RE.match(url)):
                    raise ValueError("brain base URL must point at this computer")
                m = e.get("model")
                if not isinstance(m, str) or not m:
                    raise ValueError(f"brain {n} has no model")
                if src in PROVIDERS:
                    key = "opencode:" + PROVIDERS[src]["auth"]
                elif src == "ollama":
                    key = "ollama"
                else:
                    prev = old.get(n) or {}
                    key = (prev if prev.get("source") not in ("ollama", *PROVIDERS) and prev.get("api_key") else base)["api_key"]
                entry = {"provider": "openai", "base_url": url.rstrip("/"), "model": m, "api_key": key,
                         "extra_body": e.get("extra_body") if isinstance(e.get("extra_body"), dict) else {}}
                if src in PROVIDERS or src == "ollama":
                    entry["source"] = src
                if e.get("chat_only"):
                    entry["chat_only"] = True
                if isinstance(e.get("system_suffix"), str):
                    entry["system_suffix"] = e["system_suffix"][:4000]
                if isinstance(e.get("fallback"), str) and e["fallback"]:
                    entry["fallback"] = e["fallback"]
                if "triggers" in e:
                    entry["triggers"] = clean_phrases(e["triggers"], "triggers")
                new_brains[n] = entry
            if new_brains:
                cfg["brains"] = new_brains
            patch = {"settings": data.get("settings") or {}}
            for k in ("port", "notes_dir", "boot_brain"):
                if k in data:
                    patch[k] = data[k]
            apply_patch(patch)
            if new_brains:
                STATE["disabled"].clear()
            if STATE["brain"] not in brains():
                STATE["brain"] = cfg["boot_brain"]
        except Exception:
            cfg.clear()
            cfg.update(backup)
            STATE["brain"] = old_brain
            raise


def reset_settings():
    with LOCK:
        try:   # a reset is never silent: the old choices (voice, brains) stay in a dated copy
            import shutil
            shutil.copy2(CONFIG_PATH, CONFIG_PATH + time.strftime(".bak-reset-%Y%m%d-%H%M%S"))
            print("[settings] reset to defaults; old config kept as .bak-reset-*", flush=True)
        except OSError:
            pass
        cfg = STATE["cfg"]
        cfg["settings"] = {}
        cfg["brains"] = json.loads(json.dumps(DEFAULT_BRAINS))
        cfg["boot_brain"] = "normal"
        cfg["port"] = DEFAULT_PORT
        cfg["notes_dir"] = DEFAULT_NOTES_DIR if os.path.isdir(DEFAULT_NOTES_DIR) else SAMPLE_NOTES_DIR
        STATE["brain"] = "normal"
        STATE["disabled"].clear()
        set_startup(False)
        save_config()


def reindex():
    """Re-scan the notes folder (read only) and the captures folder, rebuild the graph and search index."""
    with LOCK:
        n, links = build.build_all(STATE["cfg"], captures_dir())
        load_index()
    return {"notes": n, "links": links}


def restart_self():
    """Start a helper that waits for this process to exit, then runs start-jarvis.ps1; then exit."""
    ps1 = os.path.join(ROOT, "start-jarvis.ps1")
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-Command", f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; Start-Sleep 1; & '{ps1}'"]
    base = CREATE_NO_WINDOW | 0x00000200  # CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(cmd, creationflags=base | 0x01000000, close_fds=True)  # CREATE_BREAKAWAY_FROM_JOB
    except OSError:
        subprocess.Popen(cmd, creationflags=base, close_fds=True)
    threading.Timer(0.6, lambda: os._exit(0)).start()


def check_models():
    """At boot: confirm each brain's model id is in the provider's live list. Never substitute."""
    for name, e in brains().items():
        if e.get("provider") != "openai" or key_missing(e):
            continue
        ids = models_for(e) if e.get("source") in PROVIDERS else None
        try:
            if ids is None:
                req = urllib.request.Request(e["base_url"].rstrip("/") + "/models", headers={"Authorization": "Bearer " + key_of(e)})
                with urllib.request.urlopen(req, timeout=15) as r:
                    ids = [m.get("id") for m in json.load(r).get("data", [])]
        except Exception as ex:  # cannot verify is not the same as missing
            print(f"[models] could not verify '{name}': {type(ex).__name__}")
            continue
        if e["model"] in ids:
            print(f"[models] '{name}': {e['model']} found")
        else:
            near = [i for i in ids if "uncensored" in (i or "").lower()] or ids
            STATE["disabled"][name] = f"model id {e['model']} is not in the provider's list"
            print(f"[models] '{name}': {e['model']} NOT in the provider list. Candidates: {near}. Pick one and edit config.json.")


# ------------------------------------------------------------------ the one function that talks to a brain
def last_user(messages):
    for m in reversed(messages):
        if m["role"] == "user":
            return m["content"]
    return ""


def augment_system(e, system, messages, fury=True):
    if e.get("system_suffix"):
        system = system + "\n\n" + e["system_suffix"]
    newest = last_user(messages)
    if fury and FURY_RE.search(newest):
        system = system + "\n\n" + FURY_INSTRUCTION
        if FURY_ONLY_RE.match(newest):
            system += "\nThe user's message is only those words: give the furious version of your previous answer."
    return system


def send_to_brain(name, system, messages, fury=True):
    """Send a conversation to brain `name`. Two request shapes: 'anthropic' and 'openai'.
    Prompt 08 lives here, after the persona and any per-brain suffix, so it outranks both."""
    e = brains()[name]
    if key_missing(e):
        raise BrainError(f"the key for the '{name}' brain is missing from config.json")
    if name in STATE["disabled"]:
        raise BrainError(STATE["disabled"][name])
    system = augment_system(e, system, messages, fury)
    budget = 2000  # max_tokens covers thinking AND answer together on thinking models
    for attempt in range(2):
        text = _request(e, system, messages, budget)
        if text.strip():
            return text.strip()
        budget = 6000
    raise BrainError("the brain returned an empty reply twice")


class BrainError(Exception):
    pass


def _stream_once(e, model, payload, timeout, first, on_text=None):
    """One streamed /chat/completions call. Sets `first` (a threading.Event) on the first sign of life (text, reasoning
    or a tool call). on_text(delta) gets each piece of text as it arrives. Returns (message dict, the model id used)."""
    body = dict(payload, model=model, stream=True)
    body.update(e.get("extra_body") or {})
    req = urllib.request.Request(e["base_url"].rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key_of(e),
                                          "HTTP-Referer": "http://127.0.0.1:4733", "X-Title": "Jarvis"})
    content, calls, used = [], {}, model
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                d = line[5:].strip()
                if d == "[DONE]":
                    break
                try:
                    j = json.loads(d)
                except ValueError:
                    continue
                if j.get("error"):
                    raise BrainError(str((j["error"] or {}).get("message", j["error"]))[:140])
                used = j.get("model") or used
                for ch in j.get("choices") or []:
                    dl = ch.get("delta") or {}
                    if dl.get("content"):
                        content.append(dl["content"])
                        first.set()
                        if on_text:
                            on_text(dl["content"])
                    if dl.get("reasoning_content") or dl.get("reasoning"):
                        first.set()
                    for tc in dl.get("tool_calls") or []:
                        first.set()
                        slot = calls.setdefault(tc.get("index", len(calls)), {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        slot["id"] = tc.get("id") or slot["id"]
                        fn = tc.get("function") or {}
                        slot["function"]["name"] += fn.get("name") or ""
                        slot["function"]["arguments"] += fn.get("arguments") or ""
    except urllib.error.HTTPError as ex:
        detail = ""
        try:
            detail = json.load(ex)["error"]["message"][:140]
        except Exception:
            pass
        raise BrainError(f"HTTP {ex.code} {detail}".strip())
    except BrainError:
        raise
    except Exception as ex:
        raise BrainError(f"{type(ex).__name__}: {str(ex)[:140]}")
    msg = {"role": "assistant", "content": "".join(content)}
    if calls:
        msg["tool_calls"] = [calls[k] for k in sorted(calls)]
        for i, c in enumerate(msg["tool_calls"]):
            c["id"] = c["id"] or f"call_{i}"
    return msg, used


_TL = threading.local()   # _TL.on_text: where streamed reply text goes during a /chat turn (set by chat(), None otherwise)


class Speaker:
    """Cuts streamed reply text into sentences and posts each one as a turn 'say' event the moment it is complete,
    so the page starts speaking while the brain is still writing."""
    MIN = 24   # shorter pieces wait for the next sentence, so "Mr." or "1." do not get spoken alone

    def __init__(self, turn):
        self.turn, self.buf, self.head, self.step_said, self.total = turn, "", True, 0, 0

    def feed(self, d):
        self.buf += d or ""
        if self.head:   # strip a leading [NOTES]/[CHAT] tag, which may arrive split across pieces
            s = self.buf.lstrip()
            if not s or (s.startswith("[") and "]" not in s and len(s) < 12):
                return
            self.buf, self.head = re.sub(r"^\s*\[(NOTES|CHAT)\]\s*", "", self.buf, flags=re.I), False
        while True:
            m = next((m for m in re.finditer(r"[.!?…]+[\"')\]]*\s+", self.buf) if m.end() >= self.MIN), None)
            if not m:
                return
            self._emit(self.buf[:m.end()])
            self.buf = self.buf[m.end():]

    def _emit(self, text):
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            turn_event(self.turn, "say", text, stream=True)
            self.step_said += 1
            self.total += 1

    def flush(self):
        """End of one model call: speak what is left and get ready for the next call."""
        if not self.head:
            self._emit(self.buf)
        self.buf, self.head = "", True

    def new_step(self):
        self.flush()
        self.step_said = 0


def _call(e, payload, timeout):
    """Run a request on the brain's model. If the brain names a "fallback" model and the main one shows no first token
    within FIRST_TOKEN_S (or fails), the fallback answers instead. STATE["last_reply_model"] is the model that really answered."""
    models = [e["model"]] + ([e["fallback"]] if e.get("fallback") and e["fallback"] != e["model"] else [])
    benched = STATE.setdefault("benched", {})
    if len(models) > 1 and benched.get(e["model"], 0) > time.time():   # it just stalled: go straight to the backup for a minute
        models = models[1:]
    sink, active = getattr(_TL, "on_text", None), [None]
    # only the attempt that is currently in charge may speak: an abandoned model that wakes up later is ignored
    feed = (lambda m: (lambda d: active[0] == m and sink(d))) if sink else (lambda m: None)
    last_err = None
    for i, model in enumerate(models):
        first, box = threading.Event(), {}
        active[0] = model
        if i == len(models) - 1:   # the last candidate: no deadline beyond the normal timeout
            msg, used = _stream_once(e, model, payload, timeout, first, feed(model))
            STATE["last_reply_model"] = _TL.last_model = used
            return msg

        def run(model=model, first=first, box=box):
            try:
                box["r"] = _stream_once(e, model, payload, timeout, first, feed(model))
            except Exception as ex:
                box["err"] = ex
            finally:
                first.set()
        th = threading.Thread(target=run, daemon=True)
        th.start()
        first.wait(FIRST_TOKEN_S)
        if not first.is_set():
            print(f"[brain] {model}: no first token in {FIRST_TOKEN_S}s, switching to {models[i + 1]}", flush=True)
            benched[model] = time.time() + BENCH_S
            continue
        th.join(timeout)
        if "r" in box:
            STATE["last_reply_model"] = _TL.last_model = box["r"][1]
            return box["r"][0]
        last_err = box.get("err") or BrainError("timed out")
        benched[model] = time.time() + BENCH_S
        print(f"[brain] {model} failed ({last_err}), switching to {models[i + 1]}", flush=True)
    raise last_err or BrainError("no model answered")


def _request(e, system, messages, max_tokens):
    if e["provider"] == "anthropic":
        import anthropic  # official package, only needed for this shape
        client = anthropic.Anthropic(api_key=key_of(e))
        try:
            r = client.messages.create(model=e["model"], max_tokens=max_tokens, system=system, messages=messages)
        except Exception as ex:
            raise BrainError(f"{type(ex).__name__}: {str(ex)[:160]}")
        return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
    msg = _call(e, {"max_tokens": max_tokens, "messages": [{"role": "system", "content": system}] + messages}, 120)
    return msg.get("content") or ""


def _request_tools(e, system, messages, tools):
    """One tool-calling round with an openai-shape brain. Returns the assistant message dict (content, tool_calls)."""
    payload = {"max_tokens": 4000, "messages": [{"role": "system", "content": system}] + messages}
    if tools:
        payload["tools"] = tools
    return _call(e, payload, 180)


ACTION_RULES = """YOU CAN ACT ON THIS PC. You have tools: run commands, read, write, move and delete files, open programs and URLs, control windows and keys, use every MCP server already set up for OpenCode and Claude Code (mcp_servers, mcp_tools, mcp_call: Chrome control, GUI control, GitKraken and more), and hand bigger jobs to a background coding agent (start_agent_job).
- When the user asks you to DO something, do it with your tools instead of explaining how. The notes-only rule above applies to questions, not to requests for action. Questions about notes or chat still get a plain spoken answer with no tools.
- Before each tool call write ONE short plain sentence saying what you are about to do ("Creating that file on the Desktop, sir."). It is spoken aloud as you go.
- Tool results are your receipts. Say it is done only when a result says ok. If something failed, say what went wrong in plain words and what you tried. Never invent a result.
- Use small direct tools for small jobs. For a larger multi-step or long-running job (build something, research and write up, fix a project, anything over a few minutes), call start_agent_job with complete instructions, then tell the user it has started and what it is doing. Several jobs can run at once; you can list_jobs, job_status and stop_job.
- There is no limit on what you may build. Very large work: split it into several start_agent_job calls that run side by side (each with its own folder or part), or one job whose instructions say to plan, build, test and report. If a job failed or timed out, read its job_status, then start a follow-up job that continues from where it stopped instead of giving up.
- You have full control of this PC. Mouse (mouse), volume, media, lock, sleep, restart (system_control), programs (processes), apps (install_app), admin rights (run_as_admin), webcam (look_at_camera), screen (look_at_screen), reverse engineering (reverse_engineer, or a reverse-engineering MCP server if one is installed). Never say you cannot do something on this PC before trying the tools.
- More tools: system_status (CPU, GPU, memory, disks), network_check, read_document (PDF, Word, PowerPoint, Excel), clean_disk (audit, then ask before purge), meeting_scribe (record and transcribe meetings), sentry (watch the room through the webcam), weather, web_search, play_youtube, uptime_check, git_check, move_window (between monitors), workspace_mode ("coding mode", "gaming mode"), macro (saved routines), memory (your own long-term memory: save what the user tells you to remember about themselves, search it before saying you don't know), role_preset (201 expert playbooks: load one for specialist work), create_tool (write yourself a new tool when none fits, then use it).
- Browsers (when these MCP servers are installed): "browse" drives the user's real signed-in Chrome (navigate with a url returns a tab id; snapshot, then click or fill by ref, then snapshot again to check). chrome-bridge is the older Chrome control. For any other app use cua-driver (snapshot an app's window, act on its elements) or look_at_screen plus mouse and send_keys. cua runs throwaway sandboxes.
- Skills: for writing, marketing, documents, research and other skilled work, call find_skill, then read_skill, and follow what it says. If one of your MCP servers offers a prompt library, search it first.
- Before something that spends money, permanently destroys data or an account, or sends a public post or an outbound message to other people, say exactly what you would do and wait for a yes, unless the user's request already says so explicitly. Everything else: just do it.
- Your final reply is spoken aloud: plain prose, one to three sentences, no markdown, no lists, no file contents. Give the outcome and the one fact that matters (a path, a count, a job number).
FACTS: Windows 11. Home {home}. Desktop {desktop}. Documents {documents}. Downloads {downloads}. Agents for background jobs: {agents}. Today is {today}. The notes are not an action target."""


def action_system(base):
    k = actions.known_folders()
    return base + "\n\n" + ACTION_RULES.format(home=k["home"], desktop=k["desktop"], documents=k["documents"], downloads=k["downloads"],
                                              agents=", ".join(actions.agents_available()) or "none installed", today=datetime.date.today().isoformat())


def build_system(name, notes_ctx=None):
    e = brains()[name]
    parts = [persona_text()]
    parts.append(f"Your current underlying model is {e['model']}. If asked which model or brain you are, say exactly that name. Never invent a different one.")
    if notes_ctx is None:
        parts.append(CHAT_RULES)
    else:
        parts.append(NOTES_RULES + "\n\nNOTES:\n" + notes_ctx)
    rule = REPLY_LENGTH_RULES.get(S("persona.reply_length"), "")
    if rule:
        parts.append(rule)
    return "\n\n".join(parts)


# ------------------------------------------------------------------ notes, index, search
def load_index():
    gpath = os.path.join(VIEWER, "graph-data.js")
    if not os.path.exists(gpath):   # first run: index the notes folder
        cap = ((STATE["cfg"].get("settings") or {}).get("notes") or {}).get("captures_dir") or None
        build.build_all(STATE["cfg"], cap)
    with open(gpath, encoding="utf-8") as f:
        g = json.loads(f.read().split("=", 1)[1].rstrip().rstrip(";"))
    STATE["nodes"], STATE["links"] = g["nodes"], g["links"]
    spath = os.path.join(ROOT, "search-index.json")
    docs = {}
    if os.path.exists(spath):
        with open(spath, encoding="utf-8") as f:
            for d in json.load(f):
                docs[d["id"]] = d["text"]
    STATE["docs"] = docs


def tokens(s):
    return [t for t in re.findall(r"[a-z0-9]+", s.lower()) if t not in STOP and len(t) > 1]


def score_notes(question):
    q = set(tokens(question))
    out = []
    if not q:
        return out
    for n in STATE["nodes"]:
        title = set(tokens(n["label"]))
        body = tokens(STATE["docs"].get(n["id"], n["excerpt"]))
        bset = set(body)
        s = 5 * len(q & title) + len(q & bset)
        for t in q & bset:
            s += min(body.count(t), 5) * 0.2
        if s > 0:
            out.append((s, n["id"]))
    out.sort(key=lambda x: (-x[0], x[1]))
    return out


def persist_graph():
    gpath = os.path.join(VIEWER, "graph-data.js")
    tmp = gpath + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("const GRAPH = " + json.dumps({"nodes": STATE["nodes"], "links": STATE["links"]}, ensure_ascii=False) + ";\n")
    os.replace(tmp, gpath)
    spath = os.path.join(ROOT, "search-index.json")
    with open(spath + ".tmp", "w", encoding="utf-8") as f:
        json.dump([{"id": n["id"], "label": n["label"], "text": STATE["docs"].get(n["id"], n["excerpt"])} for n in STATE["nodes"]], f, ensure_ascii=False)
    os.replace(spath + ".tmp", spath)


# ------------------------------------------------------------------ /chat
TURNS = {}   # turn id -> {"events": [...], "done": bool, "t": float}; the page polls it to speak narration while a reply is being made


TURN_CV = threading.Condition(LOCK)   # wakes long-polling /api/turn requests the moment a new event or the end arrives


def turn_event(turn, kind, text, **extra):
    if not turn:
        return
    with LOCK:
        t = TURNS.setdefault(turn, {"events": [], "done": False, "t": time.time()})
        t["events"].append(dict(kind=kind, text=text, **extra))
        if len(TURNS) > 30:
            for k in sorted(TURNS, key=lambda k: TURNS[k]["t"])[:-20]:
                TURNS.pop(k, None)
        TURN_CV.notify_all()


def turn_done(turn):
    if not turn:
        return
    with LOCK:
        TURNS.setdefault(turn, {"events": [], "done": False, "t": time.time()})["done"] = True
        TURN_CV.notify_all()


def turn_poll(turn, since=0, wait=0.0):
    """Events of a turn after `since`. With wait > 0, holds the request until there is something new or the turn ends."""
    end = time.time() + max(0.0, min(float(wait), 25.0))
    with LOCK:
        while True:
            t = TURNS.get(turn) or {"events": [], "done": False}
            if len(t["events"]) > since or t["done"] or time.time() >= end:
                return {"events": t["events"][since:], "next": len(t["events"]), "done": t["done"]}
            TURN_CV.wait(end - time.time())


def first_sentence(text, n=200):
    text = re.sub(r"\s+", " ", text or "").strip()
    m = re.match(r"^(.{10,%d}?[.!?])(\s|$)" % n, text)
    return (m.group(1) if m else text[:n]).strip()


def run_actions(name, e, system, history, question, turn):
    """The tool loop. Returns (final_text, receipts). Narrates every step through turn events."""
    tools = actions.tool_schemas()
    if not S("actions.use_mcp"):
        tools = [t for t in tools if not t["function"]["name"].startswith("mcp_")]
    system = augment_system(e, action_system(system), history + [{"role": "user", "content": question}])
    msgs = history + [{"role": "user", "content": question}]
    receipts, last_said = [], ""
    sp = getattr(_TL, "speaker", None)
    for step in range(int(S("actions.max_steps"))):
        if sp:
            sp.new_step()
        msg = _request_tools(e, system, msgs, tools)
        if sp:
            sp.flush()
        content = (msg.get("content") or "").strip()
        calls = msg.get("tool_calls") or []
        if not calls:
            return content, receipts
        said = first_sentence(re.sub(r"^\s*\[(NOTES|CHAT)\]\s*", "", content, flags=re.I)) if content else ""
        first = calls[0]["function"]
        try:
            first_args = json.loads(first.get("arguments") or "{}")
        except ValueError:
            first_args = {}
        line = said or actions.describe(first["name"], first_args)
        if sp and sp.step_said:   # the model's own words were already spoken as they streamed
            last_said = line
        elif line != last_said:
            turn_event(turn, "say", line)
            last_said = line
        msgs.append({"role": "assistant", "content": content, "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["function"]["name"], "arguments": c["function"].get("arguments") or "{}"}} for c in calls]})
        for c in calls:
            fn = c["function"]["name"]
            res = actions.run_tool(fn, c["function"].get("arguments") or "{}")
            receipts.append({"tool": fn, "ok": bool(res.get("ok")), "preview": actions.clip(res.get("error") or res.get("path") or res.get("result") or res.get("stdout") or json.dumps(res, default=str), 120)})
            turn_event(turn, "tool", fn, ok=bool(res.get("ok")))
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": actions.clip(json.dumps(res, ensure_ascii=False, default=str))})
    msgs.append({"role": "user", "content": "(step limit reached: tell the user in one or two sentences what is done and what is not)"})
    if sp:
        sp.new_step()
    msg = _request_tools(e, system, msgs, [])  # no tools: forces words
    return (msg.get("content") or "").strip() or "I ran out of steps before finishing, and I would rather say so than guess.", receipts


def chat(question, turn=None, stream=False):
    try:
        return _chat(question, turn, stream)
    finally:
        _TL.speaker = _TL.on_text = None
        turn_done(turn)   # whatever happened, release anyone long-polling this turn


def _chat(question, turn, stream):
    with LOCK:
        name = STATE["brain"]
        e = brains()[name]
        ranked = score_notes(question)[:TOP_NOTES]
        ctx = "\n\n".join(f"[{i}] {STATE['nodes'][i]['label']}: {STATE['docs'].get(i, STATE['nodes'][i]['excerpt'])[:1200]}" for _, i in ranked) or "(no notes matched)"
        history = list(STATE["history"])
    system = build_system(name, ctx)
    msgs = history + [{"role": "user", "content": question}]
    reply = {"brain": name, "model": e["model"]}
    sync_actions()
    sp = Speaker(turn) if turn and stream else None
    _TL.speaker, _TL.on_text = sp, (sp.feed if sp else None)
    try:
        if S("actions.enabled") and e.get("provider") == "openai" and not key_missing(e) and name not in STATE["disabled"] and not e.get("chat_only"):
            raw, receipts = run_actions(name, e, system, history, question, turn)
            reply["actions"] = receipts
            if not raw.strip():
                raise BrainError("the brain returned an empty reply")
        else:
            raw = send_to_brain(name, system, msgs)
        if sp:
            sp.flush()
            reply["streamed"] = sp.step_said > 0   # the final answer was already spoken sentence by sentence
    except BrainError as ex:
        turn_done(turn)
        line = f"The {name} brain could not answer, sir: {ex}."
        if name != STATE["cfg"]["boot_brain"]:
            line += f" Say \"switch back to your normal brain\" to return."
        reply.update(answer=sirify(line), nodes=[], error=str(ex))
        return reply
    m = re.match(r"^\s*\[(NOTES|CHAT)\]\s*", raw, re.I)
    tag = m.group(1).upper() if m else None
    answer = raw[m.end():] if m else raw
    if tag == "NOTES":
        used = [i for _, i in ranked]
    elif tag == "CHAT":
        used = []
    else:  # untagged: fall back to a real match (a title hit or several keyword hits)
        used = [i for _, i in ranked] if ranked and ranked[0][0] >= 5 else []
    with LOCK:
        STATE["history"] += [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        STATE["history"] = STATE["history"][-HISTORY_MAX:]
    reply.update(answer=answer, nodes=used, model=STATE.get("last_reply_model") or e["model"])
    turn_done(turn)
    if reply.get("actions"):
        reply["nodes"] = []   # an action turn never moves the camera
    return reply


# ------------------------------------------------------------------ one door for new notes
def add_note(title, body, group="captures"):
    """Server side of the ONE door: write the file, append the node, index it, return its index."""
    now = datetime.date.today().isoformat()
    cap = captures_dir()
    os.makedirs(cap, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9 _-]", "", title).strip()[:60] or "note"
    path = os.path.join(cap, f"{safe}.md")
    content = f"# {title}\n\nCaptured: {now}\n\n{body}\n"
    n = 2
    while True:   # mode "x" fails if the name is taken, so two captures at once can never overwrite each other
        try:
            with open(path, "x", encoding="utf-8") as f:  # other failures raise; caller reports it
                f.write(content)
            break
        except FileExistsError:
            path = os.path.join(cap, f"{safe} {n}.md")
            n += 1
    with LOCK:
        idx = len(STATE["nodes"])
        label = os.path.splitext(os.path.basename(path))[0]
        node = {"id": idx, "label": label, "group": group, "excerpt": build.excerpt_of(content)}
        STATE["docs"][idx] = content
        ranked = score_notes(body + " " + title)
        near = ranked[0][1] if ranked else None
        new_links = []
        if near is not None:
            new_links.append({"source": idx, "target": near})
        low = (title + " " + body).lower()
        for m in STATE["nodes"]:
            t = m["label"].lower()
            if len(t) >= 5 and t not in build.GENERIC_TITLES and t in low and m["id"] != near:
                new_links.append({"source": idx, "target": m["id"]})
        new_links = new_links[: build.MAX_LINKS_PER_NODE]
        STATE["nodes"].append(node)
        STATE["links"] += new_links
        persist_graph()
    return {"index": idx, "node": node, "links": new_links, "near": near, "path": path}


REMEMBER_RE = re.compile(r"^\W*(?:jarvis\W+)?(?:remember that|note to self|don['’]?t let me forget|log this)\s*(.*)$", re.I | re.S)


def remember(text):
    m = REMEMBER_RE.match(text)
    body = (m.group(1) if m else text).strip().rstrip(".")
    if not body:
        return {"ok": False, "line": "Remember what, sir? You stopped short.", "route": "remember"}
    body = body[0].upper() + body[1:] + "."
    title = " ".join(re.findall(r"[A-Za-z0-9']+", body)[:6]) or "note"
    try:
        r = add_note(title, body)
    except Exception as ex:
        return {"ok": False, "route": "remember", "line": f"I'm afraid the note was NOT saved, sir. {type(ex).__name__}: {str(ex)[:100]}."}
    r.update(ok=True, route="remember", line=f"Noted, sir. It is star number {r['index']} now.")
    r.pop("path")
    return r


# ------------------------------------------------------------------ voice routes (server side)
def polite_res():
    names = "|".join(re.escape(n) for n in names_for_wake())
    return (re.compile(r"^(?:(?:hey\s+)?(?:" + names + r")|please)\b[\s,]*", re.I),
            re.compile(r"[\s,]*\b(?:please|" + names + r")$", re.I))


def normalise(s, lower=True, end_names=True):
    """Lowercase, drop punctuation, strip a leading/trailing wake word or 'please'. end_names=False keeps a trailing name
    (so 'change your name to Jarvis' keeps its argument)."""
    s = re.sub(r"[^\w\s'’]", " ", (s.lower() if lower else s).replace("’", "'"))
    s = re.sub(r"\s+", " ", s).strip()
    pol, pend = polite_res()
    if not end_names:
        pend = re.compile(r"[\s,]*please$", re.I)
    for _ in range(3):
        s = pol.sub("", s).strip()
        s = pend.sub("", s).strip()
    return s


WHICH_CMDS = {"which brain are you on"}
_WHO = r"(?:brain|model|ai|llm)"
WHICH_RE = re.compile(rf"^(?:which|what) {_WHO}(?: (?:are you|is))?(?: (?:on|using|running|in use|answering|thinking|active))?(?: right now| now| at the moment)?$"
                      rf"|^(?:who|what) (?:am i talking to|is answering|is thinking)(?: right now| now)?$|^what are you running on$")
COMPARE_RE = re.compile(r"^\W*(?:(?:hey\s+)?jarvis\W+)?(?:run the comparison on|(?:ask|compare) (?P<scope>both|all|every one|each)(?: of)? (?:(?:your|the|my) )?brains?(?: about| on| whether| if| this| the question)?\W*)\s*(?P<q>.+)$", re.I | re.S)
SCREEN_RE = re.compile(r"^\W*(?:(?:hey\s+)?jarvis\W+)?(?:please\W+)?(?:what(?:'s| is) on (?:my|the) screen|(?:take a |have a )?look at (?:my|the) screen|what am i looking at|what do you see on (?:my|the) screen"
                       r"|read (?:my|the) screen|describe (?:my|the) screen|check (?:my|the) screen)(?:\s+(?:number\s+)?(?P<num>one|two|1|2))?\b\W*(?P<rest>.*)$", re.I | re.S)
CAMERA_RE = re.compile(r"^\W*(?:(?:hey\s+)?jarvis\W+)?(?:please\W+)?(?P<q>(?:take a |have a )?look at me|what am i (?:holding|wearing|doing)(?: right now)?|how do i look|can you see me|what do you see"
                       r"|(?:look|check) (?:through|with) (?:the|my) (?:webcam|camera)|what(?:'s| is) (?:on|in front of) (?:the|my) (?:webcam|camera))\b\W*(?P<rest>.*)$", re.I | re.S)
PCMAP_RE = re.compile(r"^(?:show (?:me )?(?:my|the) (?:whole )?(?:computer|pc|files|projects|drives)(?: in 3d| as orbs)?|map (?:my|the) (?:computer|pc)|computer view|pc view"
                      r"|show (?:me )?(?:my|the) notes(?: again)?|notes view|back to (?:my|the) notes)$")
REVERSE_RE = re.compile(r"^\W*(?:(?:hey\s+)?jarvis\W+)?(?:please\W+)?(?:reverse[- ]engineer|tear down|take apart|deconstruct)\s+(?:the (?:site|website)\s+)?(?P<t>[\w.:/\\~-]+\.[\w./:-]+|[a-z]:\\[^\n]+)\W*$", re.I)
BRIEF_RE = re.compile(r"^(?:good (?:morning|afternoon|evening)|brief me|(?:give me |read me )?(?:my |the |a )?(?:morning |daily )?briefing|what(?:'s| is) (?:on )?(?:my |the )?(?:agenda|plan) (?:for )?today|catch me up)$")
REM_LIST_RE = re.compile(r"^(?:(?:what|which|list|show|read)(?: are)?(?: me)?(?: my| the| your)? (?:reminders|timers|reminders and timers)(?: do i have| are set| are running| have i set)?"
                         r"|(?:do i have|have i got|are there) any (?:reminders|timers)(?: set| running)?|how (?:long|much time)(?: is)?(?: left)? on (?:my|the) timer)$")
REM_CANCEL_RE = re.compile(r"^(?:cancel|delete|remove|stop|clear|forget) (?:(?P<all>all)(?: (?:of )?(?:my|the|your))? (?P<akind>reminders|timers|reminders and timers)"
                           r"|(?:my|the|that|this|your) (?:last |latest )?(?P<kind>reminder|timer)(?: (?:number )?(?P<num>\d+))?|(?P<kind2>reminder|timer) (?:number )?(?P<num2>\d+))$")
WHEN_START = r"(?:in|at|after|tomorrow|tonight|today|this)"

# Spoken settings. Whole sentences only (matched against the sentence with "Jarvis"/"please" removed).
SETTING_PATTERNS = [
    ("open_settings", r"(?:open|show|bring up) (?:me )?(?:your |the )?settings(?: screen| panel| page)?"),
    ("read_settings", r"what(?:'s| is| are) your (?:current )?settings|(?:read|tell) (?:me )?your (?:current )?settings"),
    ("pitch", r"(?:use|speak in|talk in|have|give me) a (?:much |bit |little )?(deeper|lower|higher) voice|make your voice (deeper|lower|higher)"),
    ("rate", r"(?:talk|speak) (?:a (?:bit|little) |much )?(faster|slower)|(?:talk|speak) more (quickly|slowly)|(speed up|slow down)"),
    ("volume", r"(?:talk|speak) (louder|quieter|softer)|turn (?:your )?volume (up|down)"),
    ("mute", r"(mute|unmute)(?: your voice| yourself)?"),
    ("voice_reset", r"reset your voice"),
    ("voice_old", r"(?:use|switch to|go back to|switch back to) (?:your|the) old voice|(?:use|switch to|go back to|switch back to) (?:your|the) (?:browser|normal|original) voice"),
    ("voice_jarvis", r"(?:use|switch to|go back to|switch back to) (?:your|the) jarvis voice"),
    ("voice_name", r"(?:change|switch|set) your voice to (.+)|use the (.+?) voice|use your (.+?) voice"),
    ("call_me", r"(?:call me|address me as|refer to me as) (.+)"),
    ("wake_word", r"(?:change|set) your wake word to (.+)|your wake word is (.+)"),
    ("rename_self", r"(?:change your name to|call yourself) (.+)"),
    ("set_model", r"use (.+?) as your (.+?) brain"),
    ("reply_length", r"(?:give|keep) (?:me )?(shorter|longer|normal) (?:answers|replies)|keep (?:it|your answers) (short|long)"),
]
SETTING_KINDS = {k for k, _ in SETTING_PATTERNS}
SETTING_RES = [(k, re.compile(r"^(?:" + pat + r")$", re.I)) for k, pat in SETTING_PATTERNS]
NOT_A_NAME = {"later", "back", "tomorrow", "maybe", "soon", "tonight", "now", "whenever", "when", "if", "and", "but", "because", "before", "after", "so", "then", "please"}


def match_setting(text):
    seen = set()
    for k in (normalise(text, lower=False, end_names=False), normalise(text, lower=False)):
        if k in seen:
            continue
        seen.add(k)
        r = _match_setting(k)
        if r:
            return r
    return None


def _match_setting(k):
    for kind, rx in SETTING_RES:
        m = rx.match(k)
        if not m:
            continue
        g = [x for x in m.groups() if x]
        if kind in ("call_me", "wake_word", "rename_self"):
            v = g[0].strip(" .'\"")
            if not v or len(v.split()) > 3 or len(v) > 40 or not re.fullmatch(r"[A-Za-z][A-Za-z' -]*", v) or NOT_A_NAME & set(v.lower().split()):
                continue
            return kind, v
        if kind == "set_model":
            return kind, (g[0].strip(), g[1].strip())
        if kind == "voice_name":
            v = g[0].strip()
            if len(v.split()) > 4:
                continue
            return kind, v
        return kind, (g[0].lower() if g else None)
    return None


# Background jobs, spoken. Matched against the normalised sentence (lowercase, no punctuation, no "jarvis"/"please").
JOBS_STATUS_RE = re.compile(r"^(?:what(?:'s| is| are) you(?:'re| are)? (?:working|busy) on(?: right now| at the moment| now)?|what(?: jobs| tasks)? (?:are|is) (?:you )?(?:running|in progress)(?: right now| now)?"
                            r"|(?:list|show|read) (?:me )?(?:your |the )?(?:background )?(?:jobs|tasks)|(?:any|are there any) (?:background )?(?:jobs|tasks)(?: running)?"
                            r"|how(?:'s| is| are) (?:that|the|your) (?:background )?(?:job|jobs|task|tasks)(?: going| coming along)?|(?:job|jobs) status)$")
JOBS_STOP_RE = re.compile(r"^(?:stop|cancel|kill|abort) (?:(?P<all>(?:all|every)(?: of)?(?: the| your)? (?:background )?(?:jobs?|tasks?))"
                          r"|(?:that|the|this|the current|the latest|the background|your) (?:background )?(?:job|task)(?: (?:number )?(?P<num>\d+))?|(?:the )?(?:job|task) (?:number )?(?P<num2>\d+)|working on (?:that|it|this))$")


TIMER_RE = re.compile(r"^(?:(?:can you |could you |would you )?(?:set|start|put on|make|give me)(?: me)? )?(?:a |an )?(?:timer (?:for )?(?P<d1>.+?)|(?P<d2>.+?) timer)"
                      r"(?: (?:called|named|labelled|labeled|for|for the|for my) (?P<label>.+))?$", re.I)


def _rem_clean(text):
    pol, pend = polite_res()
    s = re.sub(r"\s+", " ", text.replace("’", "'")).strip()
    for _ in range(3):
        s = pend.sub("", pol.sub("", s).strip()).strip(" ,.!?")
    s = re.sub(r"\b([ap])\.? ?m\b\.?", r"\1m", s, flags=re.I)
    return s


def match_reminder(text):
    """'remind me in 5 minutes to call mum', 'remind me to stretch at 3pm', 'set a timer for 10 minutes' -> ('reminder_set', (kind, what, due))."""
    s = _rem_clean(text)
    m = re.match(r"^(?:(?:can you |could you |would you |please )*)remind me (.+)$", s, re.I)
    if m:
        body = m.group(1)
        for sp in re.finditer(r"\s(?:to|that|about)\s", " " + body):            # "<when> to <what>"
            when, what = body[:sp.start()].strip(), body[sp.end() - 1:].strip()
            due = reminders.parse_when(when) if when else None
            if due and what:
                return "reminder_set", ("reminder", what, due)
        mm = re.match(r"^(?:to|that|about)\s+(.+)$", body, re.I)                # "to <what> <when>"
        if mm:
            rest = mm.group(1)
            for w in re.finditer(r"\s(?=(?:in|at|after|tomorrow|tonight|today)\b)", rest, re.I):
                due = reminders.parse_when(rest[w.end():])
                if due and rest[:w.start()].strip():
                    return "reminder_set", ("reminder", rest[:w.start()].strip(), due)
        return None
    t = TIMER_RE.match(s)
    if t:
        d = reminders.parse_duration(re.sub(r"^(?:for|of)\s+", "", t.group("d1") or t.group("d2") or ""))
        if d:
            return "reminder_set", ("timer", (t.group("label") or "").strip(), time.time() + d)
    return None


def match_route(text):
    """Return (kind, arg) or None. kind: compare, remember, a setting kind, 'uncensored'/'normal' (default brains),
    'swapto' (any other brain, arg = its name) or 'which'. Whole sentences only."""
    cm = COMPARE_RE.match(text)
    if cm:
        return "compare", (cm.group("q").strip(), (cm.group("scope") or "all").lower())
    sm = SCREEN_RE.match(text)
    if sm:
        num = {"one": "1", "two": "2"}.get((sm.group("num") or "").lower(), sm.group("num") or "primary")
        rest = re.sub(r"^(?:and|then|,)\s+", "", (sm.group("rest") or "").strip(), flags=re.I).strip()
        return "screen", (rest, num)
    cam = CAMERA_RE.match(text)
    if cam:
        return "camera", (cam.group("q") + " " + (cam.group("rest") or "")).strip()
    rv = REVERSE_RE.match(text)
    if rv:
        return "reverse", rv.group("t").rstrip(".")
    rm = match_reminder(text)
    if rm:
        return rm
    if REMEMBER_RE.match(text):
        return "remember", text
    sr = match_setting(text)
    if sr:
        return sr
    n = normalise(text)
    for name in brains():
        if any(normalise(ph) == n for ph in brain_triggers(name)):
            return (name, None) if name in DEFAULT_TRIGGERS else ("swapto", name)
    if n in WHICH_CMDS or WHICH_RE.match(n):
        return "which", None
    if BRIEF_RE.match(n):
        return "briefing", None
    pm = PCMAP_RE.match(n)
    if pm:
        return "pcmap", "notes" if "note" in n else "pc"
    if REM_LIST_RE.match(n):
        return "reminders_list", None
    cm2 = REM_CANCEL_RE.match(n)
    if cm2:
        if cm2.group("all"):
            k = cm2.group("akind")
            return "reminders_cancel", ("all", None if "and" in k else k.rstrip("s"))
        return "reminders_cancel", (cm2.group("num") or cm2.group("num2") or "latest", cm2.group("kind") or cm2.group("kind2"))
    if JOBS_STATUS_RE.match(n):
        return "jobs_status", None
    sm = JOBS_STOP_RE.match(n)
    if sm:
        return "jobs_stop", ("all" if sm.group("all") else (sm.group("num") or sm.group("num2") or "latest"))
    return None


def _step(path, delta, lo, hi):
    cur = S(path)
    new = round(min(hi, max(lo, cur + delta)), 2)
    return cur, new


def setting_route(kind, arg):
    """Apply a spoken settings command. Returns the receipt dict; the line is what is spoken and shown."""
    def change(patch):
        apply_patch({"settings": patch})
    out = {"route": "setting", "changed": False}
    if kind == "open_settings":
        out.update(route="open_settings", line="Opening settings, sir.")
    elif kind == "read_settings":
        s = get_settings()
        bs = "; ".join(f"{n} runs {e['model']}" for n, e in brains().items())
        out["line"] = (f"I am {s['persona']['name']} and I call you {s['persona']['address']}. Voice: speed {s['voice']['rate']}, pitch {s['voice']['pitch']}, "
                       f"volume {s['voice']['volume']}, {'muted' if s['voice']['mute'] else 'not muted'}. Brains: {bs}. I am on the {STATE['brain']} brain "
                       f"and boot on {STATE['cfg']['boot_brain']}. Wake word {s['listen']['wake_word']}, hands-free {'on' if s['listen']['wake_only'] else 'off'}, "
                       f"pause {s['listen']['finish_ms']} milliseconds. Replies are {s['persona']['reply_length']}.")
    elif kind == "pitch":
        cur, new = _step("voice.pitch", -0.2 if arg in ("deeper", "lower") else 0.2, 0.0, 2.0)
        if new == cur:
            out["line"] = f"That is as {'deep' if new < 1 else 'high'} as it goes, sir. The pitch did NOT change."
        else:
            change({"voice": {"pitch": new}})
            out.update(changed=True, line=f"Very well, sir. A {'deeper' if new < cur else 'higher'} voice. Pitch is now {new}.")
    elif kind == "rate":
        up = arg in ("faster", "quickly", "speed up")
        cur, new = _step("voice.rate", 0.15 if up else -0.15, 0.3, 3.0)
        if new == cur:
            out["line"] = f"I cannot go any {'faster' if up else 'slower'}, sir. The speed did NOT change."
        else:
            change({"voice": {"rate": new}})
            out.update(changed=True, line=f"Very well, sir. Speaking {'faster' if up else 'slower'}. Speed is now {new}.")
    elif kind == "volume":
        up = arg in ("louder", "up")
        cur, new = _step("voice.volume", 0.2 if up else -0.2, 0.0, 1.0)
        if new == cur:
            out["line"] = f"The volume is already at {'full' if up else 'its lowest'}, sir. It did NOT change."
        else:
            change({"voice": {"volume": new}})
            out.update(changed=True, line=f"Very well, sir. {'Louder' if up else 'Quieter'}. Volume is now {new}.")
    elif kind == "mute":
        on = arg == "mute"
        if on:
            out.update(changed=S("voice.mute") is not True, line="Muting now, sir. I shall continue in writing.")
        else:
            out.update(changed=S("voice.mute") is True, line="Voice back on, sir.")
        change({"voice": {"mute": on}})
    elif kind == "voice_reset":
        d = DEFAULT_SETTINGS["voice"]
        change({"voice": {"name": d["name"], "rate": d["rate"], "pitch": d["pitch"], "volume": d["volume"]}})
        out.update(changed=True, line="My voice is back to its defaults, sir.")
    elif kind == "voice_old":
        change({"voice": {"name": ""}})
        out.update(changed=True, line="Very well, sir. Back to my old voice, the one built into your browser.")
    elif kind == "voice_jarvis" and VS_DEFAULT in voicestudio_voices():
        change({"voice": {"name": "vs:" + VS_DEFAULT}})
        warm_voicestudio()
        out.update(changed=True, line="Very well, sir. My own voice, from VoiceStudio on this machine.")
    elif kind == "voice_jarvis":
        change({"voice": {"name": "azure:" + AZURE_DEFAULT_VOICE}})
        out.update(changed=True, line="Very well, sir. The Jarvis voice it is." + ("" if azure_creds() else " I must warn you the Azure key is missing, so I will fall back to my old voice until it is restored."))
    elif kind == "voice_name":
        az = azure_voice_for(arg)
        if az:
            change({"voice": {"name": "azure:" + az}})
            out.update(changed=True, line=f"Very well, sir. I shall use the {AZURE_VOICES[az]['label'].split(' (')[0]} voice.")
        else:
            out.update(route="voice_name", name=arg, line="")
    elif kind == "call_me":
        change({"persona": {"address": arg}})
        out.update(changed=True, line=f"Very well, {arg}. I shall call you {arg}.")
    elif kind == "wake_word":
        change({"listen": {"wake_word": arg}})
        out.update(changed=True, line=f"My wake word is now {arg}, sir. In hands-free mode, begin your sentences with {arg}.")
    elif kind == "rename_self":
        change({"persona": {"name": arg}})
        out.update(changed=True, line=f"Very well, sir. I shall answer to {arg}. My wake word is still {S('listen.wake_word')}.")
    elif kind == "set_model":
        model, brain = arg
        name = next((n for n in brains() if n.lower() == brain.lower()), brain)
        ok, line = set_brain_model(name, model)
        out.update(changed=ok, line=line)
    elif kind == "reply_length":
        v = {"shorter": "short", "short": "short", "longer": "long", "long": "long", "normal": "normal"}[arg]
        change({"persona": {"reply_length": v}})
        out.update(changed=True, line=f"Very well, sir. My replies are now {v}.")
    out["settings"] = get_settings()
    return out


def azure_voice_for(q):
    """Map a spoken voice name ("thomas", "ryan hd", "Ryan Neural") to an Azure voice id, or None."""
    k = re.sub(r"[^a-z0-9 ]", "", (q or "").lower()).strip()
    k = re.sub(r"\s+(?:neural|voice)$", "", k)
    for vid, spec in AZURE_VOICES.items():
        if k in spec["say"] or k == re.sub(r"[^a-z0-9 ]", "", vid.lower()):
            return vid
    return None


def swap_brain(target):
    """Runtime-only swap. Returns the receipt: {changed, brain, model, line}."""
    with LOCK:
        before = STATE["brain"]
        e = brains().get(target)
        if e is None:
            return {"changed": False, "brain": before, "model": current_entry()["model"], "line": f"There is no brain called {target}, sir. The brain did NOT change."}
        if target in STATE["disabled"]:
            return {"changed": False, "brain": before, "model": current_entry()["model"], "line": f"I cannot use the {target} brain, sir: {STATE['disabled'][target]}. The brain did NOT change."}
        if key_missing(e):
            return {"changed": False, "brain": before, "model": current_entry()["model"], "line": f"The key for the {target} brain is missing from config.json, sir. The brain did NOT change."}
        STATE["brain"] = target
        if target == "uncensored":
            line = random.choice(UNCENSORED_LINES).format(model=e["model"])
        elif target == "normal":
            line = random.choice(NORMAL_LINES)
        else:
            line = f"Now on the {target} brain, sir: {e['model']}."
        return {"changed": before != target, "brain": target, "model": e["model"], "line": line}


def compare_one(question, names=None):
    """Each brain answers in a fresh conversation with no shared history, all at the same time (the slowest one sets the wait).
    Does not change the live brain. Each row names the model that really answered."""
    names = [n for n in (names or list(brains())) if n in brains()]
    rows = {}

    def one(name):
        e = brains()[name]
        t0 = time.time()
        _TL.last_model = None
        try:
            ans, err = send_to_brain(name, build_system(name), [{"role": "user", "content": question}]), None
        except Exception as ex:
            ans, err = f"(no answer: {ex})", str(ex)
        rows[name] = {"brain": name, "model": getattr(_TL, "last_model", None) or e["model"], "answer": ans, "seconds": round(time.time() - t0, 1), "error": err}
    ths = [threading.Thread(target=one, args=(n,), daemon=True) for n in names]
    for t in ths:
        t.start()
    for t in ths:
        t.join(200)
    return [rows.get(n) or {"brain": n, "model": brains()[n]["model"], "answer": "(no answer: timed out)", "seconds": 200, "error": "timed out"} for n in names]


def compare_names(scope):
    """'both' = the normal and uncensored brains (or the first two); anything else = every brain that is not switched off."""
    bs = [n for n in brains() if n not in STATE["disabled"] and not key_missing(brains()[n])]
    if scope == "both":
        pair = [n for n in ("normal", "uncensored") if n in bs]
        return pair if len(pair) == 2 else bs[:2]
    return bs


def compare_line(rows):
    """What is spoken: each brain's answer in turn, named."""
    parts = []
    for r in rows:
        ans = r["answer"] if not r.get("error") else f"no answer, {r['error'][:80]}"
        parts.append(f"The {r['brain']} brain says: {ans.strip()}")
    return "\n\n".join(parts)


# ---- screen vision
SCREEN_SYSTEM = ("You are looking at a screenshot of the user's Windows screen, taken just now. Answer the question about it in plain spoken prose, "
                 "two to four sentences, no markdown or lists. Name the app and what matters. Read exact text (an error, a number) when it is asked for. "
                 "Do not guess at what is not visible.")
CAMERA_SYSTEM = ("You are looking through the user's webcam; the photo was taken just now and the person in it is the user. Answer in plain spoken prose, "
                 "two to four sentences, no markdown or lists. Describe what is asked (what they hold, what they wear, the room) warmly and concretely. "
                 "Do not guess at identity, age or health, and do not guess at what is not visible.")


def vision_ask(question, screen="primary", brain=None, image=None):
    """Screenshot (or a given (mime, bytes) image such as a webcam frame) + one vision request on a brain's model. Returns a tool-style dict."""
    name = brain or STATE["brain"]
    e = brains()[name]
    if e.get("provider") != "openai" or key_missing(e):
        name = next((n for n, b in brains().items() if b.get("provider") == "openai" and not key_missing(b) and n not in STATE["disabled"]), None)
        if not name:
            return {"ok": False, "error": "no brain that can take images is available"}
        e = brains()[name]
    try:
        mime, png = image if image else ("image/png", actions.capture_screen_png(screen))
    except Exception as ex:
        return {"ok": False, "error": str(ex)[:200]}
    import base64
    url = f"data:{mime};base64," + base64.b64encode(png).decode()
    system = persona_text() + "\n\n" + (CAMERA_SYSTEM if image else SCREEN_SYSTEM) + (("\n\n" + e["system_suffix"]) if e.get("system_suffix") else "")
    payload = {"max_tokens": 900, "messages": [{"role": "system", "content": system},
                                               {"role": "user", "content": [{"type": "text", "text": question}, {"type": "image_url", "image_url": {"url": url}}]}]}
    prev = getattr(_TL, "on_text", None)
    _TL.on_text = None          # a vision answer is returned, not streamed into someone else's turn
    _TL.last_model = None
    try:
        msg = _call(e, payload, 120)
    except Exception as ex:
        return {"ok": False, "error": f"the {name} brain could not read the screen: {str(ex)[:160]}"}
    finally:
        _TL.on_text = prev
    return {"ok": True, "result": (msg.get("content") or "").strip(), "model": getattr(_TL, "last_model", None) or e["model"], "bytes": len(png)}


# ---- the whole computer as orbs (drives > top folders > projects > their folders); read only, names only
PC_MAP = {"t": 0, "g": None}
PC_SKIP = re.compile(r"^(\$|System Volume Information|Recovery|PerfLogs|Windows|ProgramData|Config\.Msi|MSOCache|node_modules|__pycache__|\.git|AppData|"
                     r"Program Files.*|Intel|AMD|NVIDIA|OneDriveTemp|Documents and Settings|swapfile|hiberfil|pagefile|DumpStack).*$", re.I)


def pc_map(max_nodes=450):
    if PC_MAP["g"] and time.time() - PC_MAP["t"] < 600:
        return PC_MAP["g"]
    import string
    HOME = actions.HOME
    nodes, links = [], []

    def add(label, group, path, parent=None, kind="folder"):
        if len(nodes) >= max_nodes:
            return None
        i = len(nodes)
        nodes.append({"id": i, "label": label, "group": group, "path": path, "kind": kind, "excerpt": path})
        if parent is not None:
            links.append({"source": parent, "target": i})
        return i

    def subdirs(p, limit):
        try:
            with os.scandir(p) as it:
                ds = [d for d in it if d.is_dir(follow_symlinks=False) and not PC_SKIP.match(d.name) and not d.name.startswith(".")]
        except OSError:
            return []
        return sorted(ds, key=lambda d: d.name.lower())[:limit]

    root = add("This PC", "pc", "This PC", kind="pc")
    drives = [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
    proj_roots = [p for p in (os.path.join(HOME, "Projects"), os.path.join(HOME, "source", "repos"), os.path.join(HOME, "Documents", "GitHub"), ROOT) if os.path.isdir(p)]
    home_drive = None
    for d in drives:
        di = add(d.rstrip("\\"), "drive " + d[0], d, root, "drive")
        if d[0].lower() == HOME[0].lower():
            home_drive = di
        for s in subdirs(d, 30):
            add(s.name, "drive " + d[0], s.path, di)
    home = add("Home (" + os.path.basename(HOME) + ")", "home", HOME, home_drive if home_drive is not None else root)
    for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", ".agents", ".claude", ".config"):
        p = os.path.join(HOME, name)
        if os.path.isdir(p):
            add(name, "home", p, home)
    nproj = 0
    for pr in proj_roots:
        if not os.path.isdir(pr):
            continue
        pi = next((n["id"] for n in nodes if n["path"].lower() == pr.lower()), None)
        if pi is None:
            pi = add(os.path.basename(pr), "projects", pr, home)
        kids = [pr] if os.path.normcase(pr) == os.path.normcase(ROOT) else [s.path for s in subdirs(pr, 40)]
        for k in kids:
            ki = next((n["id"] for n in nodes if n["path"].lower() == k.lower()), None)
            if ki is None:
                ki = add(os.path.basename(k), "projects", k, pi, "project")
            nproj += 1
            for s in subdirs(k, 8):
                add(s.name, "project files", s.path, ki)
    g = {"nodes": nodes, "links": links, "drives": len(drives), "projects": nproj}
    PC_MAP.update(t=time.time(), g=g)
    return g


# ---- morning briefing
def state_open_items(path=None, limit=8):
    """The newest dated headings of a status file (set JARVIS_STATE_MD to a Markdown file) and their 'NOT DONE' / 'NOT TESTED' / 'Await' / 'blocked' lines (the open items)."""
    path = path or os.environ.get("JARVIS_STATE_MD", "")
    heads, opens = [], []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            cur = None
            for i, ln in enumerate(f):
                if i > 4000:
                    break
                if ln.startswith("## "):
                    cur = re.sub(r"\s+-\s+(?:\d{4}-\d{2}-\d{2}|[A-Z][a-z]{2,8}\.?\s+\d{1,2},?\s+\d{4}|[A-Z]{3,9}\s+\d{1,2},?\s+\d{4}).*$", "", ln[3:].strip())
                    if len(heads) < 6:
                        heads.append(cur)
                elif cur and len(opens) < limit and re.search(r"\b(NOT DONE|NOT TESTED|Await|awaiting|blocked|pending)\b", ln, re.I):
                    t = re.sub(r"[`*\[\]]+", "", ln.strip(" -\n"))
                    opens.append(f"{cur}: {t[:220]}")
    except OSError:
        return [], []
    return heads, opens


def briefing_facts():
    now = datetime.datetime.now()
    heads, opens = state_open_items()
    pend = reminders.pending()
    return {
        "time": now.strftime("%A %d %B, %I:%M %p"),
        "jobs": jobs_status_line(),
        "reminders": [f"{p['kind']} at {reminders.spoken_time(p['due'])}: {p['text'] or p.get('label') or 'timer'}" for p in pend[:6]],
        "calendar": "unavailable (the calendar connection needs a fresh sign-in)",
        "email": "unavailable (the mail connection needs a fresh sign-in)",
        "projects": heads, "open_items": opens,
    }


BRIEF_SYSTEM = ("Give the user a spoken morning briefing from the FACTS below only. Five to eight plain sentences, no markdown, no lists. "
                "Order: greet by time of day; anything running or due soon (jobs, reminders); then the two or three open items that matter most; "
                "say in one short clause that calendar and email are not connected right now if they are unavailable. Never invent an event, a message or a number.")


def briefing():
    f = briefing_facts()
    facts = json.dumps(f, ensure_ascii=False, indent=1)
    try:
        line = send_to_brain(STATE["brain"], persona_text() + "\n\n" + BRIEF_SYSTEM, [{"role": "user", "content": "FACTS:\n" + facts}], fury=False)
    except BrainError:
        bits = [f"Good {'morning' if datetime.datetime.now().hour < 12 else 'afternoon' if datetime.datetime.now().hour < 18 else 'evening'}, sir.", f["jobs"]]
        if f["reminders"]:
            bits.append("Coming up: " + "; ".join(f["reminders"][:3]) + ".")
        if f["open_items"]:
            bits.append("Open items: " + "; ".join(spoken_title(o) for o in f["open_items"][:3]) + ".")
        bits.append("Calendar and email are not connected right now.")
        line = " ".join(bits)
    return line, f


# ---- reminders and timers
def reminder_set_line(kind, what, due):
    try:
        item = reminders.add(kind, what if kind == "reminder" else "", due, label=what if kind == "timer" else None)
    except ValueError as ex:
        return f"I could not set that, sir: {ex}."
    left = reminders.spoken_duration(item["due"] - time.time())
    if kind == "timer":
        return f"Timer set for {left}, sir{(' for ' + what) if what else ''}. It is number {item['id']}."
    return f"Very well, sir. I shall remind you to {re.sub(r'^to ', '', what)} at {reminders.spoken_time(item['due'])}, in {left}."


def reminders_list_line():
    p = reminders.pending()
    if not p:
        return "You have no reminders or timers set, sir."
    parts = []
    for i in p[:8]:
        left = reminders.spoken_duration(max(1, i["due"] - time.time()))
        if i["kind"] == "timer":
            parts.append(f"timer {i['id']}{(' for ' + i['label']) if i.get('label') else ''}, {left} left")
        else:
            parts.append(f"reminder {i['id']} at {reminders.spoken_time(i['due'])}: {i['text']}")
    more = f" And {len(p) - 8} more." if len(p) > 8 else ""
    return f"You have {len(p)}, sir: " + "; ".join(parts) + "." + more


def reminders_cancel_line(ref, kind):
    gone = reminders.cancel(ref, kind)
    what = kind or "reminder or timer"
    if not gone:
        return f"There is no {what}{(' number ' + ref) if ref not in ('all', 'latest') else ''} to cancel, sir."
    if len(gone) == 1:
        g = gone[0]
        return f"Cancelled {g['kind']} {g['id']}{(': ' + g['text']) if g['text'] else ''}, sir."
    return f"Cancelled {len(gone)} {(kind + 's') if kind else 'reminders and timers'}, sir."


def announce_reminder(item, late=0.0):
    what = item["text"] or item.get("label") or ""
    if item["kind"] == "timer":
        line = f"Your timer{(' for ' + what) if what else ''} is done, sir."
    else:
        line = f"Sir, you asked me to remind you: {what}."
    if late > 120:
        line += f" I am {reminders.spoken_duration(late)} late; I was not running when it came due."
    actions.add_event("reminder", item["id"], sirify(line))


def _ago(seconds):
    m = int(seconds // 60)
    return "under a minute" if m < 1 else f"{m} minute{'s' if m != 1 else ''}"


def spoken_title(title):
    """A job title read aloud: paths become file names, and it ends on a whole word."""
    t = re.sub(r"[A-Za-z]:[\\/](?:[\w .~-]+[\\/])*[\w.~-]+", lambda m: re.split(r"[\\/]", m.group(0))[-1], title or "")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > 70:
        t = t[:70].rsplit(" ", 1)[0]
    return t.rstrip(" ,;:-")


def jobs_status_line():
    with actions.LOCK:
        alljobs = sorted(list(actions.JOBS.values()), key=lambda j: j["started"])
    run = [j for j in alljobs if j["status"] == "running"]
    if not run:
        recent = alljobs[-1:]
        if recent:
            j = recent[0]
            return f"Nothing is running at the moment, sir. The last one, job {j['id']}, {j['status']}: {spoken_title(j['title'])}."
        return "I am not working on anything at the moment, sir."
    parts = [f"job {j['id']}, {spoken_title(j['title'])}, {_ago(time.time() - j['started'])} in" for j in run]
    return f"I am running {len(run)} job{'s' if len(run) != 1 else ''}, sir: " + "; ".join(parts) + "."


def jobs_stop_line(ref):
    res = actions.stop_job(ref)
    if not res["ok"]:
        return f"{res['error'][:1].upper() + res['error'][1:]}, sir."
    ids = res["stopped"]
    deadline = time.time() + 10
    while time.time() < deadline and any(actions.JOBS[i]["status"] == "running" for i in ids):
        time.sleep(0.2)
    still = [i for i in ids if actions.JOBS[i]["status"] == "running"]
    if not ids:
        return "There is nothing running to stop, sir."
    names = ", ".join(f"job {i}" for i in ids)
    return f"I have asked {names} to stop, sir, but it has not confirmed yet." if still else f"Stopped {names}, sir."


def handle_route(text):
    r = match_route(text)
    if not r:
        return None
    out = _handle_route(r, text)
    if out and isinstance(out.get("line"), str):
        out["line"] = sirify(out["line"])
    return out


def write_teardown_note(target, verdict, r):
    """The teardown report as an Obsidian note (vault\\Jarvis\\Teardowns), shown by the HUD's report card."""
    rep = actions.REV.get("report") or {}
    try:
        d = os.path.join(STATE["cfg"].get("notes_dir") or DEFAULT_NOTES_DIR, "Jarvis", "Teardowns")
        os.makedirs(d, exist_ok=True)
        name = re.sub(r"[^\w.-]+", "-", re.sub(r"^https?://", "", target)).strip("-")[:60] + time.strftime("-%Y%m%d-%H%M")
        md = os.path.join(d, name + ".md")
        stack = "\n".join("- " + s for s in rep.get("stack") or []) or "- (nothing recognised)"
        with open(md, "w", encoding="utf-8") as f:
            f.write(f"# Teardown: {target}\n\nTaken apart by Jarvis with REA on {time.strftime('%Y-%m-%d %H:%M')}.\n\n## The answer\n\n{verdict}\n\n"
                    f"## The stack\n\n{stack}\n\n## Files\n\n- Evidence: `{r.get('report')}`\n" + (f"- Screenshot: `{r.get('screenshot')}`\n" if r.get("screenshot") else ""))
        with actions.LOCK:
            rep.update(md=md, verdict=verdict)
            actions.REV["report"] = rep
    except OSError:
        with actions.LOCK:
            rep.update(verdict=verdict)
            actions.REV["report"] = rep


def _handle_route(r, text):
    kind, arg = r
    if kind == "swapto" or kind in brains():
        out = swap_brain(arg if kind == "swapto" else kind)
        out["route"] = "swap"
        return out
    if kind in SETTING_KINDS:
        return setting_route(kind, arg)
    if kind == "jobs_status":
        return {"route": "jobs", "line": jobs_status_line(), "brain": STATE["brain"], "model": current_entry()["model"]}
    if kind == "jobs_stop":
        return {"route": "jobs", "line": jobs_stop_line(arg), "brain": STATE["brain"], "model": current_entry()["model"]}
    if kind == "which":
        e = current_entry()
        line = f"I'm on the {STATE['brain']} brain, sir: {e['model']}"
        if e.get("fallback"):
            line += f", with {e['fallback']} as the backup"
        last = STATE.get("last_reply_model")
        if last and last != e["model"]:
            line += f". The last answer came from {last}"
        rc = realtime_creds()
        if rc:
            line += f". {rc['deployment']} listens"
            v = str(S("voice.name"))
            line += " and the " + v[3:] + " voice speaks" if live_text_only() else " and speaks"
        return {"route": "which", "brain": STATE["brain"], "model": e["model"], "line": line + "."}
    if kind == "remember":
        out = remember(text)
        e = current_entry()
        out.update(brain=STATE["brain"], model=e["model"])
        return out
    e = current_entry()
    base = {"brain": STATE["brain"], "model": e["model"]}
    if kind == "compare":
        q, scope = arg
        names = compare_names(scope)
        if len(names) < 2:
            return dict(base, route="compare_none", line="I need two working brains to compare, sir, and I only have one right now.")
        rows = compare_one(q, names)
        return dict(base, route="compare", question=q, rows=rows, line=compare_line(rows))
    if kind == "screen":
        q, screen = arg
        r = vision_ask(q or "What is on my screen right now?", screen)
        if not r["ok"]:
            return dict(base, route="screen", ok=False, line=f"I could not look at your screen, sir: {r['error']}.")
        return dict(base, route="screen", ok=True, line=r["result"], model=r["model"])
    if kind == "camera":
        r = actions.t_look_at_camera({"question": arg or "Look at me."})
        if not r.get("ok"):
            return dict(base, route="screen", ok=False, line=f"I could not see through the camera, sir: {r['error']}.")
        return dict(base, route="screen", ok=True, line=r["result"], model=r.get("model") or e["model"])
    if kind == "reverse":
        def work(target=arg):
            try:
                r = actions.t_reverse_engineer({"target": target})
                if r.get("ok"):
                    line = summarise_for_voice(f"Reverse engineering of {target}. Say how it is built (framework, libraries, 3D or not, APIs) "
                                               f"in two or three spoken sentences. Evidence:\n{r['result']}")
                    line = (line or f"I took {target} apart, sir.") + " The full report is on screen and in Obsidian."
                    write_teardown_note(target, line, r)
                else:
                    line = f"I could not take {target} apart, sir: {r.get('error')}."
            except Exception as ex:
                line = f"Reverse engineering {target} failed, sir: {str(ex)[:160]}."
            actions.add_event("reverse", None, line)
        threading.Thread(target=work, daemon=True).start()
        return dict(base, route="reverse", target=arg, line=f"Taking {arg} apart now, sir. I'll tell you what I find in about half a minute.")
    if kind == "pcmap":
        if arg == "notes":
            return dict(base, route="pcmap", view="notes", line="Back to your notes, sir.")
        g = pc_map()
        return dict(base, route="pcmap", view="pc", graph=g,
                    line=f"Here is your computer, sir: {g['drives']} drives, {g['projects']} projects and {len(g['nodes'])} folders in all. Click an orb to open it.")
    if kind == "briefing":
        line, facts = briefing()
        return dict(base, route="briefing", line=line, facts=facts, model=STATE.get("last_reply_model") or e["model"])
    if kind == "reminder_set":
        return dict(base, route="reminder", line=reminder_set_line(*arg), items=reminders.pending())
    if kind == "reminders_list":
        return dict(base, route="reminder", line=reminders_list_line(), items=reminders.pending())
    if kind == "reminders_cancel":
        return dict(base, route="reminder", line=reminders_cancel_line(*arg), items=reminders.pending())


# ------------------------------------------------------------------ HTTP
MIME = {".webmanifest": "application/manifest+json", ".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8", ".css": "text/css", ".json": "application/json", ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon",
        ".mjs": "application/javascript; charset=utf-8", ".wasm": "application/wasm", ".task": "application/octet-stream", ".jpg": "image/jpeg"}


class Handler(BaseHTTPRequestHandler):
    server_version = "Jarvis"

    def log_message(self, *a):
        pass

    def _host_ok(self):
        port = self.server.server_address[1]
        if (self.headers.get("Host") or "") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        origin = self.headers.get("Origin")  # a page on another site must not be able to change settings
        return origin is None or origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"error": "bad host"})
        path = self.path.split("?", 1)[0]
        q = dict(urllib.parse.parse_qsl(self.path.split("?", 1)[1])) if "?" in self.path else {}
        if path == "/api/actions":
            out = actions.summary()
            out["settings"] = {k: S("actions." + k) for k in DEFAULT_SETTINGS["actions"]}
            out["tools"] = list(actions.TOOLS)
            return self._json(200, out)
        if path == "/api/jobs/log":
            j = actions.find_job(q.get("id"))
            if not j:
                return self._json(404, {"error": "no such job"})
            return self._json(200, {"job": {k: v for k, v in actions.public_job(j).items() if k not in ("err", "log")}, "log": actions.job_log(j["id"], 20000)})
        if path == "/api/turn":
            try:
                since = int(q.get("since") or 0)
            except ValueError:
                since = 0
            try:
                wait = float(q.get("wait") or 0)
            except ValueError:
                wait = 0.0
            return self._json(200, turn_poll(q.get("id", ""), since, wait))
        if path == "/api/pcmap":
            return self._json(200, pc_map())
        if path == "/api/rev":
            with actions.LOCK:
                rv = dict(actions.REV)
                rep = dict(rv.get("report") or {})
            rv["report"] = {k: rep.get(k) for k in ("url", "stack", "verdict")} if rep else None
            if rep:
                rv["report"].update(has_shot=bool(rep.get("shot")), has_note=bool(rep.get("md")))
            rv["steps"] = actions.REV_STEPS
            return self._json(200, rv)
        if path == "/api/rev/shot":
            shot = (actions.REV.get("report") or {}).get("shot")
            if not shot or not os.path.isfile(shot):
                return self._json(404, {"error": "no screenshot"})
            with open(shot, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/events":
            try:
                since = int(q.get("since") or 0)
            except ValueError:
                since = 0
            with actions.LOCK:
                evs = [e for e in actions.EVENTS if e["seq"] > since]
                nxt = actions.EVENTS[-1]["seq"] if actions.EVENTS else 0
            return self._json(200, {"events": evs, "next": nxt, "running": len(actions.running_jobs()), "boot": BOOT_ID})
        if path == "/api/state":
            e = current_entry()
            return self._json(200, {"brain": STATE["brain"], "model": e["model"], "notes": len(STATE["nodes"]), "boot_brain": STATE["cfg"].get("boot_brain")})
        if path == "/api/settings":
            return self._json(200, public_settings())
        if path == "/api/models":
            if q.get("source") in PROVIDERS:
                ids = provider_models(q["source"])
                return self._json(200, {"models": ids or [], "error": None if ids else f"cannot reach {q['source']}: set its API key (see the README) and try again"})
            if q.get("source") == "ollama":
                ids = ollama_models()
                return self._json(200, {"models": ids or [], "error": None if ids else ("Ollama is not running on this computer" if ids is None else "Ollama has no models pulled yet")})
            ids = live_models()
            return self._json(200 if ids is not None else 502, {"models": ids or [], "error": None if ids is not None else "model list unreachable"})
        if path == "/api/reminders":
            return self._json(200, {"items": reminders.pending()})
        if path == "/api/export":
            data = json.dumps(export_settings(), indent=2).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Disposition", 'attachment; filename="jarvis-settings.json"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/":
            path = "/index.html"
        # another website could load our files with a <script> tag (graph-data.js holds every note title): only our own page may
        if self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
            return self._json(403, {"error": "cross-site"})
        rel = os.path.normpath(path.lstrip("/"))
        full = os.path.abspath(os.path.join(VIEWER, rel))
        if not full.startswith(VIEWER + os.sep) or not os.path.isfile(full):
            return self._json(404, {"error": "not found"})
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(os.path.splitext(full)[1].lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _api(self, body):
        path = self.path
        sync_actions()
        if path == "/api/settings":
            changed = apply_patch(body)
            out = public_settings()
            out["changed"] = changed
            return self._json(200, out)
        if path == "/api/brains":
            r = brain_action(body)
            out = public_settings()
            out["result"] = r
            return self._json(200, out)
        if path == "/api/import":
            import_settings(body)
            return self._json(200, public_settings())
        if path == "/api/jobs/start":
            return self._json(200, {"job": actions.public_job(actions.start_job(body.get("task"), body.get("agent"), body.get("cwd")))})
        if path == "/api/jobs/stop":
            r = actions.stop_job(body.get("id") or "latest")
            return self._json(200 if r["ok"] else 404, r)
        if path == "/api/tool":      # direct tool run (tests, Settings); same Host/Origin guard as every other route
            return self._json(200, actions.run_tool(str(body.get("tool") or ""), body.get("args") or {}))
        if path == "/api/reset":
            reset_settings()
            return self._json(200, public_settings())
        if path == "/api/reindex":
            return self._json(200, reindex())
        if path == "/api/rev/open":
            md = (actions.REV.get("report") or {}).get("md")
            if not md or not os.path.isfile(md):
                return self._json(404, {"error": "no report note"})
            return self._json(200, actions.t_open_program({"target": "obsidian://open?path=" + urllib.parse.quote(md)}))
        if path == "/api/restart":
            self._json(200, {"restarting": True})
            return restart_self()
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok():
            return self._json(403, {"error": "bad host"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > 2_000_000:
                return self._json(413, {"error": "body too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json(400, {"error": "bad json"})
        if not isinstance(body, dict):
            return self._json(400, {"error": "bad json"})
        if self.path == "/api/realtime/connect":
            try:
                return self._json(200, realtime_connect(body.get("sdp")))
            except RealtimeError as ex:
                return self._json(ex.status, {"error": str(ex)})
        if self.path == "/api/realtime/log":
            realtime_log(body.get("user") if isinstance(body.get("user"), str) else "", body.get("assistant") if isinstance(body.get("assistant"), str) else "")
            return self._json(200, {"ok": True})
        if self.path == "/api/tts":
            try:
                num = lambda k: body[k] if isinstance(body.get(k), (int, float)) and not isinstance(body.get(k), bool) else None
                vname = body.get("voice") if isinstance(body.get("voice"), str) else S("voice.name")
                if vname.startswith("vs:"):
                    data = synth_voicestudio(body.get("text") if isinstance(body.get("text"), str) else "", vname[3:], rate=num("rate"))
                else:
                    data = synth_azure(body.get("text") if isinstance(body.get("text"), str) else "",
                                   voice=body.get("voice") if isinstance(body.get("voice"), str) else None,
                                   style=body.get("style") if body.get("style") in AZURE_STYLES else None, rate=num("rate"), pitch=num("pitch"))
            except TTSError as ex:
                return self._json(ex.status, {"error": str(ex)})
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return self.wfile.write(data)
        try:
            if self.path.startswith("/api/"):
                return self._api(body)
        except ValueError as ex:
            return self._json(400, {"error": str(ex)})
        except Exception as ex:
            return self._json(500, {"error": type(ex).__name__})
        text = (body.get("text") or "").strip()
        if not text:
            return self._json(400, {"error": "empty"})
        try:
            if self.path == "/route":
                if body.get("dry") is True:   # does this sentence match a route? Nothing is executed.
                    m = match_route(text)
                    return self._json(200, {"route": m[0] if m else None})
                r = handle_route(text)
                return self._json(200, r or {"route": None})
            if self.path == "/chat":
                turn = body.get("turn") if isinstance(body.get("turn"), str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", body["turn"]) else None
                return self._json(200, chat(text, turn, body.get("stream") is True))
            if self.path == "/forget-test":  # preflight cleanup only: removes the LAST node if it is a preflight test capture
                with LOCK:
                    n = STATE["nodes"][-1]
                    if n["group"] != "captures" or "preflight-test" not in STATE["docs"].get(n["id"], ""):
                        return self._json(409, {"removed": False})
                    path = next((os.path.join(captures_dir(), f) for f in os.listdir(captures_dir()) if os.path.splitext(f)[0] == n["label"]), None)
                    STATE["nodes"].pop(); STATE["docs"].pop(n["id"], None)
                    STATE["links"] = [l for l in STATE["links"] if n["id"] not in (l["source"], l["target"])]
                    persist_graph()
                    if path:
                        os.remove(path)
                return self._json(200, {"removed": True})
            if self.path == "/remember":
                r = remember(text)
                e = current_entry()
                r.update(brain=STATE["brain"], model=e["model"])
                return self._json(200, r)
        except Exception as ex:
            return self._json(500, {"error": f"{type(ex).__name__}", "answer": "Something broke on my side, sir, and I will not pretend otherwise."})
        self._json(404, {"error": "not found"})


def sync_actions():
    """Push the live Settings > Actions values (and the proxy address) into the actions module."""
    base = next((e for e in brains().values() if e.get("provider") == "openai" and not key_missing(e) and e.get("source") not in ("ollama", *PROVIDERS)), None)
    base = base or {"base_url": "", "api_key": ""}   # no local model server: coding agents use their own login
    actions.configure(max_jobs=S("actions.max_jobs"), job_timeout_min=S("actions.job_timeout_min"), agent=S("actions.agent"), agent_model=S("actions.agent_model"),
                      use_mcp=S("actions.use_mcp"), progress_min=S("actions.progress_min"), base_url=base["base_url"], api_key=base["api_key"])


def summarise_for_voice(text):
    """A finished job's long report becomes one or two spoken sentences, through whichever brain is live."""
    system = persona_text() + "\n\nSummarise the report below for the user in ONE or TWO plain spoken sentences: what was done and the one fact that matters. No markdown, no lists. Do not add anything that is not in the report."
    return send_to_brain(STATE["brain"], system, [{"role": "user", "content": text}], fury=False)   # a report is not the user talking


def init():
    STATE["cfg"] = load_config()
    STATE["brain"] = STATE["cfg"]["boot_brain"]  # every start boots on boot_brain
    build_fury()
    load_index()
    actions.SUMMARIZER = summarise_for_voice
    actions.VISION = vision_ask
    sync_actions()
    reminders.FIRE = announce_reminder
    if os.environ.get("JARVIS_NO_REMINDERS") != "1":
        reminders.start()
    threading.Thread(target=actions.known_folders, daemon=True).start()   # warm the folder lookup (it asks PowerShell once)


def main():
    init()
    check_models()
    port = STATE["cfg"].get("port", 4733)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    STATE["running_port"] = port
    print(f"Jarvis Workshop on http://127.0.0.1:{port}  brain={STATE['brain']} ({current_entry()['model']})  notes={len(STATE['nodes'])}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
