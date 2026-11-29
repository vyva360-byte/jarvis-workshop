"""Tools added from the Ultron review (extras.py). Offline-safe parts only; network ones are skipped without a connection."""
import os, sys, tempfile, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("JARVIS_JOBS_DIR", tempfile.mkdtemp())
import actions as A, extras as X

tmp = tempfile.mkdtemp()
X.PLUGINS_DIR = os.path.join(tmp, "plugins")
X.MACROS = os.path.join(tmp, "macros.json")
X.WORKSPACES = os.path.join(tmp, "workspaces.json")
X.MEMORY_DB = os.path.join(tmp, "memory.db")
FAILS = []


def check(name, cond, info=None):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {json.dumps(info, default=str)[:300]}"))
    if not cond:
        FAILS.append(name)


T = lambda n, **k: A.run_tool(n, k)
check("every extra tool is registered", all(n in A.TOOLS for n in X.TOOLS))
check("every extra tool has a spoken line", all(A.describe(n, {}) for n in X.TOOLS))
r = T("system_status")
check("system_status gives cpu, memory, disks", r["ok"] and r["cpu_cores"] > 0 and r["disks"], r)
r = T("network_check", action="ports")
check("network_check ports lists listeners", r["ok"] and r["listening"], r)
r = T("memory", action="save", text="the spare key is under the blue pot", tags="home")
check("memory save", r["ok"] and r["id"] == 1, r)
r = T("memory", action="search", query="where is the spare key")
check("memory search finds it by other words", r["ok"] and r["matches"] and "blue pot" in r["matches"][0]["text"], r)
check("memory forget", T("memory", action="forget", id=1)["ok"] and not T("memory", action="search", query="blue pot")["matches"])
r = T("role_preset", action="search", query="security engineer threat")
check("role_preset search", r["ok"] and any("security" in m["id"] for m in r["matches"]), r)
r = T("role_preset", action="load", id=r["matches"][0]["id"])
check("role_preset load returns instructions", r["ok"] and len(r["instructions"]) > 500, r)
check("macro refuses unknown tools", not T("macro", action="save", name="x", steps=[{"tool": "nope"}])["ok"])
check("macro refuses nesting", not T("macro", action="save", name="x", steps=[{"tool": "macro", "args": {}}])["ok"])
check("macro save and run", T("macro", action="save", name="m", steps=[{"tool": "memory", "args": {"action": "list"}}])["ok"]
      and T("macro", action="run", name="m")["ok"])
code = "TOOL={'description':'add','parameters':{'type':'object','properties':{'a':{'type':'integer'},'b':{'type':'integer'}}}}\ndef run(x):\n    return {'ok':True,'sum':x['a']+x['b']}\n"
r = T("create_tool", name="adder", code=code, test_args={"a": 2, "b": 3})
check("create_tool loads and tests a new tool", r["ok"] and r["test"]["sum"] == 5 and "adder" in A.TOOLS, r)
check("a self-made tool is offered to the brain", any(s["function"]["name"] == "adder" for s in A.tool_schemas()))
check("create_tool rejects bad syntax", not T("create_tool", name="bad", code="def run(:")["ok"])
check("create_tool cannot replace a built-in", not T("create_tool", name="run_command", code=code)["ok"])
check("a failed update keeps the old tool", not T("create_tool", name="adder", code="TOOL={}\ndef run(a):\n    return 1/0\nraise SystemError('x')")["ok"]
      and T("adder", a=1, b=1)["sum"] == 2)
check("create_tool remove", T("create_tool", action="remove", name="adder")["ok"] and "adder" not in A.TOOLS)
check("workspace modes list", "coding" in T("workspace_mode", action="list")["modes"])
check("workspace mode save", T("workspace_mode", action="save", name="zz", urls=[])["ok"] and "zz" in T("workspace_mode", action="list")["modes"])
check("clean_disk audit deletes nothing", T("clean_disk", action="audit")["ok"])
check("read_document reads text", T("read_document", path=os.path.abspath(__file__), max_chars=500)["ok"])
check("sentry status idle", T("sentry", action="status")["watching"] is False)
check("meeting_scribe stop when idle fails cleanly", not T("meeting_scribe", action="stop")["ok"])
print(f"\n{len(FAILS)} failed" if FAILS else "\nALL PASS")
sys.exit(1 if FAILS else 0)
