#!/usr/bin/env python3
"""Check two actual native recordings and one static GTK role at an exact historical cut."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

REPLAY, PREVIEW, REPORT=(Path(arg).resolve() for arg in sys.argv[1:])
ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"fixtures"/"synthetic-recorded-watchlist"
TAPES=(FIX/"quotes-a-v1.jsonl",FIX/"quotes-b-v1.jsonl")
TAPE_PINS=("b853b544234e24d3160767946d88e8b8b56ed3d4e1fb85048058ba7c6b9ad86d",
           "4417b5b19bb4892667589bb857163f5f329903cb7fec0468f05d07ac6d5f6d79")
PINS=("5b492d3a01e9d83e1feeb0b64ec4910bd8ce20ddeeb76c0d3c4d15d73832c492",
      "6865240ed24bfc66974a3f988ccca0c5a800a568b1178aded92f2281bdb6d95e",
      "8b69bc0e4c0ff9ac5a15c2ac2a6044aec7504665317593b4acbafb5ae78ce483",
      "64b44f9b56b1412ce44acfaf1349185a0090eb6b53eae05f1966315f67144bd8")
SIZES=(1149,1291,900,1000)
HEADLESS="--native-recorded-watchlist-plan"
GTK="--gtk-recorded-watchlist"
ERROR=b"The exact recorded synthetic Watchlist cut could not be verified or shown.\n"
ENV={k:v for k,v in os.environ.items() if k not in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET")}
TITLE="EGM | Watchlist | HISTORICAL"
PROJECTION="includeEntirePerTapeLocalReceiptBucketAtCut"


def digest(raw):
    return sha256(raw).hexdigest()


def wire(x):
    return json.dumps(x,separators=(",",":"),ensure_ascii=False).encode()+b"\n"


def timestamp(tick):
    return f"2026-02-03T12:00:00.{tick:07d}Z"


def invoke(binary,*args,env=ENV):
    return subprocess.run(["dotnet",binary,*args],env=env,capture_output=True,timeout=10)


def ok(result):
    assert result.returncode==0 and not result.stderr,result
    return result.stdout


def refused(result):
    assert (result.returncode,result.stdout,result.stderr)==(1,b"",ERROR),result


def capture(work):
    results=[]
    original=[]
    assert tuple(digest(tape.read_bytes()) for tape in TAPES)==TAPE_PINS
    for i,tape in enumerate(TAPES):
        for j,role in enumerate(("receipt","clock")):
            b=ok(invoke(REPLAY,f"recorded-quote-{role}",tape,"--max-quote-age-ms","250"))
            p=work/f"{i}-{role} from actual native.json"
            p.write_bytes(b)
            assert (len(b),digest(b))==(SIZES[i*2+j],PINS[i*2+j])
            assert b==ok(invoke(REPLAY,f"recorded-quote-{role}",tape,"--max-quote-age-ms","250",
                                env=dict(ENV,TZ="America/New_York")))
            results.append(p)
            original.append(json.loads(b))

    # Prove the new extension is composing two independent genuine outputs,
    # not trusting an old replay that silently blends instrument scope.
    mix=work/"physically interleaved tape"
    rows=sorted((json.loads(row) for p in TAPES for row in p.read_bytes().splitlines()), key=lambda x:x["receivedAtUtc"])
    mix.write_bytes(b"".join(map(wire,rows)))
    for api in ("receipt","clock"):
        rejected=invoke(REPLAY,f"recorded-quote-{api}",mix,"--max-quote-age-ms","250")
        assert rejected.returncode==1 and not rejected.stdout and b"Use one source and instrument per replay" in rejected.stderr
    return tuple(results),original


def plan(paths,tick,env=ENV):
    return invoke(PREVIEW,HEADLESS,timestamp(tick),*paths,env=env)


def quote_fields(row):
    return tuple(row[k] for k in ("bid","ask","spread"))


def expected_rows(outputs,cut_tick):
    """Independent tick-based oracle derives prefix only, not last good prices."""
    cut=timestamp(cut_tick)
    def ticks(t):
        return int(t[20:].split("+",1)[0].rstrip("Z").ljust(7,"0"))
    for receipt,clock in zip(outputs[::2],outputs[1::2],strict=True):
        rows=[(r,c) for r,c in zip(receipt["rows"],clock["rows"],strict=True)
              if ticks(c["receivedAtUtc"])<=ticks(cut)]
        if not rows:
            yield receipt["instrument"],0,None,None,None,(None,None,None)
            continue
        last_physical=rows[-1][0]
        # A non-ready effective verdict is kept, even if an earlier price was ready.
        r,c=next((r,c) for r,c in reversed(rows) if r["result"] not in ("duplicate","outOfOrder"))
        event_age=cut_tick-ticks(c["eventAtUtc"])
        receipt_age=cut_tick-ticks(c["receivedAtUtc"])
        if r["result"]!="ready":
            status="nativeQuoteBlocked"
        elif event_age>32 and receipt_age>20:
            status="sourceAndReceiptStaleAtCut"
        elif event_age>32:
            status="sourceStaleAtCut"
        elif receipt_age>20:
            status="receiptStaleAtCut"
        else:
            status="readyAtFixtureCut"
        values=(r["bid"],r["ask"],r["ask"]-r["bid"]) if status=="readyAtFixtureCut" else (None,None,None)
        yield receipt["instrument"],len(rows),last_physical["line"],(r["line"],r["result"],event_age,receipt_age),status,values


def verify_cut(paths,outputs,tick):
    raw=ok(plan(paths,tick))
    report=json.loads(raw)
    assert report["schemaVersion"]==1 and report["kind"]=="omarchyRecordedWatchlistPlan"
    assert report["cutAtUtc"]==timestamp(tick) and report["cutBasis"]==PROJECTION
    assert report["syntheticOnly"] and not any(report[k] for k in ("controlsAvailable","liveAvailable","crossSourceOrderingInferred"))
    assert (report["nativeMaxQuoteAgeMs"],report["maxSourceAgeTicks"],report["maxReceiptAgeTicks"])==(250,32,20)
    assert [(w["role"],w["menuLabel"],w["title"],w["scrollable"]) for w in report["initialWindows"]]==[
        ("recordedWatchlist","Watchlist",TITLE,True)]
    assert len(report["rows"])==2
    for actual,oracle in zip(report["rows"],expected_rows(outputs,tick),strict=True):
        symbol,n,physical,effective,status,prices=oracle
        assert (actual["instrument"],actual["source"],actual["visiblePhysicalRows"])==(symbol,"quote-"+symbol[-1].lower(),n)
        assert quote_fields(actual)==prices
        if n==0:
            assert actual["status"]=="noEffectiveObservation" and actual["latestPhysical"] is actual["latestEffective"] is None
            continue
        assert actual["latestPhysical"]["line"]==physical
        assert actual["status"]==status
        q=actual["latestEffective"]
        assert (q["line"],q["nativeVerdict"],q["sourceAgeTicks"],q["receiptAgeTicks"])==effective
        assert q["sourceWithinCutLimit"]==(0<=effective[2]<=32)
        assert q["receiptWithinCutLimit"]==(0<=effective[3]<=20)
    body=report["initialWindows"][0]["body"]
    assert "WATCHLIST · RECORDED SYNTHETIC DATA ONLY" in body and "No live prices, trading controls, or shared sequencing." in body
    assert body.count("Bid, ask and spread unavailable.")==sum(1 for row in report["rows"] if row["bid"] is None)
    return report,raw


def gtk_env(work):
    compiled=work/"libgtk-3.so.0"
    cc=shutil.which("cc")
    assert cc
    subprocess.run([cc,"-std=c11","-Wall","-Wextra","-Werror","-shared","-fPIC",
                    Path(__file__).with_name("fake_recorded_watchlist_gtk.c"),"-o",compiled],
                   check=True,capture_output=True,timeout=10)
    for lib in ("libgdk-3.so.0","libgobject-2.0.so.0","libglib-2.0.so.0"):
        (work/lib).symlink_to(compiled.name)
    return dict(ENV,LD_LIBRARY_PATH=str(work),XDG_RUNTIME_DIR=str(work),WAYLAND_DISPLAY="watchlist-offline-abi")


def main(work):
    assert REPLAY.stat().st_size<2_097_152 and PREVIEW.stat().st_size<1_048_576
    paths,outputs=capture(work)
    assert [r["result"] for r in outputs[0]["rows"]]==[
        "ready","duplicate","ready","sequenceConflict","duplicate","outOfOrder","snapshotRequired","ready"]
    assert [r["result"] for r in outputs[2]["rows"]]==[
        "ready","marketHalted","ready","duplicate","ready","futureQuote"]
    controls=(0,95,99,100,119,120,121,129,130,147,148,150,151,160,161,162,163,165,169,170,171,172,180)
    reports={}
    for tick in controls:
        reports[tick],raw=verify_cut(paths,outputs,tick)
        if tick in (95,100,147,163,170,171):
            assert raw==ok(plan(paths,tick,dict(ENV,TZ="America/New_York",LANG="en_US.UTF-8")))
    a,b=reports[100]["rows"]
    assert quote_fields(a)==(99,100,1) and (b["latestEffective"]["line"],b["latestEffective"]["nativeVerdict"])==(2,"marketHalted")
    assert "199" not in reports[100]["initialWindows"][0]["body"]  # Ready B row in the tied bucket may not flash.
    assert reports[95]["rows"][0]["latestPhysical"] is None
    assert "139" not in reports[95]["initialWindows"][0]["body"]
    assert reports[120]["rows"][0]["latestPhysical"]["nativeVerdict"]=="duplicate"
    assert reports[120]["rows"][0]["latestEffective"]["receiptAgeTicks"]==20
    assert reports[121]["rows"][0]["status"]=="receiptStaleAtCut"
    assert reports[147]["rows"][1]["latestEffective"]["sourceAgeTicks"]==32
    assert reports[148]["rows"][1]["status"]=="sourceStaleAtCut"
    assert reports[151]["rows"][1]["status"]=="sourceAndReceiptStaleAtCut"
    assert reports[162]["rows"][0]["latestPhysical"]["nativeVerdict"]=="duplicate"
    assert reports[163]["rows"][0]["latestPhysical"]["nativeVerdict"]=="outOfOrder"
    assert reports[161]["rows"][0]["latestEffective"]|dict(sourceAgeTicks=15,receiptAgeTicks=2)==reports[163]["rows"][0]["latestEffective"]
    assert reports[165]["rows"][0]["latestEffective"]["nativeVerdict"]=="snapshotRequired"
    assert quote_fields(reports[170]["rows"][0])==(139,140,1)
    assert reports[171]["rows"][1]["latestEffective"]["sourceAgeTicks"]==-1
    # Those clocks are later within cut bounds, but cannot retroactively turn 'future at receipt' into Ready.
    assert reports[172]["rows"][1]["latestEffective"]["sourceWithinCutLimit"]
    assert reports[172]["rows"][1]["latestEffective"]["nativeVerdict"]=="futureQuote"
    assert quote_fields(reports[172]["rows"][1])==(None,None,None)

    for invalid in (timestamp(181),timestamp(95).replace("Z","+00:00"),timestamp(95)[:-1]+"0Z",
                    "2026-02-03T11:59:59.9999999Z","2026-02-03T12:00:00Z","now"):
        refused(invoke(PREVIEW,HEADLESS,invalid,*paths))
    env=gtk_env(work)
    swapped=(paths[2],paths[3],paths[0],paths[1])
    crossed=(paths[0],paths[3],paths[2],paths[1])
    for p in (swapped,crossed):
        refused(invoke(PREVIEW,GTK,timestamp(95),*p,env=env))
        refused(plan(p,95))
    for i,p in enumerate(paths):
        mut=work/f"wrong pin at {i}"
        b=p.read_bytes()
        assert len(b)==SIZES[i] and b[-1:]==b"\n"
        # Whole byte pin must refuse a later per-symbol row even for a cut
        # that displays no observations from either source.
        mut.write_bytes(b[:-1]+b" ")
        mutation=paths[:i]+(mut,)+paths[i+1:]
        refused(invoke(PREVIEW,GTK,timestamp(95),*mutation,env=env))
        refused(plan(mutation,95))
    # Same-length structurally valid native data with changed out-of-cut final price.
    changed=work/"later unseen A price changed"
    late=paths[0].read_bytes().replace(b'"ask":140',b'"ask":149')
    assert json.loads(late)["rows"][-1]["ask"]==149 and len(late)==SIZES[0]
    changed.write_bytes(late)
    refused(plan((changed,*paths[1:]),95))
    fifo=work/"blocked special file"
    os.mkfifo(fifo)
    link=work/"same bytes symbolic leaf"
    link.symlink_to(paths[3])
    size=work/"extra byte"
    size.write_bytes(paths[3].read_bytes()+b" ")
    for bad in (fifo,link,work,size):
        refused(invoke(PREVIEW,GTK,timestamp(100),*paths[:3],bad,env=env))

    for tick in (100,163):
        wanted=reports[tick]["initialWindows"][0]["body"]
        output=ok(invoke(PREVIEW,GTK,timestamp(tick),*paths,env=env)).decode()
        assert [x for x in output.splitlines() if x.startswith("title:")]==[f"title:{TITLE}"]
        assert f"text-buffer:-1<{wanted}>" in output and "text-editable:0" in output
        assert "menu:Watchlist" in output and "present-existing-watchlist" in output and "watchlist-main-return:0" in output
        assert all(word not in output for word in ("timer-install", "MISSING", "WRONG", "bar:"))
    replacement=work/"replacement byte"
    replacement.write_bytes(b"broken")
    live_env=dict(env,EGM_WATCHLIST_TEST_REPLACE_PATH=str(paths[3]),
                  EGM_WATCHLIST_TEST_REPLACE_WITH=str(replacement))
    output=ok(invoke(PREVIEW,GTK,timestamp(170),*paths,env=live_env)).decode()
    assert "receipt-replaced-after-show" in output and "present-existing-watchlist" in output
    assert "Bid 139   Ask 140   Spread 1" in output and "Bid 205   Ask 206   Spread 1" in output
    assert paths[3].read_bytes()==b"broken"
    refused(invoke(PREVIEW,GTK,timestamp(170),*paths,env=env))  # a new window process must revalidate
    REPORT.write_bytes(wire(dict(schemaVersion=1,kind="recorded-watchlist-offline-test",cuts=list(reports.values()),
                     unchangedNativeTapeCodec=True, gtkAbiDoubleOnly=True)))
    print("PASS: two exact native Watchlist tapes, whole receipt buckets, independent cut ages and blocked/null prices, real static GTK ABI")


with TemporaryDirectory(prefix="native-watchlist-cuts-") as root:
    main(Path(root))
