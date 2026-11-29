"""Tools added after reviewing AbuZar-Ansarii/Ultron and modelscope/ultron (2026-11-27).

Workspace modes, system and network status, documents, disk cleanup, meeting scribe, sentry camera,
weather, web search, YouTube, macros, local memory, git, uptime, multi-monitor windows,
role presets (201 souls from modelscope/ultron, Apache-2.0) and self-made plugin tools.
Registered into actions.TOOLS by register(), called at the end of actions.py.
"""
import ast, glob, html, json, os, re, shutil, sqlite3, subprocess, threading, time, urllib.parse, urllib.request

import actions as A

ROOT = A.ROOT
PLUGINS_DIR = os.path.join(ROOT, "plugins")
PRESETS_DIR = os.path.join(ROOT, "presets")
WORKSPACES = os.path.join(ROOT, "workspaces.json")
MACROS = os.path.join(ROOT, "macros.json")
MEMORY_DB = os.path.join(ROOT, "memory.db")
try:
    import certifi, ssl
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except Exception:
    SSL_CTX = None
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"}
S_ = {"type": "string"}
I_ = {"type": "integer"}


def jarvis_dir(*parts):
    p = os.path.join(A.known_folders()["documents"], "Jarvis", *parts)
    os.makedirs(p, exist_ok=True)
    return p


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def _get(url, timeout=15, headers=None):
    req = urllib.request.Request(url, headers=dict(UA, **(headers or {})))
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        return r.read().decode("utf-8", "replace")


# ------------------------------------------------------------------ system status
def t_system_status(a):
    import psutil
    cpu = psutil.cpu_percent(interval=0.6)
    vm = psutil.virtual_memory()
    disks = []
    for p in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(p.mountpoint)
            disks.append(f"{p.device} {u.percent:.0f}% used, {u.free // 2**30} GB free")
        except OSError:
            pass
    gpu = None
    if shutil.which("nvidia-smi"):
        code, out, _ = A._run_capture(["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
                                       "--format=csv,noheader,nounits"], 15)
        if code == 0 and out.strip():
            n, t, u, mu, mt = [x.strip() for x in out.strip().splitlines()[0].split(",")]
            gpu = f"{n}: {t} C, {u}% busy, {mu}/{mt} MB memory"
    top = sorted(psutil.process_iter(["name", "memory_info"]), key=lambda p: -(p.info["memory_info"].rss if p.info["memory_info"] else 0))[:6]
    up = int(time.time() - psutil.boot_time())
    net = psutil.net_io_counters()
    return {"ok": True, "cpu_percent": cpu, "cpu_cores": psutil.cpu_count(), "memory": f"{vm.percent:.0f}% used, {vm.available // 2**30} GB free of {vm.total // 2**30} GB",
            "gpu": gpu, "disks": disks, "uptime": f"{up // 86400} days {up % 86400 // 3600} hours", "processes": len(psutil.pids()),
            "top_memory": [f"{p.info['name']} {p.info['memory_info'].rss // 2**20} MB" for p in top if p.info["memory_info"]],
            "network_total": f"{net.bytes_recv // 2**20} MB in, {net.bytes_sent // 2**20} MB out since boot"}


# ------------------------------------------------------------------ network
def t_network_check(a):
    import psutil
    act = a.get("action") or "overview"
    if act == "overview":
        out = {"ok": True, "interfaces": {}}
        for name, addrs in psutil.net_if_addrs().items():
            st = psutil.net_if_stats().get(name)
            ips = [x.address for x in addrs if x.family == 2 and not x.address.startswith("169.254")]
            if ips and st and st.isup:
                out["interfaces"][name] = ips
        try:
            out["public_ip"] = _get("https://api.ipify.org", 8).strip()
        except Exception as ex:
            out["public_ip"] = f"unknown ({type(ex).__name__})"
        code, o, _ = A.run_ps("$g=(Get-NetRoute -DestinationPrefix 0.0.0.0/0 | Sort RouteMetric | Select -First 1).NextHop;"
                              "$r=Test-Connection $g -Count 3 -EA 0; $i=Test-Connection 1.1.1.1 -Count 3 -EA 0;"
                              "$d=Measure-Command { Resolve-DnsName example.com -DnsOnly -EA 0 | Out-Null };"
                              "\"$g|$([int]($r | Measure-Object -Property Latency -Average).Average)|$([int]($i | Measure-Object -Property Latency -Average).Average)|$([int]$d.TotalMilliseconds)\"", 40)
        try:
            g, gl, il, dn = o.strip().splitlines()[-1].split("|")
            out.update(router=g, router_ms=int(gl or 0), internet_ms=int(il or 0), dns_ms=int(dn or 0), internet=bool(il and int(il) > 0))
        except (ValueError, IndexError):
            out["latency_error"] = o.strip()[-200:]
        return out
    if act == "ports":
        rows = {}
        for c in psutil.net_connections("inet"):
            if c.status == "LISTEN":
                try:
                    pn = psutil.Process(c.pid).name() if c.pid else "?"
                except psutil.Error:
                    pn = "?"
                rows[f"{c.laddr.ip}:{c.laddr.port}"] = pn
        exposed = sorted(k for k in rows if not k.startswith(("127.", "::1")))
        return {"ok": True, "listening": [f"{k} {v}" for k, v in sorted(rows.items(), key=lambda x: int(x[0].rsplit(':', 1)[1]))][:120],
                "open_to_network": exposed[:60], "note": "open_to_network listens on every address; the Windows firewall may still block it"}
    if act == "connections":
        by = {}
        for c in psutil.net_connections("inet"):
            if c.status == "ESTABLISHED" and c.raddr:
                try:
                    pn = psutil.Process(c.pid).name() if c.pid else "?"
                except psutil.Error:
                    pn = "?"
                by.setdefault(pn, set()).add(c.raddr.ip)
        return {"ok": True, "by_program": {k: sorted(v)[:10] for k, v in sorted(by.items(), key=lambda x: -len(x[1]))[:30]}}
    if act == "devices":
        code, o, _ = A._run_capture(["arp", "-a"], 20)
        devs = re.findall(r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-f-]{17})\s+dynamic", o, re.I)
        return {"ok": True, "devices": [f"{ip} {mac}" for ip, mac in devs], "count": len(devs), "note": "devices this PC has talked to recently (ARP table)"}
    if act == "ping":
        host = str(a.get("host") or "").strip()
        if not re.fullmatch(r"[\w.:-]+", host):
            raise ValueError("host is required (a name or IP)")
        code, o, e = A._run_capture(["ping", "-n", "4", host], 30)
        return {"ok": code == 0, "result": A.clip(o.strip(), 1500)}
    raise ValueError("action must be overview, ports, connections, devices or ping")


# ------------------------------------------------------------------ documents
def t_read_document(a):
    p = A.expand_path(a.get("path"))
    if not os.path.isfile(p):
        return {"ok": False, "error": f"not a file: {p}"}
    ext = os.path.splitext(p)[1].lower()
    n = int(min(max(a.get("max_chars") or 12000, 500), 60000))
    if ext == ".pdf":
        import pypdf
        r = pypdf.PdfReader(p)
        pages = len(r.pages)
        text = "\n\n".join(f"[page {i + 1}]\n" + (pg.extract_text() or "") for i, pg in enumerate(r.pages[:200]))
        meta = {"pages": pages}
    elif ext == ".docx":
        import docx
        d = docx.Document(p)
        text = "\n".join(x.text for x in d.paragraphs)
        for t in d.tables:
            text += "\n" + "\n".join(" | ".join(c.text for c in row.cells) for row in t.rows)
        meta = {"paragraphs": len(d.paragraphs)}
    elif ext == ".pptx":
        import pptx
        pr = pptx.Presentation(p)
        out = []
        for i, s in enumerate(pr.slides, 1):
            out.append(f"[slide {i}]")
            out += [sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip()]
        text, meta = "\n".join(out), {"slides": len(pr.slides)}
    elif ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets[:10]:
            out.append(f"[sheet {ws.title}]")
            for row in ws.iter_rows(max_row=300, values_only=True):
                if any(v is not None for v in row):
                    out.append(" | ".join("" if v is None else str(v) for v in row))
        text, meta = "\n".join(out), {"sheets": wb.sheetnames}
    else:
        with open(p, "rb") as f:
            text = f.read(n * 4).decode("utf-8", "replace")
        meta = {}
    return dict({"ok": True, "path": p, "chars": len(text), "content": A.clip(text[:n], n), "truncated": len(text) > n}, **meta)


# ------------------------------------------------------------------ disk cleanup
def _clean_targets():
    la = os.environ.get("LOCALAPPDATA", "")
    return {"user temp": os.environ.get("TEMP", ""), "windows temp": r"C:\Windows\Temp", "crash dumps": os.path.join(la, "CrashDumps"),
            "pip cache": os.path.join(la, "pip", "Cache"), "npm cache": os.path.join(os.environ.get("APPDATA", ""), "npm-cache", "_cacache"),
            "thumbnail cache": os.path.join(la, r"Microsoft\Windows\Explorer")}


KEEP_IN_TEMP = re.compile(r"^(opencode|jarvis.*|claude.*|codex.*)$", re.I)   # agents' working folders live in TEMP


def _walk_old(root, days, thumbs=False):
    cut = time.time() - days * 86400
    for dp, dns, fns in os.walk(root):
        if os.path.normcase(dp) == os.path.normcase(root):
            dns[:] = [d for d in dns if not KEEP_IN_TEMP.match(d)]
        for fn in fns:
            if thumbs and not fn.lower().startswith(("thumbcache_", "iconcache_")):
                continue
            fp = os.path.join(dp, fn)
            try:
                st = os.stat(fp)
            except OSError:
                continue
            if st.st_mtime < cut:
                yield fp, st.st_size


def t_clean_disk(a):
    act = a.get("action") or "audit"
    days = max(1, int(a.get("older_than_days") or 2))
    report, freed, failed = {}, 0, 0
    for name, root in _clean_targets().items():
        if not root or not os.path.isdir(root):
            continue
        size = count = 0
        for fp, sz in _walk_old(root, days, thumbs=name == "thumbnail cache"):
            if act == "purge":
                try:
                    os.remove(fp)
                    freed += sz
                except OSError:
                    failed += 1
                    continue
            size += sz
            count += 1
        report[name] = f"{count} files, {size // 2**20} MB"
    if act == "audit":
        return {"ok": True, "older_than_days": days, "found": report,
                "note": "Nothing was deleted. Ask the user before action=purge (permanent delete of these cache and temp files). The Recycle Bin is system_control empty_recycle_bin."}
    if act == "purge":
        A.add_event("info", None, f"Disk cleanup finished, sir: {freed // 2**20} megabytes freed.")
        return {"ok": True, "freed_mb": freed // 2**20, "removed": report, "skipped_in_use": failed}
    raise ValueError("action must be audit or purge")


# ------------------------------------------------------------------ meeting scribe
SCRIBE = {"proc": None, "path": None, "started": 0}
_WHISPER = {}


def default_mic():
    ff = shutil.which("ffmpeg")
    code, out, err = A._run_capture([ff, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"], 20)
    mics = re.findall(r'"([^"]+)" \(audio\)', (out or "") + (err or ""))
    return next((m for m in mics if "yeti" in m.lower()), mics[0] if mics else None)


def transcribe(path):
    from faster_whisper import WhisperModel
    if "m" not in _WHISPER:
        _WHISPER["m"] = WhisperModel("small.en", device="cpu", compute_type="int8")
    import numpy as np
    # ffmpeg decodes any audio or video to 16 kHz mono (the installed PyAV is too new for faster-whisper's own decoder)
    p = subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                       capture_output=True, timeout=1800, creationflags=A.CREATE_NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg could not read the audio: " + A.decode(p.stderr)[:160])
    audio = np.frombuffer(p.stdout, np.int16).astype(np.float32) / 32768.0
    segs, _ = _WHISPER["m"].transcribe(audio, vad_filter=True)
    return "\n".join(f"[{int(s.start // 60):02d}:{int(s.start % 60):02d}] {s.text.strip()}" for s in segs)


def _finish_meeting(wav, title):
    try:
        text = transcribe(wav)
        base = wav[:-4]
        summary = ""
        if A.SUMMARIZER and text.strip():
            try:
                summary = A.SUMMARIZER("Meeting transcript. Give the decisions, action items with owners, and open questions.\n\n" + text[:40000]) or ""
            except Exception:
                summary = ""
        with open(base + ".md", "w", encoding="utf-8") as f:
            f.write(f"# {title}\n\nRecorded {time.strftime('%Y-%m-%d %H:%M', time.localtime(SCRIBE['started'] or time.time()))}\n\n## Summary\n\n{summary or '(none)'}\n\n## Transcript\n\n{text or '(nothing was heard)'}\n")
        A.add_event("scribe", None, ("The meeting notes are ready, sir. " + (summary[:300] if summary else "")).strip())
    except Exception as ex:
        A.add_event("scribe", None, f"I recorded the meeting, sir, but the transcript failed: {str(ex)[:120]}. The audio is in Documents, Jarvis, meetings.")


def t_meeting_scribe(a):
    act = a.get("action") or "status"
    if act == "start":
        if SCRIBE["proc"] and SCRIBE["proc"].poll() is None:
            return {"ok": False, "error": "already recording", "file": SCRIBE["path"]}
        mic = a.get("microphone") or default_mic()
        if not mic:
            return {"ok": False, "error": "no microphone found"}
        title = re.sub(r"[^\w -]+", "", str(a.get("title") or "meeting")).strip() or "meeting"
        path = os.path.join(jarvis_dir("meetings"), f"{time.strftime('%Y%m%d-%H%M')}-{title.replace(' ', '-')}.wav")
        SCRIBE.update(proc=subprocess.Popen([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "dshow", "-i", "audio=" + mic,
                                             "-ac", "1", "-ar", "16000", "-y", path], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, creationflags=A.CREATE_NO_WINDOW),
                      path=path, started=time.time(), title=title)
        time.sleep(1.5)
        if SCRIBE["proc"].poll() is not None:
            return {"ok": False, "error": f"the microphone '{mic}' could not be opened"}
        return {"ok": True, "recording": path, "microphone": mic, "note": "Say stop the meeting recording to finish; the transcript and summary follow."}
    if act == "stop":
        p = SCRIBE["proc"]
        if not p or p.poll() is not None:
            return {"ok": False, "error": "not recording"}
        try:
            p.stdin.write(b"q")
            p.stdin.flush()
            p.wait(15)
        except Exception:
            p.kill()
        mins = round((time.time() - SCRIBE["started"]) / 60, 1)
        threading.Thread(target=_finish_meeting, args=(SCRIBE["path"], SCRIBE.get("title", "meeting")), daemon=True).start()
        return {"ok": True, "minutes": mins, "audio": SCRIBE["path"], "notes": SCRIBE["path"][:-4] + ".md",
                "note": "Transcribing now on this PC; it is announced when ready (about a third of the meeting length)."}
    if act == "transcribe":
        p = A.expand_path(a.get("path"))
        if not os.path.isfile(p):
            return {"ok": False, "error": f"not a file: {p}"}
        text = transcribe(p)
        out = os.path.splitext(p)[0] + "-transcript.txt"
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
        return {"ok": True, "transcript_file": out, "content": A.clip(text, 5000)}
    rec = SCRIBE["proc"] is not None and SCRIBE["proc"].poll() is None
    return {"ok": True, "recording": rec, "minutes": round((time.time() - SCRIBE["started"]) / 60, 1) if rec else 0, "file": SCRIBE["path"]}


# ------------------------------------------------------------------ sentry (webcam motion watch)
SENTRY = {"on": False, "thread": None, "hits": 0, "last": 0, "dir": None}


def _sentry_loop(cam, sens, cooldown):
    import cv2
    cap = cv2.VideoCapture(cam, cv2.CAP_DSHOW)
    if not cap.isOpened():
        SENTRY["on"] = False
        A.add_event("sentry", None, "I could not open the camera for the sentry, sir. Another app may be using it.")
        return
    prev, warm = None, 0
    try:
        while SENTRY["on"]:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.5)
                continue
            g = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(frame, (320, 180)), cv2.COLOR_BGR2GRAY), (21, 21), 0)
            if prev is not None:
                warm += 1
                diff = cv2.threshold(cv2.absdiff(prev, g), 25, 255, cv2.THRESH_BINARY)[1]
                moved = cv2.countNonZero(diff) / diff.size * 100
                if warm > 15 and moved > sens and time.time() - SENTRY["last"] > cooldown:
                    SENTRY["last"] = time.time()
                    SENTRY["hits"] += 1
                    fp = os.path.join(SENTRY["dir"], time.strftime("%Y%m%d-%H%M%S") + ".jpg")
                    cv2.imwrite(fp, frame)
                    A.add_event("sentry", None, "Movement in front of the camera, sir. I saved a picture.")
            prev = g
            time.sleep(0.2)
    finally:
        cap.release()


def t_sentry(a):
    act = a.get("action") or "status"
    if act == "start":
        if SENTRY["on"]:
            return {"ok": True, "already": True}
        SENTRY.update(on=True, hits=0, dir=jarvis_dir("sentry"))
        sens = float(a.get("sensitivity") or 3)
        t = threading.Thread(target=_sentry_loop, args=(int(a.get("camera") or 0), max(0.5, min(30, sens)), int(a.get("cooldown_s") or 30)), daemon=True)
        SENTRY["thread"] = t
        t.start()
        time.sleep(2.5)
        return {"ok": SENTRY["on"], "watching": SENTRY["on"], "pictures": SENTRY["dir"],
                "note": "Movement is announced and a picture saved. The camera is busy while the sentry runs (look_at_camera will fail)."}
    if act == "stop":
        SENTRY["on"] = False
        return {"ok": True, "stopped": True, "movements": SENTRY["hits"], "pictures": SENTRY["dir"]}
    return {"ok": True, "watching": SENTRY["on"], "movements": SENTRY["hits"], "pictures": SENTRY["dir"]}


# ------------------------------------------------------------------ web
def t_weather(a):
    place = str(a.get("place") or "").strip()
    d = json.loads(_get("https://wttr.in/" + urllib.parse.quote(place) + "?format=j1", 15))
    c = d["current_condition"][0]
    area = d.get("nearest_area", [{}])[0]
    where = ", ".join(x[0]["value"] for x in (area.get("areaName"), area.get("region")) if x)
    days = [{"date": w["date"], "high_f": w["maxtempF"], "low_f": w["mintempF"], "sky": w["hourly"][4]["weatherDesc"][0]["value"],
             "rain_chance": max(int(h.get("chanceofrain", 0)) for h in w["hourly"])} for w in d.get("weather", [])[:3]]
    return {"ok": True, "place": where, "now": f"{c['temp_F']} F (feels {c['FeelsLikeF']} F), {c['weatherDesc'][0]['value']}, humidity {c['humidity']}%, wind {c['windspeedMiles']} mph",
            "forecast": days}


def t_web_search(a):
    q = str(a.get("query") or "").strip()
    if not q:
        raise ValueError("query is required")
    page = _get("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q), 20)
    out = []
    for m in re.finditer(r'class="result__a" href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', page, re.S):
        url = m.group(1)
        if "uddg=" in url:
            url = urllib.parse.unquote(re.search(r"uddg=([^&]+)", url).group(1))
        if "duckduckgo.com/y.js" in url:
            continue
        strip = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s)).strip()
        out.append({"title": strip(m.group(2)), "url": url, "snippet": strip(m.group(3))[:300]})
        if len(out) >= int(a.get("max_results") or 8):
            break
    if not out:
        return {"ok": False, "error": "no results (the search page may have blocked the request); use the browse MCP server instead"}
    return {"ok": True, "results": out, "hint": "read a page with mcp_call browse navigate + snapshot, or firecrawl scrape"}


def t_play_youtube(a):
    q = str(a.get("query") or "").strip()
    if not q:
        raise ValueError("query is required")
    if re.match(r"^https?://", q):
        url, title = q, q
    else:
        ytd = shutil.which("yt-dlp")
        if not ytd:
            return A.t_open_url({"url": "https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)})
        code, out, err = A._run_capture([ytd, "ytsearch1:" + q, "--get-id", "--get-title", "--no-warnings", "--flat-playlist"], 40)
        lines = [x for x in out.strip().splitlines() if x.strip()]
        if code != 0 or len(lines) < 2:
            return A.t_open_url({"url": "https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)})
        title, vid = lines[0], lines[1]
        url = "https://www.youtube.com/watch?v=" + vid
    r = A.t_open_url({"url": url})
    r.update(title=title, playing=url)
    return r


def t_uptime_check(a):
    urls = a.get("urls") or []
    urls = [urls] if isinstance(urls, str) else urls
    if not urls:
        raise ValueError("urls is required")
    rows = []
    for u in urls[:20]:
        u = u if re.match(r"^https?://", u) else "https://" + u
        t0 = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=15, context=SSL_CTX) as r:
                rows.append({"url": u, "up": True, "status": r.status, "ms": int((time.time() - t0) * 1000)})
        except urllib.error.HTTPError as ex:
            rows.append({"url": u, "up": ex.code < 500, "status": ex.code, "ms": int((time.time() - t0) * 1000)})
        except Exception as ex:
            rows.append({"url": u, "up": False, "error": f"{type(ex).__name__}: {str(ex)[:120]}"})
    return {"ok": True, "checks": rows, "down": [r["url"] for r in rows if not r["up"]]}


# ------------------------------------------------------------------ git
def t_git_check(a):
    p = A.expand_path(a.get("path") or os.getcwd())
    git = shutil.which("git")
    run = lambda *args: A._run_capture([git, "-C", p] + list(args), 30)
    code, top, err = run("rev-parse", "--show-toplevel")
    if code != 0:
        return {"ok": False, "error": f"not a git repository: {p}"}
    _, st, _ = run("status", "--short", "--branch")
    _, log, _ = run("log", "-8", "--pretty=format:%h %ad %s", "--date=short")
    _, diff, _ = run("diff", "--stat", "HEAD")
    _, remote, _ = run("remote", "-v")
    return {"ok": True, "repo": top.strip(), "status": A.clip(st.strip(), 2500), "recent_commits": log.strip().splitlines(),
            "uncommitted_diff": A.clip(diff.strip(), 1500), "remotes": sorted(set(remote.split()[1::3]))[:4]}


# ------------------------------------------------------------------ windows across monitors
def t_move_window(a):
    title = str(a.get("title") or "").strip()
    if not title:
        raise ValueError("title is required")
    mon = str(a.get("monitor") or "current").lower()
    pos = (a.get("position") or "full").lower()
    if pos not in ("full", "left_half", "right_half", "top_half", "bottom_half", "center"):
        raise ValueError("position must be full, left_half, right_half, top_half, bottom_half or center")
    ps = A._WIN_API.replace("public class JW {", "public class JW { [DllImport(\"user32.dll\")] public static extern bool MoveWindow(IntPtr h,int x,int y,int w,int ht,bool r); "
                                                 "[DllImport(\"user32.dll\")] public static extern bool GetWindowRect(IntPtr h, out RECT r); "
                                                 "public struct RECT { public int L,T,R,B; } ")
    ps += ("Add-Type -AssemblyName System.Windows.Forms;"
           "$m = Get-Process | ?{ $_.MainWindowTitle -and ($_.MainWindowTitle -like %s -or $_.ProcessName -like %s) } | Select -First 1;"
           "if (-not $m) { 'NOWINDOW'; exit 3 };"
           "$scr = @([System.Windows.Forms.Screen]::AllScreens | Sort-Object { $_.Bounds.X });"
           "$h=$m.MainWindowHandle; $r=New-Object JW+RECT; [void][JW]::GetWindowRect($h,[ref]$r);"
           "$cur = $scr | ?{ $r.L + 50 -ge $_.Bounds.X -and $r.L + 50 -lt $_.Bounds.Right } | Select -First 1; if (-not $cur) { $cur = $scr[0] };"
           "$want = %s; $s = switch -regex ($want) { '^left$' { $scr[0] } '^right$' { $scr[-1] } '^primary$' { $scr | ?{ $_.Primary } } '^other$' { $scr | ?{ $_ -ne $cur } | Select -First 1 } '^\\d+$' { $scr[[int]$want - 1] } default { $cur } };"
           "if (-not $s) { $s = $cur }; $w = $s.WorkingArea;"
           "$x,$y,$wd,$ht = switch (%s) { 'left_half' { $w.X,$w.Y,[int]($w.Width/2),$w.Height } 'right_half' { $w.X+[int]($w.Width/2),$w.Y,[int]($w.Width/2),$w.Height }"
           " 'top_half' { $w.X,$w.Y,$w.Width,[int]($w.Height/2) } 'bottom_half' { $w.X,$w.Y+[int]($w.Height/2),$w.Width,[int]($w.Height/2) }"
           " 'center' { $w.X+[int]($w.Width*0.15),$w.Y+[int]($w.Height*0.1),[int]($w.Width*0.7),[int]($w.Height*0.8) } default { $w.X,$w.Y,$w.Width,$w.Height } };"
           "[void][JW]::ShowWindow($h,9); [void][JW]::MoveWindow($h,$x,$y,$wd,$ht,$true);"
           "if (%s -eq 'full') { [void][JW]::ShowWindow($h,3) }; [void][JW]::SetForegroundWindow($h);"
           "\"$($m.MainWindowTitle)|$($s.DeviceName)|$x,$y,$wd,$ht|$($scr.Count)\"") % (A.ps_quote("*" + title + "*"), A.ps_quote("*" + title + "*"), A.ps_quote(mon), A.ps_quote(pos), A.ps_quote(pos))
    code, out, err = A.run_ps(ps, 30)
    if "NOWINDOW" in out:
        return {"ok": False, "error": f"no open window matches '{title}'"}
    try:
        w, dev, rect, n = out.strip().splitlines()[-1].split("|")
    except ValueError:
        return {"ok": False, "error": (err or out).strip()[:300]}
    return {"ok": code == 0, "window": w, "monitor": dev, "rect": rect, "monitors": int(n), "position": pos}


# ------------------------------------------------------------------ workspace modes
DEFAULT_WORKSPACES = {
    "coding": {"about": "VS Code, a terminal, GitHub, quiet volume",
               "open": ["code", "wt"], "urls": ["https://github.com"], "volume": 30},
    "research": {"about": "Obsidian, Google Scholar and Perplexity, quiet", "open": ["obsidian://open"], "urls": ["https://scholar.google.com", "https://www.perplexity.ai"], "volume": 20},
    "gaming": {"about": "Steam and Discord, loud", "open": ["steam://open/main", "discord://"], "urls": [], "volume": 70},
    "chill": {"about": "YouTube, medium volume", "open": [], "urls": ["https://www.youtube.com"], "volume": 50},
    "creative": {"about": "CapCut, YouTube Studio, medium volume", "open": ["capcut"], "urls": ["https://studio.youtube.com"], "volume": 50},
    "focus": {"about": "Show the desktop, mute, nothing else", "open": [], "urls": [], "volume": 0, "show_desktop": True},
}


def _workspaces():
    return dict(DEFAULT_WORKSPACES, **_load_json(WORKSPACES, {}))


def set_volume(pct):
    pct = max(0, min(100, int(pct)))
    A.run_ps("$w=New-Object -ComObject WScript.Shell;1..50|%{$w.SendKeys([char]174)};1.." + str(max(1, pct // 2)) + "|%{$w.SendKeys([char]175)}" if pct else
             "$w=New-Object -ComObject WScript.Shell;1..50|%{$w.SendKeys([char]174)}", 30)


def t_workspace_mode(a):
    act = a.get("action") or "run"
    ws = _workspaces()
    if act == "list":
        return {"ok": True, "modes": {k: v.get("about", "") for k, v in ws.items()}}
    name = str(a.get("name") or "").strip().lower()
    if act == "save":
        if not name:
            raise ValueError("name is required")
        custom = _load_json(WORKSPACES, {})
        custom[name] = {"about": a.get("about") or "custom mode", "open": a.get("open") or [], "urls": a.get("urls") or [],
                        "volume": a.get("volume") if a.get("volume") is not None else 40}
        _save_json(WORKSPACES, custom)
        return {"ok": True, "saved": name, "mode": custom[name]}
    if act == "delete":
        custom = _load_json(WORKSPACES, {})
        gone = custom.pop(name, None)
        _save_json(WORKSPACES, custom)
        return {"ok": gone is not None, "deleted": name}
    m = ws.get(name) or next((v for k, v in ws.items() if k in name or name in k), None)
    if not m:
        return {"ok": False, "error": f"no mode called {name}", "modes": list(ws)}
    done, failed = [], []
    if m.get("show_desktop"):
        A.t_system_control({"action": "show_desktop"})
    for item in m.get("open", []):
        target, _, arg = item.partition("|")
        r = A.t_open_program({"target": target, "args": [arg] if arg else []})
        (done if r.get("ok") else failed).append(target if r.get("ok") else f"{target}: {r.get('error', '')[:80]}")
    for u in m.get("urls", []):
        r = A.t_open_url({"url": u})
        (done if r.get("ok") else failed).append(u)
    if m.get("volume") is not None:
        set_volume(m["volume"])
        done.append(f"volume {m['volume']}%")
    return {"ok": not failed or bool(done), "mode": name, "done": done, "failed": failed}


# ------------------------------------------------------------------ macros
def t_macro(a):
    act = a.get("action") or "list"
    macros = _load_json(MACROS, {})
    name = str(a.get("name") or "").strip().lower()
    if act == "list":
        return {"ok": True, "macros": {k: [s.get("tool") for s in v] for k, v in macros.items()}}
    if act == "save":
        steps = a.get("steps")
        if not name or not isinstance(steps, list) or not steps or not all(isinstance(s, dict) and s.get("tool") in A.TOOLS for s in steps):
            raise ValueError("name and steps ([{tool, args}], every tool must exist) are required")
        if any(s["tool"] == "macro" for s in steps):
            raise ValueError("a macro cannot run another macro")
        macros[name] = [{"tool": s["tool"], "args": s.get("args") or {}} for s in steps]
        _save_json(MACROS, macros)
        return {"ok": True, "saved": name, "steps": len(steps)}
    if act == "delete":
        gone = macros.pop(name, None)
        _save_json(MACROS, macros)
        return {"ok": gone is not None, "deleted": name}
    if act == "run":
        steps = macros.get(name)
        if not steps:
            return {"ok": False, "error": f"no macro called {name}", "macros": list(macros)}
        results = []
        for i, s in enumerate(steps, 1):
            r = A.run_tool(s["tool"], s["args"])
            results.append({"step": i, "tool": s["tool"], "ok": bool(r.get("ok")), "error": r.get("error")})
            if not r.get("ok") and not a.get("keep_going"):
                break
        return {"ok": all(r["ok"] for r in results) and len(results) == len(steps), "ran": results}
    raise ValueError("action must be list, save, run or delete")


# ------------------------------------------------------------------ local memory (SQLite full-text search)
def _mem():
    c = sqlite3.connect(MEMORY_DB)
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS mem USING fts5(text, tags, t UNINDEXED)")
    return c


def t_memory(a):
    act = a.get("action") or "search"
    with _mem() as c:
        if act == "save":
            text = str(a.get("text") or "").strip()
            if not text:
                raise ValueError("text is required")
            cur = c.execute("INSERT INTO mem(text, tags, t) VALUES (?,?,?)", (text, str(a.get("tags") or ""), time.strftime("%Y-%m-%d %H:%M")))
            return {"ok": True, "id": cur.lastrowid, "saved": text[:120]}
        if act == "search":
            q = " OR ".join(w for w in re.findall(r"\w+", str(a.get("query") or "")) if len(w) > 1)
            if not q:
                raise ValueError("query is required")
            rows = c.execute("SELECT rowid, text, tags, t FROM mem WHERE mem MATCH ? ORDER BY rank LIMIT 10", (q,)).fetchall()
            return {"ok": True, "matches": [{"id": r[0], "text": r[1], "tags": r[2], "when": r[3]} for r in rows]}
        if act == "list":
            rows = c.execute("SELECT rowid, text, tags, t FROM mem ORDER BY rowid DESC LIMIT 25").fetchall()
            return {"ok": True, "latest": [{"id": r[0], "text": r[1][:200], "tags": r[2], "when": r[3]} for r in rows],
                    "total": c.execute("SELECT count(*) FROM mem").fetchone()[0]}
        if act == "forget":
            n = c.execute("DELETE FROM mem WHERE rowid = ?", (int(a.get("id") or 0),)).rowcount
            return {"ok": n == 1, "forgot": int(a.get("id") or 0)}
    raise ValueError("action must be save, search, list or forget")


# ------------------------------------------------------------------ role presets (modelscope/ultron soul presets)
def _presets():
    out = []
    for p in glob.glob(os.path.join(PRESETS_DIR, "**", "*.md"), recursive=True):
        with open(p, encoding="utf-8", errors="replace") as f:
            head = f.read(1500)
        m = re.search(r"^name:\s*(.+)$", head, re.M)
        d = re.search(r"^description:\s*(.+)$", head, re.M)
        out.append({"id": os.path.splitext(os.path.basename(p))[0], "category": os.path.relpath(os.path.dirname(p), PRESETS_DIR).replace(os.sep, "/"),
                    "name": (m.group(1) if m else "").strip().strip('"'), "about": (d.group(1) if d else "").strip().strip('"')[:220], "path": p})
    return out


def t_role_preset(a):
    act = a.get("action") or "search"
    ps = _presets()
    if act == "list":
        cats = {}
        for p in ps:
            cats[p["category"]] = cats.get(p["category"], 0) + 1
        return {"ok": True, "total": len(ps), "categories": cats}
    if act == "search":
        words = [w for w in re.findall(r"[a-z0-9]+", str(a.get("query") or "").lower()) if len(w) > 2]
        scored = sorted(((sum(3 for w in words if w in (p["id"] + p["name"]).lower()) + sum(1 for w in words if w in p["about"].lower()), p) for p in ps),
                        key=lambda x: -x[0])
        return {"ok": True, "matches": [{"id": p["id"], "name": p["name"], "category": p["category"], "about": p["about"]} for s, p in scored[:8] if s]}
    if act == "load":
        pid = str(a.get("id") or "").strip().lower()
        hit = next((p for p in ps if p["id"].lower() == pid or p["name"].lower() == pid), None)
        if not hit:
            return {"ok": False, "error": f"no preset {pid}; search first"}
        with open(hit["path"], encoding="utf-8", errors="replace") as f:
            return {"ok": True, "id": hit["id"], "name": hit["name"], "instructions": A.clip(f.read(), 14000),
                    "hint": "Adopt this role's method and checklists for this task while keeping your own voice and rules."}
    raise ValueError("action must be list, search or load")


# ------------------------------------------------------------------ self-made tools (plugins)
PLUGIN_CONTRACT = ("Python code that defines TOOL = {'description': str, 'parameters': {JSON schema object}} and def run(args): return a dict with ok. "
                   "Standard library plus installed packages; use subprocess with creationflags=0x08000000 to hide windows.")
PLUGIN_NAMES = set()


def _load_plugin(path):
    name = os.path.splitext(os.path.basename(path))[0]
    with open(path, encoding="utf-8") as f:
        src = f.read()
    ns = {"__name__": "jarvis_plugin_" + name, "__file__": path}
    exec(compile(src, path, "exec"), ns)
    tool, run = ns.get("TOOL"), ns.get("run")
    if not isinstance(tool, dict) or not callable(run):
        raise ValueError("the code must define TOOL (a dict) and run(args)")
    params = tool.get("parameters") or {"type": "object", "properties": {}}
    params.setdefault("type", "object")
    params.setdefault("properties", {})
    A.TOOLS[name] = (run, A._fn(name, "[made by Jarvis] " + str(tool.get("description") or name), params["properties"], params.get("required") or ()))
    PLUGIN_NAMES.add(name)
    return name


def load_plugins():
    os.makedirs(PLUGINS_DIR, exist_ok=True)
    loaded, bad = [], {}
    for p in sorted(glob.glob(os.path.join(PLUGINS_DIR, "*.py"))):
        try:
            loaded.append(_load_plugin(p))
        except Exception as ex:
            bad[os.path.basename(p)] = f"{type(ex).__name__}: {str(ex)[:150]}"
    return loaded, bad


def t_create_tool(a):
    act = a.get("action") or "create"
    if act == "list":
        return {"ok": True, "tools": sorted(PLUGIN_NAMES), "folder": PLUGINS_DIR}
    name = re.sub(r"[^a-z0-9_]", "_", str(a.get("name") or "").strip().lower()).strip("_")
    if act == "remove":
        p = os.path.join(PLUGINS_DIR, name + ".py")
        if name not in PLUGIN_NAMES or not os.path.isfile(p):
            return {"ok": False, "error": f"no self-made tool called {name}"}
        os.replace(p, p + ".removed")
        A.TOOLS.pop(name, None)
        PLUGIN_NAMES.discard(name)
        return {"ok": True, "removed": name, "kept_copy": p + ".removed"}
    code = a.get("code")
    if not name or not isinstance(code, str) or not code.strip():
        raise ValueError("name and code are required. " + PLUGIN_CONTRACT)
    if name in A.TOOLS and name not in PLUGIN_NAMES:
        return {"ok": False, "error": f"{name} is a built-in tool; pick another name"}
    try:
        tree = ast.parse(code)
    except SyntaxError as ex:
        return {"ok": False, "error": f"syntax error line {ex.lineno}: {ex.msg}"}
    defs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assigns = {t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    if "run" not in defs or "TOOL" not in assigns:
        return {"ok": False, "error": "missing def run(args) or TOOL. " + PLUGIN_CONTRACT}
    os.makedirs(PLUGINS_DIR, exist_ok=True)
    path = os.path.join(PLUGINS_DIR, name + ".py")
    old = None
    if os.path.isfile(path):
        old = path + ".bak"
        shutil.copy2(path, old)
    with open(path, "w", encoding="utf-8") as f:
        f.write(code)
    try:
        _load_plugin(path)
    except Exception as ex:
        if old:
            shutil.copy2(old, path)
            _load_plugin(path)
        else:
            os.replace(path, path + ".failed")
        return {"ok": False, "error": f"it did not load: {type(ex).__name__}: {str(ex)[:200]}"}
    test = None
    if isinstance(a.get("test_args"), dict):
        test = A.run_tool(name, a["test_args"])
    return {"ok": test is None or bool(test.get("ok")), "tool": name, "file": path, "test": test,
            "note": "Available now as a tool, and after every restart."}


# ------------------------------------------------------------------ registry
TOOLS = {
    "system_status": (t_system_status, A._fn("system_status", "How the PC is doing: CPU, memory, GPU temperature and load, disks, uptime, biggest programs.", {})),
    "network_check": (t_network_check, A._fn("network_check", "Network: overview (IPs, public IP, router and internet latency, DNS speed), ports (what listens, what is open to the network), connections (which programs talk to which servers), devices (LAN devices seen), ping a host.",
                                             {"action": {"type": "string", "enum": ["overview", "ports", "connections", "devices", "ping"]}, "host": S_})),
    "read_document": (t_read_document, A._fn("read_document", "Read the text of a PDF, Word, PowerPoint, Excel or text file (to summarise, search or answer questions about it).", {"path": S_, "max_chars": I_}, ["path"])),
    "clean_disk": (t_clean_disk, A._fn("clean_disk", "Find (audit) or permanently delete (purge) old temp files, crash dumps and caches. Always audit first and ask before purge.",
                                       {"action": {"type": "string", "enum": ["audit", "purge"]}, "older_than_days": I_})),
    "meeting_scribe": (t_meeting_scribe, A._fn("meeting_scribe", "Record a meeting from the microphone (start, stop, status) and turn it into a transcript plus summary with action items, on this PC. transcribe makes a transcript of any audio or video file.",
                                               {"action": {"type": "string", "enum": ["start", "stop", "status", "transcribe"]}, "title": S_, "microphone": S_, "path": S_}, ["action"])),
    "sentry": (t_sentry, A._fn("sentry", "Guard mode: watch the webcam for movement while the user is away, announce it and save pictures. start, stop or status.",
                               {"action": {"type": "string", "enum": ["start", "stop", "status"]}, "sensitivity": {"type": "number"}, "cooldown_s": I_, "camera": I_}, ["action"])),
    "weather": (t_weather, A._fn("weather", "Current weather and a 3-day forecast (Fahrenheit). place is optional; empty means here.", {"place": S_})),
    "web_search": (t_web_search, A._fn("web_search", "Quick web search (DuckDuckGo): titles, links and snippets. For reading pages use the browse or firecrawl MCP servers.", {"query": S_, "max_results": I_}, ["query"])),
    "play_youtube": (t_play_youtube, A._fn("play_youtube", "Find a YouTube video or song by words (or take a URL) and play it in Chrome.", {"query": S_}, ["query"])),
    "uptime_check": (t_uptime_check, A._fn("uptime_check", "Check whether websites are up, with status code and response time.", {"urls": {"type": "array", "items": S_}}, ["urls"])),
    "git_check": (t_git_check, A._fn("git_check", "Git repository health: branch, uncommitted changes, recent commits, remotes.", {"path": S_}, ["path"])),
    "move_window": (t_move_window, A._fn("move_window", "Move a window to a monitor (left, right, primary, other, 1, 2, or current) and arrange it: full, left_half, right_half, top_half, bottom_half or center.",
                                         {"title": S_, "monitor": S_, "position": {"type": "string", "enum": ["full", "left_half", "right_half", "top_half", "bottom_half", "center"]}}, ["title"])),
    "workspace_mode": (t_workspace_mode, A._fn("workspace_mode", "Set up the PC for an activity in one go (coding, research, gaming, chill, creative, focus, or saved custom modes): opens apps and sites and sets the volume. list, run, save (name, about, open: ['program|argument'], urls, volume), delete.",
                                               {"action": {"type": "string", "enum": ["list", "run", "save", "delete"]}, "name": S_, "about": S_, "open": {"type": "array", "items": S_},
                                                "urls": {"type": "array", "items": S_}, "volume": I_})),
    "macro": (t_macro, A._fn("macro", "Saved routines: a named list of tool calls run in order (\"run my morning routine\"). list, save (name, steps: [{tool, args}]), run, delete.",
                             {"action": {"type": "string", "enum": ["list", "save", "run", "delete"]}, "name": S_, "steps": {"type": "array", "items": {"type": "object"}}, "keep_going": {"type": "boolean"}})),
    "memory": (t_memory, A._fn("memory", "Jarvis's own long-term memory on this PC: save a fact or preference the user tells you, search it later, list, forget by id. Never save passwords or keys.",
                               {"action": {"type": "string", "enum": ["save", "search", "list", "forget"]}, "text": S_, "tags": S_, "query": S_, "id": I_}, ["action"])),
    "role_preset": (t_role_preset, A._fn("role_preset", "201 expert role playbooks (engineering, marketing, sales, product, security, game dev, finance, support, testing, design...). search for one that fits a task, load it and follow its method.",
                                         {"action": {"type": "string", "enum": ["list", "search", "load"]}, "query": S_, "id": S_}, ["action"])),
    "create_tool": (t_create_tool, A._fn("create_tool", "Give yourself a new tool: write Python that defines TOOL and run(args); it is checked, saved to plugins and usable at once (and after restarts). Pass test_args to try it. list or remove self-made tools. " + PLUGIN_CONTRACT,
                                         {"action": {"type": "string", "enum": ["create", "list", "remove"]}, "name": S_, "code": S_, "test_args": {"type": "object"}})),
}

DESCRIBE = {
    "system_status": "Checking how the PC is doing.", "network_check": "Checking the network.", "read_document": "Reading the document.",
    "clean_disk": "Looking for files to clean up.", "meeting_scribe": "Handling the meeting recording.", "sentry": "Setting the sentry.",
    "weather": "Checking the weather.", "web_search": "Searching the web.", "play_youtube": "Finding that on YouTube.", "uptime_check": "Checking those sites.",
    "git_check": "Checking the repository.", "move_window": "Moving the window.", "workspace_mode": "Setting up the workspace.", "macro": "Running the routine.",
    "memory": "Checking my memory.", "role_preset": "Finding the right playbook.", "create_tool": "Building myself a new tool.",
}


def describe(name, a):
    if name == "clean_disk" and a.get("action") == "purge":
        return "Clearing out the old temp files."
    if name == "meeting_scribe":
        return {"start": "Recording the meeting.", "stop": "Stopping the recording; the notes follow shortly.", "transcribe": "Transcribing that."}.get(a.get("action"), DESCRIBE[name])
    if name == "sentry":
        return {"start": "Sentry on. I'll watch the room.", "stop": "Sentry off."}.get(a.get("action"), DESCRIBE[name])
    if name == "workspace_mode" and a.get("name"):
        return f"Setting up {a['name']} mode."
    if name in PLUGIN_NAMES:
        return f"Using my {name.replace('_', ' ')} tool."
    return DESCRIBE.get(name)


def register():
    A.TOOLS.update(TOOLS)
    try:
        load_plugins()
    except Exception:
        pass
