"""Verify the ordinary combined preview against actual native receipts and independent oracles."""
from decimal import Decimal, localcontext
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
PAIR = runpy.run_path(str(ROOT / "tests/paper_hour_strategy_results/verify.py"))
need, sha, account_oracle = PAIR["need"], PAIR["sha"], PAIR["oracle"]
HOUR, OWNERS = PAIR["HOUR"], PAIR["OWNERS"]
EXPLORER = "0fee5574cadc7be8ad3d64e7c0d6b35c531332fd9bcefbfd3fb58c1cc14b006f"
KEYS = ("paper:test","stock:aapl","stock:msft","crypto:btc-usd","crypto:eth-usd")
NATIVE = "--native-paper-hour-explorer-strategy-results"
GTK = "--gtk-paper-hour-explorer-strategy-results"
PAPER_SCOPE = "\nPaper results are for TEST only; chart selection does not change the strategy."
QTYSTATE = ("ready", "sequenceGap", "snapshotRequired", "staleQuote", "marketHalted")
B = 1024


def j(raw):
    return json.loads(raw, parse_float=Decimal)


def check_plot(plot, key, instrument, run_pin, track_pin, quotes, cut):
    first = max(0,cut-59)
    verified = []
    fragment = []
    for i in range(first,cut+1):
        q = quotes[i]
        state = q.get("quoteStatus",q.get("result"))
        need(q["index"]==i and state in QTYSTATE,("underlying track order/status",key,i))
        if state=="ready":
            need(q["bid"] is not None and q["ask"] is not None and q["bid"]<=q["ask"],
                 ("exact ready source bid/ask",key,i))
            fragment.append((i,q["sequence"],Decimal(q["bid"]),Decimal(q["ask"])))
        else:
            need(q["bid"] is None and q["ask"] is None,("gap must omit source prices",key,i))
            if fragment:
                verified.append(fragment)
                fragment = []
    if fragment:
        verified.append(fragment)
    if not verified:
        need(plot is None,("no valid plot points",key,cut))
        return 0
    ready_count = sum(map(len,verified))
    raw_min = min(x[2] for chunk in verified for x in chunk)
    raw_max = max(x[3] for chunk in verified for x in chunk)
    high = raw_max if raw_max!=raw_min else raw_max+Decimal(".01")
    is_test = key==KEYS[0]
    expect = dict(status="verifiedRollingSyntheticHour" if is_test else "verifiedExplorerFictionalTrack",
                  inputQuoteSha256=run_pin,receiptSha256=track_pin,source="synthetic-hour" if is_test else "synthetic-explorer",
                  instrument=instrument,maxQuoteAgeMs=250,horizontalAxis="fixture time",
                  verticalAxis="executable bid/ask" if is_test else "fictional bid/ask",bidStyle="solid/filled",
                  askStyle="dashed/hollow",firstLine=first+1,lastLine=cut+1,minPrice=raw_min,maxPrice=high,
                  readyCount=ready_count,rows=[])
    need(plot is not None and {k:v for k,v in plot.items() if k!="segments"}==expect,("plot scope/bounds",key,cut))
    need(len(plot["segments"])==len(verified),("segment count",key,cut))
    close = Decimal("1e-26")
    for segment, chunk in zip(plot["segments"],verified,strict=True):
        need(len(segment["points"])==len(chunk),("segment length",key,cut))
        for p,(n,seq,bid,ask) in zip(segment["points"],chunk,strict=True):
            need([p[k] for k in ("line","sequence","bid","ask")]==[n+1,seq,bid,ask],("exact point",key,cut,n))
            x=Decimal(".5") if first==cut else Decimal(n-first)/Decimal(cut-first)
            need(abs(p["x"]-x)<close and abs(p["bidY"]-(high-bid)/(high-raw_min))<close
                 and abs(p["askY"]-(high-ask)/(high-raw_min))<close,("geometry",key,cut,n))
    return ready_count


def main():
    need(len(sys.argv)==5, "NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL NEW_OUTPUT_DIR")
    native,base,candidate=(Path(p).resolve(strict=True) for p in sys.argv[1:4])
    out=Path(sys.argv[4]).resolve()
    need(out!=ROOT and ROOT not in out.parents,"dedicated output outside source")
    out.mkdir()
    prefs=out/"unused-preferences"
    prefs.mkdir()
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("DOTNET_", "COREHOST_", "CORECLR_", "COMPLUS_", "COR_", "NUGET_", "WAYLAND_", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME"))}
    dotnet=Path(shutil.which("dotnet")).resolve(strict=True)
    env.update(DOTNET_CLI_HOME=str(out/"home"),NUGET_PACKAGES=str(out/"packages"),XDG_CONFIG_HOME=str(prefs),
               DOTNET_CLI_TELEMETRY_OPTOUT="1",DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true",
               MSBuildEnableWorkloadResolver="false",DOTNET_NOLOGO="1",DOTNET_EnableDiagnostics="0")
    def child(args,data=b"",timeout=30):
        return subprocess.run([dotnet,*args],input=data,capture_output=True,cwd=out,env=env,timeout=timeout)
    def good(p,label):
        need(p.returncode==0 and not p.stderr,(label,p.returncode,p.stderr[:2000]))
        return p.stdout
    pair_cmd=[native,"capture-synthetic-paper-hour-owners"]
    explorer_cmd=[native,"capture-synthetic-symbol-explorer"]
    pair=good(child(pair_cmd),"actual paired native")
    tracks=good(child(explorer_cmd),"actual Explorer producer")
    need(pair==good(child(pair_cmd),"repeat native pair") and tracks==good(child(explorer_cmd),"repeat Explorer"),
         "byte-exact native reproducibility")
    h,o=pair.splitlines(keepends=True)
    need(tuple(map(sha,(h,o,tracks)))==(HOUR,OWNERS,EXPLORER) and tracks.count(b"\n")==1,
         "three original line pins")
    triple=pair+tracks
    paths=[out/f for f in ("hour.json","owners.json","explorer.json","triple.jsonl")]
    for f,data in zip(paths,(h,o,tracks,triple),strict=True):
        f.write_bytes(data)
    native_hour,native_explorer=j(h),j(tracks)
    need(native_hour["originUtc"]==native_explorer["originUtc"] and native_hour["stepMs"]==native_explorer["stepMs"]==5000
         and native_hour["durationMs"]==native_explorer["durationMs"]==3600000, "same synthetic clock, separate tracks")
    labels,accounts=account_oracle(native_hour,j(o))
    original=good(child([base,PAIR["NATIVE"]],pair),"published strategy body")
    alternate=good(child([candidate,PAIR["NATIVE"]],pair),"legacy pair route")
    need(original==alternate,"legacy pair JSONL exact")
    (out/"legacy-pair-view.jsonl").write_bytes(original)
    paper_rows=list(map(j,original.splitlines()))
    need(len(paper_rows)==721,"legacy exact cut tape")
    prod={}
    for key in KEYS:
        raw=good(child([candidate,NATIVE,key],triple),"real production "+key)
        need(raw.count(b"\n")==721 and raw.endswith(b"\n"),("repeatable row count",key))
        (out/("projection-"+key.replace(":","-")+".jsonl")).write_bytes(raw)
        prod[key]=list(map(j,raw.splitlines()))
    witnessed=PAIR["paused_stream"]
    code,std,err=witnessed([dotnet,candidate,NATIVE,KEYS[0]],triple,env,out)
    need(code==0 and not err and list(map(j,std.splitlines()))==prod[KEYS[0]],"withheld fragmented preview until physical EOF")
    code,std,err=witnessed([dotnet,candidate,GTK],triple,env,out)
    need(code==3 and not std and err.decode().strip()=="Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.",
         "ordinary display refusal only after validated triple and EOF")
    bad = dict(empty=b"",hour_changed=h.replace(b'"TEST"',b'"FAKE"',1)+o+tracks,
               owner_changed=h+o.replace(b'"TEST"',b'"FAKE"',1)+tracks,
               explorer_changed=h+o+tracks.replace(b'"AAPL"',b'"FAKE"',1),
               swapped_chart_owner=h+tracks+o,swapped_hour_owner=o+h+tracks,duplicate_owner=h+o+o,
               duplicate_hour=h+h+tracks,duplicate_explorer=tracks+o+tracks,
               missing_hour=o+tracks,missing_owner=h+tracks,missing_explorer=pair,
               missing_final_lf=triple[:-1],extra_line=triple+b"{}\n",extra_newline=triple+b"\n",
               extra_byte=triple+b" ",bom=b"\xef\xbb\xbf"+triple,crlf=h[:-1]+b"\r\n"+o+tracks,
               hour_over=b" "*(512*B)+b"\n"+o+tracks,owner_over=h+b" "*(128*B)+b"\n"+tracks,
               chart_over=pair+b" "*(1024*B)+b"\n",total_over=b"x"*(1664*B+1))
    need(all(d!=triple for d in bad.values()),"all negative payloads differ")
    rejects=[]
    for role,tail in ((NATIVE,[KEYS[0]]),(GTK,[])):
        for name,data in bad.items():
            p=child([candidate,role,*tail],data)
            need(p.returncode==1 and not p.stdout and p.stderr.startswith(b"Recorded Hour Explorer and strategy results refused:"),
                 (role,name,p.returncode,p.stderr))
            rejects.append([role,name,1])
    for role,tail in [(GTK,["external.json"]),(NATIVE,[]),(NATIVE,["stock:AAPL"]),(NATIVE,["stock:TSLA"]),
                      (NATIVE,["TEST"]),(NATIVE,[KEYS[0],"extra.json"])]:
        p=child([candidate,role,*tail],triple)
        need(p.returncode==2 and not p.stdout and not p.stderr,("wrong CLI shape",role,tail))
        rejects.append([role,tail,2])
    cmd=["--native-paper-hour-explorer-summary",paths[0],paths[2]]
    a,b=child([base,*cmd]),child([candidate,*cmd])
    need((a.returncode,a.stdout,a.stderr)==(b.returncode,b.stdout,b.stderr),"legacy Explorer mode parity")
    if os.name=="nt":
        need(a.returncode==1 and not a.stdout,"legacy Windows file gate")
    shutil.copyfile(ROOT/"global.json",out/"global.json")
    shutil.copyfile(Path(__file__).with_name("Runner.cs"),out/"Program.cs")
    (out/"Witness.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
        '<Nullable>enable</Nullable></PropertyGroup></Project>',encoding="ascii")
    (out/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
        "<auditSources><clear /></auditSources></configuration>",encoding="ascii")
    p=child(["build","Witness.csproj","-c","Release","--configfile","NuGet.Config","--warnaserror","--disable-build-servers",
             "-m:1","-p:NuGetAudit=false","-p:UseSharedCompilation=false"],timeout=90)
    (out/"witness-build.out").write_bytes(p.stdout)
    (out/"witness-build.err").write_bytes(p.stderr)
    if os.name=="nt" and p.stderr.strip()==b"An issue was encountered verifying workloads. For more information, run `dotnet workload update`.":
        p.stderr=b""
    good(p,"witness build")
    witness_file=out/"witness-views.jsonl"
    stats=j(good(child([out/"bin/Release/net10.0/Witness.dll",base,candidate,*paths,witness_file],timeout=90),"combined witness"))
    need(stats["rows"]==3605 and stats["candidate"]=="production-triple-intake" and not list(prefs.iterdir()),
         "typed witness, no settings files")
    native_tracks={t["key"]:(t["symbol"],t["quoteSha256"],t["cuts"]) for t in native_explorer["tracks"]}
    native_tracks[KEYS[0]]=("TEST",HOUR,native_hour["cuts"])
    points,gaps,checked=0,{k:0 for k in KEYS},0
    with witness_file.open("rb") as receipt, localcontext() as c:
        c.prec=50
        for cut in range(721):
            status="Complete" if cut==720 else "Playing"
            for key in KEYS:
                w=j(receipt.readline())
                symbol,track_pin,quotes=native_tracks[key]
                quote=quotes[cut]
                quote_status=quote.get("quoteStatus",quote.get("result"))
                available=quote_status=="ready"
                view=prod[key][cut]
                need((w["cut"],w["status"],w["key"])==(cut,status,key),("witness cut",key,cut))
                need(view==dict(cut=cut,status=status,key=key,instrument=symbol,quoteAvailable=available,
                                chart=w["chart"],paper=w["paper"]),("headless actual view",key,cut))
                need(view["paper"]==paper_rows[cut]["body"]+PAPER_SCOPE and view["paper"].endswith(labels[cut]+PAPER_SCOPE),
                     ("cross-symbol oracle scoreboard",key,cut))
                if available:
                    prefix="Bid" if key==KEYS[0] else "Fictional bid"
                    ask_label="Ask" if key==KEYS[0] else "ask"
                    need(f"{prefix} {quote['bid']:.2f}" in view["chart"] and f"{ask_label} {quote['ask']:.2f}" in view["chart"],
                         ("current chart bid/ask text",key,cut))
                else:
                    gaps[key]+=1
                    prefix="Quote unavailable" if key==KEYS[0] else "No quote at this cut"
                    need(f"{prefix} ({quote_status})" in view["chart"],("raw quote gap, no carried current price",key,cut))
                points+=check_plot(w["plot"],key,symbol,native_hour["quoteSha256"],track_pin,quotes,cut)
                checked+=1
        need(not receipt.read(1),"witness strict EOF")
    need(checked==3605 and all(gaps.values()),"requested chart runs and true gaps")
    proof=dict(rows=checked,checkedPlottedPoints=points,currentQuoteGaps=gaps,paperOracle=accounts,
               triple=dict(sha256=sha(triple),bytes=len(triple),parts=list(map(len,(h,o,tracks))),partSha256=list(map(sha,(h,o,tracks)))),
               nativeBothRepeated=True,physicalEofModes=2,negativeControls=rejects,typedWitness=stats,
               witnessBytes=witness_file.stat().st_size,
               witnessSha256=sha(witness_file.read_bytes()),windowAndLedgerParity=True,visualGtkAccepted=False)
    (out/"proof.json").write_text(json.dumps(proof,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(proof))


if __name__=="__main__":
    main()

