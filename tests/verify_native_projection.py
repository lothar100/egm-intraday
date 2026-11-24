"""Validate GTK presentation and library exports without initializing a display."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


PLAN_SHA = "4910b9e15af29c569e435b611364c3e32fdc3cfbf0b92538de70d5d3989b3ece"


def check(ok, detail):
    if not ok: raise AssertionError(detail)


def verify(preview, source, work, evidence=None, probe_out=None):
    env = dict(os.environ, TZ="UTC", LANG="C", XDG_RUNTIME_DIR=str(work))
    for key in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET"):
        env.pop(key,None)

    def run(*args, opts=None):
        return subprocess.run(["dotnet",preview,*args], capture_output=True, env=env if opts is None else opts, timeout=10)

    def good(*args, opts=None):
        r=run(*args,opts=opts)
        check(r.returncode==0 and not r.stderr and r.stdout.endswith(b"\n") and r.stdout.count(b"\n")==1,r)
        return json.loads(r.stdout),r.stdout

    headless,_=good(source)
    plan,raw=good("--native-plan",source)
    check(sha256(raw).hexdigest()==PLAN_SHA and
          good("--native-plan",source,opts=dict(env,TZ="America/New_York"))[1]==raw,"Deterministic native model")
    ex,pa,de,li=plan["initialWindows"]
    check(plan["kind"]=="omarchyNativeWindowPlan" and not plan["controlsAvailable"]
          and [x["role"] for x in plan["initialWindows"]]==["explorer","paper","detail","liveDisabled"]
          and len({x["title"] for x in plan["initialWindows"]})==4 and
          all(x["width"]>0 and x["height"]>0 and "OFFLINE" in x["title"] for x in plan["initialWindows"]),
          "Expected four independent role descriptions")
    check(plan["cursor"]==headless["views"][0]["cursor"] and plan["selectedRunId"]==headless["selectedRunId"] and
          all("No live connection or trading controls" in x["body"] for x in plan["initialWindows"]),
          "Managed and native projection selected different state")
    check("Held units: 2" in pa["body"] and "Reserved buy units: 2" in pa["body"] and
          "Potential units: 4 / cap 4" in pa["body"] and "Working order: B" in pa["body"] and
          "Replay input completed: no" in pa["body"],"Native projection hid exposure")
    check("Type: requestCancel" in de["body"] and "Quote SHA-256" in ex["body"] and
          "Live view unavailable" in li["body"] and "No orders or market data" in li["body"],"Role-specific data")

    trace=json.loads(source.read_bytes())
    local=work/"trace.json"
    def local_plan(events):
        local.write_text(json.dumps(dict(schemaVersion=1,events=events)))
        return good("--native-plan",local)[0]

    x=local_plan(trace["events"]+[dict(kind="disconnect")])
    check(all("Stale last-known snapshot" in x["body"] for x in x["initialWindows"][:3]) and
          "Held units: 2" in x["initialWindows"][1]["body"],"Native stale data mistaken for fresh")
    different="a"*64
    cur=plan["cursor"]["runId"]
    x=local_plan(trace["events"]+[dict(kind="attach",runId=different)])
    check(x["selectedRunId"]==different and x["cursor"]["runId"]==cur and
          f"Selected run: {different}" in x["initialWindows"][1]["body"] and
          f"Displayed run: {cur}" in x["initialWindows"][1]["body"] and
          "Stale last-known snapshot" in x["initialWindows"][1]["body"],"Old exposure attributed to new selection")
    x=local_plan([trace["events"][0]])
    check(x["cursor"]["status"]=="noSnapshot" and "No validated snapshot" in x["initialWindows"][1]["body"] and
          "Held units" not in x["initialWindows"][1]["body"],"Native no-state invented numeric exposure")

    # These explicit GTK requests must fail before any load/init. There is no usable display in the test.
    for env_case in (env, dict(env,DISPLAY="unused.invalid:0"),dict(env,WAYLAND_DISPLAY="../wayland"),
                     dict(env,WAYLAND_DISPLAY="wayland-test",WAYLAND_SOCKET="42")):
        r=run("--gtk",source,opts=env_case)
        check(r.returncode==3 and not r.stdout and b"no GTK initialization" in r.stderr,r)
    abi,abi_bytes=good("--gtk-probe")
    check(abi["kind"]=="gtk3SymbolProbe" and abi["displayInitialized"] is False and
          [l["library"] for l in abi["libraries"]]==["libgtk-3.so.0","libgobject-2.0.so.0","libgdk-3.so.0","libglib-2.0.so.0"] and
          abi["exportsAvailable"]==all(x["loadable"] and not x["missingExports"] for x in abi["libraries"]),
          "Probe reported fake visual behavior or invalid dependencies")
    if evidence:
        with evidence.open("xb") as f: f.write(raw)
    if probe_out:
        with probe_out.open("xb") as f: f.write(abi_bytes)
    print(f"PASS: native plan, stale/no-state guards; GTK exports available={abi['exportsAvailable']}; no display initialized")


if __name__=="__main__":
    with TemporaryDirectory() as folder:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True),Path(folder),
               Path(sys.argv[3]) if len(sys.argv)>3 else None, Path(sys.argv[4]) if len(sys.argv)>4 else None)
