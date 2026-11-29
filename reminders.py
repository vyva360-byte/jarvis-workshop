"""Jarvis reminders and timers. Kept in jobs/reminders.json, so they survive a restart.

A background thread fires each one when it is due: the line goes out through FIRE(item) (set by server.py, which queues
an event the page speaks) and a Windows notification, so it is seen even when the page is closed.
A reminder that came due while Jarvis was off is announced at the next start (up to MISSED_KEEP_S late), then dropped.
"""
import datetime, json, os, re, subprocess, threading, time

JOBS_DIR = os.environ.get("JARVIS_JOBS_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "jobs"))
CREATE_NO_WINDOW = 0x08000000
MISSED_KEEP_S = 12 * 3600
MAX_ITEMS = 100
LOCK = threading.RLock()
ITEMS = []            # {id, kind: reminder|timer, text, due, created, label}
FIRE = None           # callable(item, late_seconds) set by server.py
TOAST = True          # tests switch the Windows notification off
_thread = None
_wake = threading.Event()

NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
             "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90}
UNIT_S = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400}


def _path():
    return os.path.join(JOBS_DIR, "reminders.json")


def _num(s):
    s = (s or "").strip().lower()
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    return float(NUM_WORDS[s]) if s in NUM_WORDS else None


DUR_RE = re.compile(r"(?:(\d+(?:\.\d+)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty five|forty|fifty|sixty|ninety)"
                    r"(?:\s+and\s+a\s+half)?\s*-?\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)(?:\s+and\s+a\s+half)?"
                    r"|half\s+an?\s+hour|a\s+quarter\s+of\s+an\s+hour|(?:a\s+)?quarter\s+hour)", re.I)


def parse_duration(s):
    """'5 minutes', 'an hour and a half', '1 hour 30 minutes', 'half an hour' -> seconds, or None. The whole text must be a duration."""
    s = re.sub(r"\s+", " ", (s or "").strip().lower())
    if not s:
        return None
    total, pos = 0.0, 0
    for m in DUR_RE.finditer(s):
        gap = s[pos:m.start()].strip(" ,")
        if gap not in ("", "and"):
            return None
        t = m.group(0)
        if t.startswith("half"):
            total += 1800
        elif "quarter" in t:
            total += 900
        else:
            n = _num(m.group(1))
            unit = re.sub(r"s$", "", m.group(2).lower())
            sec = UNIT_S.get(unit) or UNIT_S.get(unit[:3]) or 60
            if n is None:
                return None
            if "and a half" in t:
                n += 0.5
            total += n * sec
        pos = m.end()
    if pos == 0 or s[pos:].strip(" ,"):
        return None
    return total if 0 < total <= 366 * 86400 else None


CLOCK_RE = re.compile(r"^(?:(tomorrow|today|tonight)\s+)?(?:at\s+)?(?:(noon|midday|midnight)|(\d{1,2})(?::(\d{2})|\s+(\d{2}))?\s*(a\.?m\.?|p\.?m\.?|o'?clock)?)"
                      r"(?:\s+(tomorrow|today|tonight|in the morning|in the afternoon|in the evening|at night))?$", re.I)


def parse_clock(s, now=None):
    """'3pm', 'at 15:30', 'tomorrow at 9', 'noon', '9 in the morning' -> a datetime in the future, or None."""
    now = now or datetime.datetime.now()
    m = CLOCK_RE.match(re.sub(r"\s+", " ", (s or "").strip().lower()))
    if not m:
        return None
    day1, word, hh, mm, mm2, ampm, day2 = m.groups()
    day = (day1 or day2 or "").lower()
    if word:
        h, mi = (0, 0) if word == "midnight" else (12, 0)
    else:
        h, mi = int(hh), int(mm or mm2 or 0)
        ap = (ampm or "").replace(".", "")
        if day in ("tonight", "in the evening", "at night", "in the afternoon") and h < 12:
            ap = ap or "pm"
        if day == "in the morning":
            ap = ap or "am"
        if ap.startswith("p") and h < 12:
            h += 12
        elif ap.startswith("a") and h == 12:
            h = 0
        if h > 23 or mi > 59:
            return None
        if not ap and not day and h < 12 and h != 0:     # "at 3" with no am/pm: the next 3 o'clock that is still ahead
            t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            if t <= now:
                t = t.replace(hour=h + 12) if h + 12 < 24 and t.replace(hour=h + 12) > now else t + datetime.timedelta(days=1)
            return t
    t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    if day == "tomorrow":
        t += datetime.timedelta(days=1)
    elif t <= now:
        t += datetime.timedelta(days=1)
    return t


def parse_when(s, now=None):
    """'in 5 minutes' / 'at 3pm' / 'tomorrow at 9' / '5 minutes' -> due epoch seconds, or None."""
    now = now or datetime.datetime.now()
    s = re.sub(r"\s+", " ", (s or "").strip().lower()).strip(" ,.")
    d = parse_duration(re.sub(r"^(?:in|for|after)\s+", "", s))
    if d:
        return now.timestamp() + d
    t = parse_clock(s, now)
    return t.timestamp() if t else None


def spoken_duration(sec):
    sec = int(round(sec))
    if sec < 60:
        return f"{sec} second{'s' if sec != 1 else ''}"
    h, m = divmod(round(sec / 60), 60)
    parts = ([f"{h} hour{'s' if h != 1 else ''}"] if h else []) + ([f"{m} minute{'s' if m != 1 else ''}"] if m else [])
    return " and ".join(parts) or "a moment"


def spoken_time(ts, now=None):
    now = now or datetime.datetime.now()
    t = datetime.datetime.fromtimestamp(ts)
    clock = t.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    if t.date() == now.date():
        return clock
    if t.date() == (now + datetime.timedelta(days=1)).date():
        return "tomorrow at " + clock
    return t.strftime("%A %d %B at ").replace(" 0", " ") + clock


# ------------------------------------------------------------------ store
def _save():
    try:
        os.makedirs(JOBS_DIR, exist_ok=True)
        with LOCK:
            with open(_path() + ".tmp", "w", encoding="utf-8") as f:
                json.dump(ITEMS, f, indent=1)
            os.replace(_path() + ".tmp", _path())
    except OSError:
        pass


def load():
    """Read the store. Drops (and returns) items that came due more than MISSED_KEEP_S ago; newer overdue ones stay and fire late."""
    with LOCK:
        ITEMS.clear()
        try:
            with open(_path(), encoding="utf-8") as f:
                data = json.load(f)
            ITEMS.extend(i for i in data if isinstance(i, dict) and isinstance(i.get("due"), (int, float)) and i.get("text") is not None)
        except Exception:
            pass
        now = time.time()
        gone = [i for i in ITEMS if i["due"] < now - MISSED_KEEP_S]
        for i in gone:
            ITEMS.remove(i)
        if gone:
            _save()
    return gone


def next_id():
    with LOCK:
        return str(1 + max([int(i["id"]) for i in ITEMS if str(i.get("id", "")).isdigit()] or [0]))


def add(kind, text, due, label=None):
    if kind not in ("reminder", "timer"):
        raise ValueError("kind must be reminder or timer")
    text = re.sub(r"\s+", " ", str(text or "")).strip()[:300]
    if kind == "reminder" and not text:
        raise ValueError("a reminder needs something to remind you of")
    if not isinstance(due, (int, float)) or due <= time.time() - 1:
        raise ValueError("that time has already passed")
    with LOCK:
        if len(ITEMS) >= MAX_ITEMS:
            raise ValueError(f"there are already {MAX_ITEMS} reminders and timers")
        item = {"id": next_id(), "kind": kind, "text": text, "due": float(due), "created": time.time(), "label": label or ""}
        ITEMS.append(item)
        ITEMS.sort(key=lambda i: i["due"])
        _save()
    _wake.set()
    return dict(item)


def pending():
    with LOCK:
        return [dict(i) for i in sorted(ITEMS, key=lambda i: i["due"])]


def cancel(ref=None, kind=None):
    """ref: an id, 'all', or None/'latest' (the most recently set one). kind narrows to reminders or timers. Returns the removed items."""
    with LOCK:
        pool = [i for i in ITEMS if not kind or i["kind"] == kind]
        if ref == "all":
            gone = pool
        elif ref and ref not in ("latest", "last", "that"):
            gone = [i for i in pool if i["id"] == str(ref)]
        else:
            gone = sorted(pool, key=lambda i: i["created"])[-1:]
        for i in gone:
            ITEMS.remove(i)
        if gone:
            _save()
    return [dict(i) for i in gone]


# ------------------------------------------------------------------ firing
def toast(title, body):
    """A Windows notification through Windows PowerShell (WinRT), so a reminder is seen even with the page closed."""
    if not TOAST:
        return
    q = lambda s: "'" + str(s).replace("'", "''")[:250] + "'"
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
          "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
          f"$t=$x.GetElementsByTagName('text'); $t.Item(0).AppendChild($x.CreateTextNode({q(title)})) > $null; $t.Item(1).AppendChild($x.CreateTextNode({q(body)})) > $null;"
          "$n=[Windows.UI.Notifications.ToastNotification]::new($x);"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($n)")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], creationflags=CREATE_NO_WINDOW,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except OSError:
        pass


def fire(item, late=0.0):
    try:
        if FIRE:
            FIRE(item, late)
    except Exception as ex:
        print(f"[reminders] could not announce {item.get('id')}: {type(ex).__name__}", flush=True)
    toast("Jarvis " + ("timer" if item["kind"] == "timer" else "reminder"), item["text"] or (item.get("label") or "Your timer is done."))


def tick(now=None):
    """Fire everything that is due. Returns the fired items (tests call this directly)."""
    now = now or time.time()
    with LOCK:
        due = [i for i in ITEMS if i["due"] <= now]
        for i in due:
            ITEMS.remove(i)
        if due:
            _save()
    for i in due:
        fire(i, max(0.0, now - i["due"]))
    return due


def _loop():
    while True:
        tick()
        with LOCK:
            nxt = min([i["due"] for i in ITEMS] or [time.time() + 30])
        _wake.wait(max(0.2, min(30.0, nxt - time.time())))
        _wake.clear()


def start():
    """Load the store and start the firing thread (once). Items that came due while Jarvis was off fire on the first tick,
    marked late; ones older than MISSED_KEEP_S are dropped by load() and returned here."""
    global _thread
    stale = load()
    if _thread is None:
        _thread = threading.Thread(target=_loop, daemon=True, name="reminders")
        _thread.start()
    return stale
