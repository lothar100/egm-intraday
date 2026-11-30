"""Independently account every native Strategies economics cut and exercise both public paths."""
from collections import deque
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from verify_explorer_history import PREVIEW, fake
from verify_native_reattach_gtk import Driver

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE,TIMELINE,NOTIFICATIONS,OUT=(Path(x).resolve() for x in sys.argv[1:])
DLL=EVIDENCE/PREVIEW
NATIVE=EVIDENCE/"build/bin/Egm.PaperOrderTelemetryEvidence/release/Egm.PaperOrderTelemetryEvidence.dll"
sys.path.insert(0,str(ROOT/"ops"))
import omarchy_paper_hour as pub
from omarchy_paper_launcher import NOTIFICATIONS_MANIFEST, NOTIFICATIONS_PASS, PNL_ID, PNL_PASS, STRATEGIES_ID, STRATEGIES_PASS

HEADLESS="--native-strategies-economics"
VISIBLE="--gtk-strategies-timeline-with-economics"
PROFILE="--strategies-pnl"
QUOTE_UNITS="synthetic quote units"


def digest(raw):return sha256(raw).hexdigest()


def run(*args,env=None,code=0):
    p=subprocess.run(args,capture_output=True,timeout=15,env=env)
    assert p.returncode==code,p
    assert not (p.stderr if code==0 else p.stdout),p
    return p.stdout if code==0 else p.stderr


def reconcile(t,e):
    assert (e["schemaVersion"],e["kind"],e["nativeTerminal"],e["syntheticOnly"])==(1,"sealedSyntheticStrategyEconomics",True,True)
    assert (e["currency"],e["centsPerUnit"],e["instrument"],e["allocation"])==("syntheticQuoteUnits",100,"TEST","chronologicalFifo")
    for field in ("runId","quoteSha256","planSha256","instrument"):assert t[field]==e[field]
    assert e["timelineSha256"]==pub.STRATEGIES_REPORT
    assert e["feePolicy"]==dict(amountPerFilledUnitCents=1,appliesTo="acceptedBuyAndSellFills",hypotheticalExitFee=False)
    owners=("momentum","range")
    lots={key:deque() for key in owners}
    cash={key:0 for key in owners}
    realized=cash.copy(); fees=cash.copy()
    observed=[]
    for i,(n,c) in enumerate(zip(t["cuts"],e["cuts"],strict=True)):
        assert (c["index"],c["cutMs"],c["quoteResult"],c["quoteSha256"])==(i,5000*i,n["quoteResult"],n["quoteSha256"])
        assert [f["key"] for f in c["owners"]]==list(owners)
        ready=n["quoteResult"]=="ready"
        # Rebuild the known authored quote grid, then require the exact same native Ready cut
        # and its raw quote pin. Never accept its bid on a blocked physical record.
        bid=10000+3*i+8*(i%3)-2
        if ready:
            assert c["mark"]==dict(quoteSha256=n["quoteSha256"],bidCents=bid,
                receivedAtUtc=f"2026-01-07T14:{30+5*i//60:02d}:{5*i%60:02d}Z",ageMs=18)
        else:assert c["mark"] is None
        for key,cycle,book,actual in zip(owners,n["cycles"],n["owners"],c["owners"],strict=True):
            action=cycle["native"]
            matches=[]
            if action and action["fill"]:
                fill=action["fill"]
                assert action["outcome"]=="accepted" and action["owner"]==key==cycle["owner"] and ready
                units=fill["units"]; unit=round(fill["price"]*100)
                assert (unit==bid if fill["side"]=="sell" else unit==bid+5)
                fees[key]+=units
                if fill["side"]=="buy":
                    lots[key].append((fill["id"],units,unit+1));cash[key]-=units*(unit+1)
                else:
                    assert fill["side"]=="sell"
                    cash[key]+=units*(unit-1)
                    for _ in range(units):
                        id_,left,cost=lots[key].popleft()
                        if left>1:lots[key].appendleft((id_,left-1,cost))
                        profit=unit-1-cost
                        realized[key]+=profit
                        if matches and matches[-1]["entryFillId"]==id_:
                            matches[-1]["units"]+=1;matches[-1]["netRealizedCents"]+=profit
                        else:matches.append(dict(entryFillId=id_,exitFillId=fill["id"],units=1,netRealizedCents=profit))
            held=sum(units for _,units,_ in lots[key])
            assert held==cycle["heldUnits"]==book["heldUnits"]
            basis=sum(units*cost for _,units,cost in lots[key])
            pnl=0 if not held else held*bid-basis if ready else None
            net=None if pnl is None else realized[key]+pnl
            assert basis+cash[key]==realized[key]
            if ready:assert cash[key]+held*bid==net
            assert actual==dict(key=key,heldUnits=held,netCashMovementCents=cash[key],openBasisCents=basis,
                paidFeesCents=fees[key],realizedNetCents=realized[key],unrealizedCents=pnl,totalCents=net,closedLots=matches)
            if matches:observed.extend((m["entryFillId"],m["exitFillId"],m["units"],m["netRealizedCents"]) for m in matches)
    assert observed==[("M-part","M-closed",2,48),("M-final","M-closed",1,15),("R-fill","R-closed",2,-18)]
    assert realized==dict(momentum=63,range=-18) and sum(fees.values())==10
    mark=lambda i,j=0:e["cuts"][i]["owners"][j]["unrealizedCents"]
    assert [mark(i) for i in (3,4,5,6,7,13)]==[-12,None,None,0,33,0]
    assert [mark(i,1) for i in (10,11,13)]==[-12,10,0]
    assert e["cuts"][13]["mark"] is None and [x["totalCents"] for x in e["cuts"][13]["owners"]]==[63,-18]


def gtk(d,report,details):
    env=fake(d/"Strategies P&L controlled GTK",shutil.which("cc"),"-DSTREAM_ADVISORY","-DSTRATEGIES_GTK",
        "-DTHEME_PROBE","-DOMARCHY_FILE_PROBE","-DNOTIFICATIONS_GTK")
    r,w=os.pipe()
    with os.fdopen(r,"rb",buffering=0) as read_fd,os.fdopen(w,"wb",buffering=0) as writer,subprocess.Popen(
        ["dotnet",DLL,VISIBLE,report,details],env=dict(env,EGM_GTK_ABI_CONTROL_FD=str(r)),pass_fds=(r,),
        stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
        read_fd.close()
        try:
            g=Driver(p,writer)
            until=time.monotonic()+10
            assert [g.line(until) for _ in range(4)]==["backend:wayland","init","timer-install:100","ready"]
            def roster(index=0):
                return [(int(j),k,s=="1",bytes.fromhex(payload).decode()) for _,j,k,s,payload
                    in [row.split(":") for row in g.call(f"browser {index}")]]
            def open_detail(key):
                indexes=[j for j,k,shown,value in roster() if k=="B" and shown and value.startswith("Open "+key)]
                assert len(indexes)==1
                assert not g.call(f"button 0 {indexes[0]}")
            def shown(*needles):
                joined="\n".join(x for j,k,visible,x in roster() if visible)
                assert all(sub in joined for sub in needles),joined
            assert set(g.dump())=={0}
            shown("P&L 0.00 · realized 0.00 · unrealized 0.00",QUOTE_UNITS,"Notifications (0 unread)")
            open_detail("Momentum Watch")
            assert "No Jev probabilities" in g.dump()[1][4]
            for cut in range(1,14):
                time.sleep(5.10)
                assert not g.call("tick")
                if cut==3:
                    shown("P&L -0.12 · realized 0.00 · unrealized -0.12")
                    assert "Native Ready bid 100.07" in g.dump()[1][4]
                if cut in (4,5):
                    shown("P&L unavailable · realized 0.00 · unrealized unavailable")
                    assert "open value unavailable" in g.dump()[1][4]
                if cut==6:shown("P&L 0.00 · realized 0.00 · unrealized 0.00","Notifications (4 unread)")
                if cut==8:
                    shown("P&L +0.63 · realized +0.63 · unrealized 0.00")
                    assert not g.call("close 1")
                    open_detail("Range Guard")
                if cut==10:
                    shown("P&L -0.12 · realized 0.00 · unrealized -0.12")
                    assert "Range Guard" in g.dump()[2][4] and "Native Ready bid 100.36" in g.dump()[2][4]
                if cut==12:shown("P&L -0.18 · realized -0.18 · unrealized 0.00")
                if cut==13:
                    shown("P&L +0.63 · realized +0.63 · unrealized 0.00","P&L -0.18 · realized -0.18 · unrealized 0.00")
                    assert "flat, no mark needed" in g.dump()[2][4]
            assert not g.call("activate 0 Restart session")
            shown("P&L 0.00 · realized 0.00 · unrealized 0.00","Notifications (0 unread)")
            assert not g.call("close 2")
            assert g.call("close 0")==["quit"]
            assert p.wait(timeout=6)==0 and not p.stderr.read() and g.pending+p.stdout.read()==b"timer-remove:23\n"
        finally:
            if p.poll() is None:p.kill();p.wait(timeout=5)


def staging(d,raw):
    stage=d/"local verified build";stage.mkdir()
    original=(EVIDENCE/pub.MANIFEST).read_bytes()
    for row in original.decode().splitlines():
        _,leaf=row.split("  ");out=stage/leaf
        out.parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(EVIDENCE/leaf,out)
    (stage/"reports").mkdir()
    (stage/pub.STRATEGIES_LEAF).write_bytes(TIMELINE.read_bytes())
    (stage/pub.NOTIFICATIONS_LEAF).write_bytes(NOTIFICATIONS.read_bytes())
    (stage/pub.PNL_LEAF).write_bytes(raw)
    if (EVIDENCE/"PASS").is_file():
        for leaf in ("PASS","suites.log"):shutil.copyfile(EVIDENCE/leaf,stage/leaf)
    else:
        suite=re.search(rb"^suite=\(\n([\s\w]+?)^\)\n",(ROOT/"tests/run_offline.sh").read_bytes(),re.M)[1].split()
        (stage/"PASS").write_text(f"PASS: {len(suite)} synthetic suites; no real-market, brokerage, service or desktop verification.\n")
        markers=(STRATEGIES_PASS+"\n"+NOTIFICATIONS_PASS+"\n"+PNL_PASS+"\n").encode()
        (stage/"suites.log").write_bytes(b"".join(b"== "+n+b" ==\nstructural guard harness only\n"+
            (markers if n==b"verify_paper_hour" else b"")+b"\n" for n in suite[:-1])+
            b"== verify_offline_focus ==\nFocused native evidence: pinned exact recipes, true SDK-less reuse, scoped preflight, bounded delivery.\n")
    trace=(stage/"suites.log").read_bytes()
    legacy=original+f"{pub.STRATEGIES_REPORT}  {pub.STRATEGIES_LEAF}\n{pub.NOTIFICATIONS_REPORT}  {pub.NOTIFICATIONS_LEAF}\n".encode()
    stem=legacy+f"{pub.PNL_REPORT}  {pub.PNL_LEAF}\n".encode()
    append=lambda data,transcript: data+f"{digest(transcript)}  suites.log\n".encode()
    manifest=append(stem,trace)
    if (EVIDENCE/pub.PNL_MANIFEST).exists():assert (EVIDENCE/pub.PNL_MANIFEST).read_bytes()==manifest
    (stage/pub.PNL_MANIFEST).write_bytes(manifest)
    previous=append(legacy,trace);(stage/NOTIFICATIONS_MANIFEST).write_bytes(previous)
    return stage,trace,stem,manifest,previous


def operations(d,raw,expected):
    stage,trace,stem,manifest,older=staging(d,raw)
    home=d/"home";home.mkdir()
    config=d/"config";data=d/"data";logs=d/"state";runtime=d/"runtime";runtime.mkdir(mode=0o700)
    os.mknod(runtime/"wayland-test",stat.S_IFSOCK|0o600)
    env=dict(os.environ,HOME=str(home),XDG_CONFIG_HOME=str(config),XDG_DATA_HOME=str(data),
        XDG_STATE_HOME=str(logs),XDG_RUNTIME_DIR=str(runtime),WAYLAND_DISPLAY="wayland-test")
    env.pop("LD_LIBRARY_PATH",None)
    pin=d/"retained-pnl"; pin.write_text(digest(manifest)+"\n")
    host=Path(shutil.which("dotnet")).resolve().parent
    cli=[sys.executable,"-B",ROOT/"ops/omarchy_paper_hour.py",stage]
    install=[sys.executable,"-I","-B",ROOT/"ops/omarchy_paper_launcher.py","install",PROFILE,"--checkout",ROOT,
              "--evidence",stage,"--saved-pin",pin,"--dotnet",host]
    spy=d/"must not run";spy.mkdir()
    touched=spy/"ran";dotnet=spy/"dotnet";dotnet.write_text(f"#!/bin/sh\ntouch '{touched}'\nexit 45\n");dotnet.chmod(0o700)
    no_native=dict(env,PATH=str(spy)+":"+env["PATH"])
    marker=(PNL_PASS+"\n").encode()
    wrong_order=trace.replace(marker,b"",1).replace((STRATEGIES_PASS+"\n").encode(),
        (STRATEGIES_PASS+"\n").encode()+marker,1)
    missing=trace.replace(marker,b"",1)
    forged=missing.replace(b"== verify_offline_focus ==",
        b"== verify_offline_focus ==\n"+marker,1)
    for new_trace in (missing,wrong_order,forged):
        assert new_trace!=trace
        broken=stem+f"{digest(new_trace)}  suites.log\n".encode()
        (stage/"suites.log").write_bytes(new_trace);(stage/pub.PNL_MANIFEST).write_bytes(broken)
        pin.write_text(digest(broken)+"\n")
        refused=run(*install,env=env,code=1)
        assert b"required Strategies P&L guard" in refused or (new_trace==forged and b"another guard" in refused),refused
        for visible in ((),("--gtk",)):
            assert run(*cli,digest(broken),PROFILE,*visible,env=no_native,code=1)
        assert not touched.exists() and not config.exists() and not data.exists() and not logs.exists()
    (stage/"suites.log").write_bytes(trace);(stage/pub.PNL_MANIFEST).write_bytes(manifest);pin.write_text(digest(manifest)+"\n")
    assert run(*cli,digest(older),"--strategies",env=env)==NOTIFICATIONS.read_bytes()
    assert run(*cli,digest(manifest),PROFILE,env=env)==expected
    assert run(*cli,digest(older),PROFILE,env=no_native,code=1) and not touched.exists()
    old_pin=d/"retained-bell";old_pin.write_text(digest(older)+"\n")
    old=install.copy();old[old.index(PROFILE)]="--strategies";old[old.index(pin)]=old_pin
    assert b"EGM Strategies TEST" in run(*old,env=env)
    prior=data/"applications"/(STRATEGIES_ID+".desktop");saved=prior.read_bytes()
    assert b"EGM Strategies P&L TEST" in run(*install,env=env) and prior.read_bytes()==saved
    entry=data/"applications"/(PNL_ID+".desktop")
    assert b" launch-strategies-pnl " in entry.read_bytes()
    if shutil.which("desktop-file-validate"):assert not run("desktop-file-validate",entry,env=env)
    if shutil.which("gio"):
        assert not run("gio","launch",entry,env=env)
        until=time.monotonic()+12
        while True:
            completed=[p for p in (logs/PNL_ID).glob("launch-*.log") if b"EGM Strategies P&L exit: " in p.read_bytes()]
            if completed:break
            assert time.monotonic()<until
            time.sleep(.025)
        assert len(completed)==1 and stat.S_IMODE(completed[0].stat().st_mode)==0o600
        assert b"EGM Strategies P&L exit: 3\n" in completed[0].read_bytes() # real GTK without compositor


raw=run("dotnet",NATIVE,"capture-synthetic-strategy-economics")
assert len(raw)<pub.PNL_LIMIT and raw.count(b"\n")==2 and raw.endswith(b"\n") and digest(raw)==pub.PNL_REPORT
first,second=raw.splitlines(keepends=True)
assert first==TIMELINE.read_bytes()
t,e=map(json.loads,(first,second))
reconcile(t,e)
with tempfile.TemporaryDirectory(prefix="strategies-pnl-") as temp:
    d=Path(temp);accounting=d/"sealed accounting proof.json";accounting.write_bytes(second)
    summary=run("dotnet",DLL,HEADLESS,TIMELINE,accounting)
    parsed=json.loads(summary)
    assert parsed==dict(schemaVersion=1,kind="syntheticStrategiesEconomicsVerified",syntheticOnly=True,runId=t["runId"],
        timelineSha256=pub.STRATEGIES_REPORT,economicsSha256=digest(second),currency="syntheticQuoteUnits",cuts=16,
        terminalRealizedCents=45,terminalFeesCents=10,owners=[dict(key="momentum",realizedNetCents=63),dict(key="range",realizedNetCents=-18)])
    for changed in (lambda x:x.update(runId="0"*64),
                    lambda x:x["cuts"][3]["owners"][0].update(key="range"),
                    lambda x:x["cuts"][4].update(mark=x["cuts"][3]["mark"]),
                    lambda x:x["cuts"][1]["owners"][0].update(paidFeesCents=7),
                    lambda x:x["cuts"][3].update(mark=x["cuts"][6]["mark"]),
                    lambda x:x["feePolicy"].update(hypotheticalExitFee=True)):
        altered=deepcopy(e);changed(altered)
        invalid=d/"invalid";invalid.write_text(json.dumps(altered,separators=(",",":"))+"\n")
        assert b"before GTK" in run("dotnet",DLL,VISIBLE,TIMELINE,invalid,code=1)
    assert b"before GTK" in run("dotnet",DLL,VISIBLE,TIMELINE,d/"missing",code=1)
    gtk(d,TIMELINE,accounting)
    operations(d,raw,summary)
    OUT.write_bytes(raw)
print("PASS: exact owner FIFO, paid-only synthetic fees, causal native marks, unknown vs flat zero, true GTK roster and separate pinned menu.")
print(PNL_PASS)
