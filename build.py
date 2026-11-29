"""Indexer: scans the notes folders (read only) and writes viewer/graph-data.js
plus search-index.json (full text for retrieval, kept OUT of viewer/).

Run:  python build.py
Notes folders come from config.json ("notes_dir") and the project's own captures/ folder.
"""
import json, os, re, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {"node_modules"}
EXCERPT_LEN = 700
FULL_LEN = 8000
MAX_LINKS_PER_NODE = 8
SECRET_RE = re.compile(r"(sk|ghp|gho|xox[bp]|AKIA|AIza)[-_A-Za-z0-9]{16,}")
WIKI_RE = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
GENERIC_TITLES = {"readme", "index", "home", "notes", "todo", "log", "state", "untitled"}


def load_config():
    path = os.environ.get("JARVIS_CONFIG", os.path.join(ROOT, "config.json"))
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def clean_text(raw):
    text = raw.replace("\r\n", "\n")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:]
    text = SECRET_RE.sub("[redacted]", text)
    return text.strip()


def excerpt_of(text):
    flat = re.sub(r"\s+", " ", re.sub(r"[#*`>_]+", "", text)).strip()
    return flat[:EXCERPT_LEN]


def scan(folder, group_root, nodes_in):
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
        for fn in sorted(filenames):
            if not fn.lower().endswith(".md"):
                continue
            full = os.path.join(dirpath, fn)
            try:
                with open(full, encoding="utf-8", errors="replace") as f:
                    raw = f.read()
            except OSError:
                continue
            rel = os.path.relpath(full, group_root)
            parts = rel.replace("\\", "/").split("/")
            group = parts[-2] if len(parts) > 1 else "root"
            text = clean_text(raw)
            nodes_in.append({
                "label": os.path.splitext(fn)[0],
                "group": group,
                "excerpt": excerpt_of(text),
                "_text": text[:FULL_LEN],
                "_wiki": {w.strip().lower() for w in WIKI_RE.findall(raw)},
                "path": rel.replace("\\", "/"),
            })


def build_links(nodes):
    links = set()
    title_idx = {}
    for i, n in enumerate(nodes):
        title_idx.setdefault(n["label"].lower(), []).append(i)
    lowered = [(n["_text"] + " " + n["excerpt"]).lower() for n in nodes]
    # one note mentions another's title (or links it with a wikilink)
    for i, n in enumerate(nodes):
        cand = {}
        for j, m in enumerate(nodes):
            if i == j:
                continue
            t = m["label"].lower()
            if t in GENERIC_TITLES or len(t) < 5:
                continue
            score = 0
            if t in n["_wiki"]:
                score += 3
            if t in lowered[i]:
                score += 1
            if score:
                cand[j] = score
        for j, _ in sorted(cand.items(), key=lambda kv: -kv[1])[:MAX_LINKS_PER_NODE]:
            links.add((min(i, j), max(i, j)))
    # notes sharing a [[wikilink]] target (skip targets shared by a crowd)
    by_target = {}
    for i, n in enumerate(nodes):
        for w in n["_wiki"]:
            by_target.setdefault(w, []).append(i)
    for members in by_target.values():
        if 2 <= len(members) <= 6:
            for a in members:
                for b in members:
                    if a < b:
                        links.add((a, b))
    return [{"source": a, "target": b} for a, b in sorted(links)]


def build_all(cfg, cap=None):
    """Scan notes_dir (read only) plus the captures folder; write viewer/graph-data.js and search-index.json.
    Returns (notes, links)."""
    notes_dir = cfg.get("notes_dir")
    nodes = []
    if notes_dir and os.path.isdir(notes_dir):
        scan(notes_dir, notes_dir, nodes)
    else:
        print("notes_dir missing or not a folder:", notes_dir, file=sys.stderr)
    cap = cap or os.path.join(ROOT, "captures")
    os.makedirs(cap, exist_ok=True)
    scan(cap, os.path.dirname(cap), nodes)
    for i, n in enumerate(nodes):
        n["id"] = i  # CRITICAL: id == index in the nodes array
    links = build_links(nodes)
    public = [{k: n[k] for k in ("id", "label", "group", "excerpt")} for n in nodes]
    os.makedirs(os.path.join(ROOT, "viewer"), exist_ok=True)
    with open(os.path.join(ROOT, "viewer", "graph-data.js"), "w", encoding="utf-8") as f:
        f.write("const GRAPH = " + json.dumps({"nodes": public, "links": links}, ensure_ascii=False) + ";\n")
    with open(os.path.join(ROOT, "search-index.json"), "w", encoding="utf-8") as f:
        json.dump([{"id": n["id"], "label": n["label"], "text": n["_text"]} for n in nodes], f, ensure_ascii=False)
    return len(nodes), len(links)


def main():
    cfg = load_config()
    cap = ((cfg.get("settings") or {}).get("notes") or {}).get("captures_dir") or None
    n, l = build_all(cfg, cap)
    print(f"indexed {n} notes, {l} links")


if __name__ == "__main__":
    main()
