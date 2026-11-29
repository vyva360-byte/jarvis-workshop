"""Runs tests/browser_actions_test.js against its own test server (port 4799, temp config and jobs folder) and a headless Chrome (port 9336).
Usage: python tests/run_browser_actions.py [test.js] [cdp-port] [start-url]   (any of the browser tests that take <cdp-port> <jarvis-port>)"""
import json, os, subprocess, sys, tempfile, time, urllib.request

TEST = sys.argv[1] if len(sys.argv) > 1 else "tests/browser_actions_test.js"
CDP = sys.argv[2] if len(sys.argv) > 2 else "9336"
START = sys.argv[3] if len(sys.argv) > 3 else "about:blank"   # browser_test.js needs the page already open, e.g. http://127.0.0.1:4799/?mute=1

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _env import BRAINS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jarvis-browser-actions-")
CFG = os.path.join(TMP, "config.json")
json.dump({"boot_brain": "normal", "port": 4799, "notes_dir": os.path.join(ROOT, "sample-notes"),
           "brains": BRAINS}, open(CFG, "w"))
env = dict(os.environ, JARVIS_CONFIG=CFG, JARVIS_JOBS_DIR=os.path.join(TMP, "jobs"))
srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
chrome_exe = next(p for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe") if os.path.isfile(p))
chrome = subprocess.Popen([chrome_exe, "--headless=new", "--remote-debugging-port=" + CDP, "--user-data-dir=" + os.path.join(TMP, "chrome"), "--no-first-run", "--disable-gpu", START],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(60):
        try:
            urllib.request.urlopen("http://127.0.0.1:4799/api/state", timeout=2)
            urllib.request.urlopen("http://127.0.0.1:%s/json/list" % CDP, timeout=2)
            break
        except Exception:
            time.sleep(0.5)
    r = subprocess.run(["node", TEST, CDP, "4799"], cwd=ROOT)
    sys.exit(r.returncode)
finally:
    for p in (chrome, srv):
        p.terminate()
    time.sleep(1)
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(chrome.pid)], capture_output=True)
