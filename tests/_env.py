"""Shared test setup. The suites talk to a real OpenAI-compatible model server; point them at yours:

  JARVIS_TEST_BASE_URL   default http://127.0.0.1:4000/v1   (must be on this PC)
  JARVIS_TEST_API_KEY    default sk-local
  JARVIS_TEST_MODEL, JARVIS_TEST_FALLBACK, JARVIS_TEST_MODEL_2, JARVIS_TEST_MODEL_3   four model ids that server lists

Importing this module also makes "Reset to defaults" land on those test brains instead of the OpenRouter ones."""
import json, os, tempfile

BASE = os.environ.get("JARVIS_TEST_BASE_URL", "http://127.0.0.1:4000/v1")
KEY = os.environ.get("JARVIS_TEST_API_KEY", "sk-local")
M_NORMAL = os.environ.get("JARVIS_TEST_MODEL", "model-a")
M_FALLBACK = os.environ.get("JARVIS_TEST_FALLBACK", "model-b")
M_UNC = os.environ.get("JARVIS_TEST_MODEL_2", "model-c")
M_UNC2 = os.environ.get("JARVIS_TEST_MODEL_3", "model-d")
for _k, _v in (("JARVIS_TEST_MODEL", M_NORMAL), ("JARVIS_TEST_FALLBACK", M_FALLBACK), ("JARVIS_TEST_MODEL_2", M_UNC), ("JARVIS_TEST_MODEL_3", M_UNC2)):
    os.environ[_k] = _v   # the browser tests (node) read the same names

BRAINS = {"normal": {"provider": "openai", "base_url": BASE, "model": M_NORMAL, "fallback": M_FALLBACK, "api_key": KEY, "extra_body": {}},
          "uncensored": {"provider": "openai", "base_url": BASE, "model": M_UNC, "api_key": KEY, "extra_body": {}}}
_f = os.path.join(tempfile.mkdtemp(prefix="jarvis-test-brains-"), "brains.json")
json.dump(BRAINS, open(_f, "w", encoding="utf-8"))
os.environ["JARVIS_DEFAULT_BRAINS"] = _f


def config(port=4733, notes_dir=""):
    return {"port": port, "notes_dir": notes_dir, "boot_brain": "normal", "brains": json.loads(json.dumps(BRAINS)), "settings": {}}
