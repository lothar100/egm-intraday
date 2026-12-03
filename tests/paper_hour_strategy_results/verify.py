"""Compare the ordinary Preview entry against the native tape and an independent FIFO."""
from collections import deque
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Event, Thread

ROOT = Path(__file__).resolve().parents[2]
HOUR = "0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0"
OWNERS = "4798aae6195cc6ff0074ecbecf9a65eafdbc48a19cba084e79ce0152e7dc3fb2"
SOURCE = "4a3ce20bc7879af69c01cb8b8a0ffa6e2b2418a2802c1468993b0a326a3a7667"
PLAN_PIN = "3914d14b363ff69e1f58a05d01bbb34f9529e21cda2f104a665e3f2b00e59695"
NATIVE = "--native-paper-hour-strategy-results"
GTK = "--gtk-paper-hour-strategy-results"
KEYS = ("momentum", "range")
NAMES = ("Momentum Watch", "Range Guard")
HEAD = "Recorded strategy P&L (synthetic quote units, not USD or account balances)"
FOOT = "Modeled fee: 0.01 per filled unit per side; no assumed exit fee."
# Independent transcription of the pinned predeclared native plan. Never take an
# action's ownership, side or sizing authority from the accounting companion.
PLAN = (
    (12, 0, "submit", "A01", "Bcap", "buy", 9),
    (30, 0, "submit", "A02", "B01", "buy", 4),
    (39, 1, "submit", "A03", "Bbusy", "buy", 1),
    (48, 0, "fill", "F01", "B01", None, 2),
    (55, 0, "requestCancel", "A04", "B01", None, None),
    (62, 0, "fill", "F02", "B01", None, 1),
    (72, 0, "confirmCancel", "C01", "B01", None, None),
    (90, 0, "submit", "A05", "S01", "sell", 3),
    (109, 0, "fill", "F03", "S01", None, 1),
    (125, 0, "fill", "F04", "S01", None, 2),
    (176, 1, "submit", "A06", "Bstale", "buy", 2),
    (193, 1, "submit", "A07", "B02", "buy", 5),
    (210, 1, "fill", "F05", "B02", None, 5),
    (230, 0, "submit", "A08", "Bcap2", "buy", 2),
    (254, 1, "submit", "A09", "S02", "sell", 5),
    (269, 1, "fill", "F06", "S02", None, 5),
    (310, 0, "submit", "A10", "B03", "buy", 3),
    (327, 0, "requestCancel", "A11", "B03", None, None),
    (340, 0, "confirmCancel", "C02", "B03", None, None),
    (365, 1, "submit", "A12", "Bhalt", "buy", 2),
    (401, 0, "submit", "A13", "B04", "buy", 6),
    (420, 0, "fill", "F07", "B04", None, 6),
    (441, 0, "submit", "A14", "S04", "sell", 6),
    (462, 0, "fill", "F08", "S04", None, 4),
    (481, 0, "fill", "F09", "S04", None, 2),
    (511, 1, "submit", "A15", "B05", "buy", 4),
    (530, 1, "fill", "F10", "B05", None, 2),
    (550, 1, "requestCancel", "A16", "B05", None, None),
    (573, 1, "confirmCancel", "C03", "B05", None, None),
    (610, 1, "submit", "A17", "S05", "sell", 2),
    (646, 1, "fill", "F11", "S05", None, 2),
    (669, 0, "submit", "A18", "B06", "buy", 2),
    (683, 0, "requestCancel", "A19", "B06", None, None),
    (705, 0, "confirmCancel", "C04", "B06", None, None),
)
EXTRA = [(720, "Complete"), (0, "Playing"), (2, "Paused"), (2, "Paused"),
         (2, "Playing"), (3, "Playing"), (0, "Playing")]


def need(ok, note):
    if not ok:
        raise AssertionError(note)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def count_cents(raw):
    n = raw * 100
    need(n == int(n), ("noncent", raw))
    return int(n)


def amount(n):
    if n is None:
        return "unavailable"
    head = "+" if n > 0 else "-" if n < 0 else ""
    return f"{head}{abs(n)//100}.{abs(n)%100:02}"


def oracle(hour, sidecar):
    need(sha((ROOT / "src/Egm.PaperOrderTelemetryEvidence/PaperHour.cs").read_bytes()) == SOURCE, "pinned plan source")
    need(sidecar["ownershipPlanSha256"] == PLAN_PIN and len(sidecar["actions"]) == len(PLAN), "pin and plan length")
    need(sidecar["quoteStates"] == ["ready", "sequenceGap", "staleQuote", "marketHalted"], "mark state schema")
    need(sidecar["ownerFields"] == ["heldUnits", "netCashMovementCents", "openBasisCents",
                                    "paidFeesCents", "realizedNetCents", "unrealizedCents", "totalCents"], "owner field schema")
    need(len(hour["cuts"]) == len(sidecar["cuts"]) == 721, "full cut set")
    lots = [deque(), deque()]
    paid, cash, realized = [0, 0], [0, 0], [0, 0]
    work = None
    checkpoint_rows, labels, allocations, pending_fill = [], [], [], []
    named_orders, fills, skipped = set(), set(), []
    j = 0
    for i, (cut, companion) in enumerate(zip(hour["cuts"], sidecar["cuts"], strict=True)):
        need(cut["index"] == i and cut["elapsedMs"] == i*5000 and len(cut["actions"]) <= 1, ("native cut", i))
        for a in cut["actions"]:
            line, owner, kind, action_id, order_id, side, qty = PLAN[j]
            b = sidecar["actions"][j]
            need((i+1, a["index"], a["type"], a["id"], a["orderId"], a["side"], a["units"]) ==
                 (line, j+1, kind, action_id, order_id, side, qty), ("authored action", j))
            need((b["physicalLine"], b["index"], b["cut"], b["owner"], b["type"], b["id"], b["orderId"],
                  b["fill"], b["outcome"]) == (line,j+1,i,KEYS[owner],kind,action_id,order_id,a["fill"],a["outcome"]),
                 ("paired admission", j))
            j += 1
            f = a["fill"]
            if a["outcome"] != "accepted":
                need(f is None, "rejected fill")
                skipped.append(action_id)
                continue
            need((f is not None) == (kind == "fill"), ("typed fill", action_id))
            if kind == "submit":
                need(work is None and order_id not in named_orders and side in ("buy","sell") and qty > 0, action_id)
                named_orders.add(order_id)
                work = [KEYS[owner], order_id, side, qty, False]
                continue
            need(work is not None and work[:2] == [KEYS[owner], order_id], ("owner and order identity", action_id))
            if kind == "requestCancel":
                need(not work[4], action_id)
                work[4] = True
                continue
            if kind == "confirmCancel":
                need(work[4], action_id)
                work = None
                continue
            need(kind == "fill" and f["id"] == action_id and f["id"] not in fills and f["orderId"] == order_id
                 and qty == f["units"] and 0 < qty <= work[3] and f["side"] == work[2] and cut["quoteStatus"] == "ready",
                 ("accepted native fill", action_id))
            fills.add(f["id"])
            if work[4]:
                pending_fill.append(action_id)
            px = count_cents(f["price"])
            need(px == count_cents(cut["ask"] if work[2] == "buy" else cut["bid"]), ("price at cut", i))
            paid[owner] += qty
            if work[2] == "buy":
                cash[owner] -= (px+1)*qty
                lots[owner].extend((action_id, px+1) for _ in range(qty))
            else:
                cash[owner] += (px-1)*qty
                need(len(lots[owner]) >= qty, ("cannot sell another owner's holdings", i))
                for _ in range(qty):
                    fid, basis = lots[owner].popleft()
                    pnl = px-1-basis
                    realized[owner] += pnl
                    key = [i, KEYS[owner], fid, action_id]
                    if allocations and allocations[-1][:4] == key:
                        allocations[-1][4] += 1
                        allocations[-1][5] += pnl
                    else:
                        allocations.append(key+[1,pnl])
            work[3] -= qty
            if work[3] == 0:
                work = None
        ready = cut["quoteStatus"] == "ready"
        mark = count_cents(cut["bid"]) if ready else None
        need(companion[:2] == [i, cut["rawQuoteSha256"]] and sidecar["quoteStates"][companion[2]] == cut["quoteStatus"]
             and companion[3] == mark and companion[5] == work, ("same cut/mark/working", i))
        need(sum(map(len,lots)) == cut["held"], ("native held", i))
        checks, text = [], []
        for k in range(2):
            basis = sum(cost for _,cost in lots[k])
            held = len(lots[k])
            unrealized = 0 if not held else None if mark is None else mark*held-basis
            total = None if unrealized is None else realized[k]+unrealized
            need(cash[k]+basis == realized[k], ("cash/basis",i,k))
            row = [held,cash[k],basis,paid[k],realized[k],unrealized,total]
            need(companion[6][k] == row, ("companion disagrees with oracle",i,k,row,companion[6][k]))
            checks.append(row)
            text.append(f"{NAMES[k]} | Realized {amount(realized[k])} | Unrealized {amount(unrealized)} | Total {amount(total)}")
        checkpoint_rows.append(checks)
        labels.append("\n\n"+"\n".join([HEAD,*text,FOOT]))
    need(j == len(PLAN) and len(fills) == hour["nativeFills"] == 11 and pending_fill == ["F02"] and len(skipped) == 5,
         ("fill and nonfill controls",j,sorted(fills),pending_fill,skipped))
    need(allocations == sidecar["allocations"] and work is None, "FIFO allocation and terminal open order")
    need(checkpoint_rows[450] == [[6,-60125,60318,12,193,None,None],[0,-385,0,10,-385,0,-385]], "stale open vs flat")
    need(checkpoint_rows[451][0][-3:] == [193,0,193], "mark recovery on ready cut")
    need(checkpoint_rows[-1] == [[0,311,0,18,311,0,311],[0,-169,0,14,-169,0,-169]], "terminal owners")
    need(sum(realized)==142 and sum(paid)==32, "terminal total and fees")
    return labels, dict(owners=2,cuts=721,checkedOwnerRows=1442,acceptedFills=len(fills),
                        rejectedAttempts=skipped,fillWhileCancelPending=pending_fill,FIFOAllocations=len(allocations),
                        staleCut=checkpoint_rows[450],restoredCut=checkpoint_rows[451],
                        terminal=checkpoint_rows[-1],terminalNetCents=sum(realized),paidFeesCents=sum(paid))


def paused_stream(argv, data, env, directory):
    # Two pumps drain both pipes. Either first byte becomes observable, even
    # without a newline. Holding the complete valid bytes is not giving EOF.
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,cwd=directory,env=env,bufsize=0) as child:
        out, err, observed = [], [], Event()
        def pump(pipe, pieces):
            first = pipe.read(1)
            if first:
                observed.set()
                pieces.append(first)
                pieces.append(pipe.read())
        threads = [Thread(target=pump,args=(child.stdout,out),daemon=True),
                   Thread(target=pump,args=(child.stderr,err),daemon=True)]
        for t in threads:
            t.start()
        def write(raw):
            view = memoryview(raw)
            while view:
                n = child.stdin.write(view)
                need(n and n > 0, "write progress")
                view = view[n:]
        try:
            split = data.index(b"\n")
            for fragment in (data[:1],data[1:split],data[split:split+2],data[split+2:]):
                write(fragment)
            need(not observed.wait(.3) and child.poll() is None, ("no early bytes / process exit",argv[-1]))
            child.stdin.close()
            code = child.wait(20)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(5)
        for t in threads:
            t.join(10)
            need(not t.is_alive(), "physical stdout/stderr EOF")
        return code,b"".join(out),b"".join(err)


def main():
    need(len(sys.argv)==5, "NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL NEW_EVIDENCE_DIR")
    native,base,candidate = (Path(p).resolve(strict=True) for p in sys.argv[1:4])
    directory = Path(sys.argv[4]).resolve()
    need(directory!=ROOT and ROOT not in directory.parents, "dedicated evidence directory outside source")
    directory.mkdir()
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("DOTNET_", "COREHOST_", "CORECLR_", "COMPLUS_", "COR_", "NUGET_", "WAYLAND_", "XDG_RUNTIME_DIR"))}
    dotnet = Path(shutil.which("dotnet")).resolve(strict=True)
    env.update(DOTNET_CLI_HOME=str(directory/"home"), NUGET_PACKAGES=str(directory/"packages"),
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true",
               MSBuildEnableWorkloadResolver="false",DOTNET_NOLOGO="1",DOTNET_EnableDiagnostics="0")
    def child(args,data=b"",limit=30):
        return subprocess.run([dotnet,*args],input=data,capture_output=True,cwd=directory,env=env,timeout=limit)
    def good(result,label):
        need(result.returncode==0 and not result.stderr, (label,result.returncode,result.stderr[:2000]))
        return result.stdout
    raw = good(child([native,"capture-synthetic-paper-hour-owners"]),"native split producer")
    need(raw == good(child([native,"capture-synthetic-paper-hour-owners"]),"repeat native producer"), "native byte parity")
    h,o = raw.splitlines(keepends=True)
    need((sha(h),sha(o))==(HOUR,OWNERS),"original byte-image pins")
    need(h==good(child([native,"capture-synthetic-paper-hour"]),"original native producer"), "original native bytes")
    for name,data in (("native-pair.jsonl",raw),("native-hour.json",h),("native-owners.json",o)):
        (directory/name).write_bytes(data)
    labels,proof = oracle(json.loads(h,parse_float=Decimal),json.loads(o,parse_float=Decimal))
    result = child([candidate,NATIVE],raw)
    normal = good(result,"normal headless production")
    need(normal.endswith(b"\n") and normal.count(b"\n")==721,"strict output count")
    (directory/"production-view.jsonl").write_bytes(normal)
    live="Native GTK needs a local Linux Wayland display; no GTK initialization was attempted."
    code,out,err = paused_stream([dotnet,candidate,NATIVE],raw,env,directory)
    need((code,out,err)==(0,normal,b""),"fragmented EOF determinism")
    code,out,err = paused_stream([dotnet,candidate,GTK],raw,env,directory)
    need(code==3 and out==b"" and err.decode().strip()==live,"unchanged GTK/display refusal after physical EOF")
    refusal = b"Recorded Hour strategy results refused:"
    negatives = dict(empty=b"", reversed=o+h, repeated_hour=h+h, repeated_owner=o+o, missing_companion=h,
                     missing_hour=o, missing_final_lf=raw[:-1], changed_hour=h.replace(b'"TEST"',b'"FAKE"',1)+o,
                     changed_owner=h+o.replace(b'"TEST"',b'"FAKE"',1), third_line=raw+b"{}\n",
                     extra_newline=raw+b"\n", extra_byte=raw+b"x", crlf=h[:-1]+b"\r\n"+o,
                     bom=b"\xef\xbb\xbf"+raw, overflow=b"x"*(640*1024+1),
                     over_hour=b" "*(512*1024)+b"\n"+o, over_owner=h+b" "*(128*1024)+b"\n")
    rejections={}
    for role in (NATIVE,GTK):
        for name,data in negatives.items():
            need(data!=raw,("changed control",name))
            r=child([candidate,role],data)
            need(r.returncode==1 and r.stdout==b"" and r.stderr.startswith(refusal),(role,name,r.returncode,r.stderr))
            rejections[role+":"+name]=r.returncode
        r=child([candidate,role,"path-not-accepted"],raw)
        need((r.returncode,r.stdout,r.stderr)==(2,b"",b""),(role,"extra args"))
        rejections[role+":extra_argument"]=r.returncode
    legacy_args = [
        ("--native-paper-hour-summary","native-hour.json"),
        ("--native-paper-hour-owners-summary","native-hour.json","native-owners.json"),
        ("--native-paper-hour-owner-cut","native-hour.json","native-owners.json","450"),
        ("--gtk-paper-hour","native-hour.json"),
    ]
    for launch in legacy_args:
        old,new=(child([dll,*launch]) for dll in (base,candidate))
        need((old.returncode,old.stdout,old.stderr)==(new.returncode,new.stdout,new.stderr),("legacy mode parity",launch))
        if os.name=="nt":
            need(old.returncode==1 and old.stdout==b"",("unchanged Windows file gate",launch))
    shutil.copyfile(ROOT/"global.json",directory/"global.json")
    shutil.copyfile(Path(__file__).with_name("Runner.cs"),directory/"Program.cs")
    (directory/"Witness.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
        '<Nullable>enable</Nullable></PropertyGroup></Project>',encoding="ascii")
    (directory/"NuGet.Config").write_text(
        "<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>",
        encoding="ascii")
    b = child(["build","Witness.csproj","-c","Release","--configfile","NuGet.Config","--warnaserror",
               "--disable-build-servers","-m:1","-p:NuGetAudit=false","-p:UseSharedCompilation=false"],limit=90)
    (directory/"witness-build.log").write_bytes(b.stdout)
    (directory/"witness-build.stderr").write_bytes(b.stderr)
    if os.name=="nt" and b.stderr.strip()==b"An issue was encountered verifying workloads. For more information, run `dotnet workload update`.":
        b.stderr=b""
    good(b,"witness build")
    w = good(child([directory/"bin/Release/net10.0/Witness.dll",base,candidate,directory/"native-hour.json",
                    directory/"native-pair.jsonl"]),"exact typed witness")
    (directory/"witness.json").write_bytes(w)
    witness=json.loads(w)
    plain_mode="test-only-legacy-pinned-hydration" if os.name=="nt" else "production-file-capture"
    need(witness["plain"]==witness["legacy"]==plain_mode and witness["scored"]=="production-pair-capture","admission paths")
    production=list(map(json.loads,normal.splitlines()))
    expected=[(i,"Complete" if i==720 else "Playing") for i in range(721)]
    need([(r["cut"],r["status"]) for r in production]==expected,"production cursor")
    need([(r["cut"],r["status"]) for r in witness["rows"]]==expected+EXTRA,"witness cursor")
    need(production==witness["rows"][:721],"headless production vs complete window witness")
    for row in witness["rows"]:
        n=row["cut"]
        need(row["body"].endswith(labels[n]),("exact oracle scoreboard",n,row))
    proof.update(pairBytes=len(raw),pairSha256=sha(raw),nativeHourSha256=sha(h),nativeOwnerSha256=sha(o),
                 headlessBytes=len(normal),headlessSha256=sha(normal), unchangedWindowProofRows=len(witness["rows"]),
                 rejections=rejections,legacyGateTuples=len(legacy_args),plainAdmission=plain_mode,
                 scoreboardAdmission=witness["scored"],fragmentedPhysicalEofModes=2,visualGtkAccepted=False)
    (directory/"proof.json").write_text(json.dumps(proof,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(proof))


if __name__=="__main__":
    main()

