"""Verify the real unactivated route and the model used by the existing GTK controls."""
from collections import Counter
from decimal import Decimal
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
PAIR=runpy.run_path(str(ROOT/"tests/paper_hour_strategy_results/verify.py"))
ADVISORY=runpy.run_path(str(ROOT/"tests/paper_hour_authored_advisory/verify.py"))
need,sha=PAIR["need"],PAIR["sha"]
NATIVE,GTK,KEYS=ADVISORY["NATIVE"],ADVISORY["GTK"],ADVISORY["KEYS"]
CONTROLS=[
    ("F01",47,"F01","Playing"),
    ("F02Pending",61,"F02","Playing"),
    ("F02Confirmed",71,"F02","Playing"),
    ("F02DifferentLiveOrder",89,"F02","Playing"),
    ("F02EarlierHistory",100,"F02","Playing"),
    ("F04OnStaleCut",175,"F04","Playing"),
]
NAMES=("Momentum Watch","Range Guard")
EXPECTED_FAILURES=[
    "future prior-run frame","old inspect after same-cut refresh","replayed clear after already clear",
    "older visible F01 instead of the displayed latest F02","future F11 key on current handle",
    "wrong owner on current handle","wrong owner run on current handle","foreign same-cut session handle",
    "cannot replace the active inspection before refresh","typed clear must name exact active F02 key",
    "closed Chart handle after same-cut reopened projection","superseded exact clear handle",
    "expired fill clear ticket","old TEST operation after companion switch","restart invalidates previous ticket",
]


def static_lifecycle():
    source=(ROOT/"src/Egm.Omarchy.Preview/GtkDesktop.cs").read_text(encoding="utf-8")
    callback=source[source.index("        void AddFillInspector("):source.index("        void AddSymbolControls(")]
    for word in ('gtk_widget_set_no_show_all(button,1)',
        'Bind(owner,button,"clicked"', 'windows.TryGetValue("explorer",out var live)',
        'ReferenceEquals(live,owner)', 'owner.FillInspectorRequest is not { } request',
        'session.ApplyFillInspection(request)', 'PaintPlan(session.View(hourPlay,symbols).InitialWindows);',
        'if (!request.Clear) Open("detail");'):
        need(word in callback,("production slot and callback gate",word))
    need(callback.index("ReferenceEquals(live,owner)")<callback.index("session.ApplyFillInspection")<
         callback.index("PaintPlan(session.View")<callback.index('Open("detail")'),
         "validated exact-slot selection precedes repaint and Detail presentation")
    need("HourControl" not in callback and "gtk_main" not in callback,"inspector does not control clock or event loop")
    reopen=source[source.index("        void OpenFromMenu("):source.index("        void Open(string role)")]
    need('role=="explorer" && hour is { HasFillInspector:true } && !windows.ContainsKey(role)' in reopen
         and reopen.index("PaintPlan(hour.View(hourPlay,symbols).InitialWindows);")<reopen.index("Open(role);")
         and "onlyExplorer" not in reopen,"missing same-cut Chart rebuilds all roles before constructing new slot")
    need("onlyExplorer:!session.HasFillInspector" in source,"only adorned symbol action also clears Detail")
    need("if (hour is { HasFillInspector:true } session) AddFillInspector(slot,box,session);" in source,
         "new widget only exact authored scope")
    painter=source[source.index("        void PaintFillInspector("):source.index("        void AddFillInspector(")]
    need("slot.FillInspectorRequest=request;" in painter and "if (request is null) gtk_widget_hide" in painter,
         "no request left on hidden control")
    destroy=source[source.index('            Bind(slot, window, "destroy"'):]
    need("slot.FillInspectorRequest=null;" in destroy and "(slot.FillInspectorButton==0 || ReferenceEquals(current,slot))" in destroy,
         "closed Chart slot clears request and cannot remove a replacement")
    payload=(ROOT/"src/Egm.Omarchy.Preview/NativePresentation.cs").read_text(encoding="utf-8")
    need("[JsonIgnore] internal PaperHourMode.FillInspectionRequest? FillInspection" in payload,"ticket never serialized")
    return ["same live slot before operation","latest slot request","no clear-present","paint before open",
            "fresh same-cut Chart reopen all roles","symbol changes clear Detail for authored scope only",
            "hidden and destroyed slots clear requests","never serialize request"]


def expected_inspections(hour,owners,baseline,checks):
    order_plan={p[0]-1:p for p in PAIR["PLAN"]}
    q=hour["cuts"]
    accepted=[]
    fills={}
    for i,cut in enumerate(q):
        for action in cut["actions"]:
            line,owner,kind,aid,oid,side,size=order_plan[i]
            need((line,i,kind,aid,oid)==(i+1,i,action["type"],action["id"],action["orderId"]),
                 "same declared owner/action identity")
            wire=owners["actions"][action["index"]-1]
            need((wire["id"],wire["owner"],wire["cut"])==(aid,("momentum","range")[owner],i),"pinned owner join")
            if action["outcome"]!="accepted":
                continue
            accepted.append((i,owner,action))
            if action["fill"] is not None:
                fills[aid]=(i,owner,action)
    step_text=dict(submit="order opened",requestCancel="cancellation requested",confirmCancel="cancellation confirmed",
                   fill="simulated fill accepted")

    def working(w):
        if w is None:
            return "none"
        return f"{w['orderId']}, {w['side']}, {w['outstanding']} remaining"+(" (cancel pending)" if w["cancelPending"] else "")

    need(len(checks)==len(CONTROLS) and len(fills)==11,"managed and native control cases")
    for got,(case,i,fillid,status) in zip(checks,CONTROLS,strict=True):
        fcut,owner,act=fills[fillid]
        f=act["fill"]
        side=f["side"]
        quote_name="Ask" if side=="buy" else "Bid"
        need(f["price"]==q[fcut][quote_name.lower()] and max(0,i-59)<=fcut<=i,"own ready-cut execution side")
        active=q[i]["working"]
        own=active if active and active["orderId"]==act["orderId"] else None
        history=[(n,a) for n,x,a in accepted if x==owner and a["orderId"]==act["orderId"] and n<=i]
        if own is not None:
            state="cancel pending" if own["cancelPending"] else "working"
        else:
            state={"confirmCancel":"canceled","fill":"filled"}[history[-1][1]["type"]]
        desc=f"\n\nInspecting recorded fill {fillid} ({NAMES[owner]})."
        body=desc+f"\nHistorical simulated {side} {f['units']} at {quote_name} {f['price']:.2f} (synthetic quote units), cut {fcut}."
        body+=f"\nSelected order {act['orderId']} through displayed cut {i}: {state}."
        body+=f"\nSelected order working: {working(own)}.\nDisplayed book working (may be a different order): {working(active)}."
        body+="\nSelected order history through this cut:\n"+"\n".join(
            f"Cut {n} {a['id']}: {step_text[a['type']]}"+(" (before the visible chart window)" if n<max(0,i-59) else "")
            for n,a in history)
        ref=baseline[i]["detail"]
        need(got==dict(kind=case,cut=i,symbol="paper:test",status=status,summary=ref["summary"]+desc,
                       body=ref["technicalBody"]+body),("exact same-cut independent inspection and original Detail parity",case))
        if case=="F02Pending":
            need(active and active["cancelPending"] and active["outstanding"]==1 and not any(a["id"]=="C01" for _,a in history),
                 "no future confirmation")
        if case=="F02DifferentLiveOrder":
            need(active and active["orderId"]=="S01" and own is None,"keep selected order distinct from current book")
        if case=="F04OnStaleCut":
            need(q[i]["quoteStatus"]=="staleQuote" and q[fcut]["quoteStatus"]=="ready","earlier Ready fill is not current quote")
    return len(checks)


def main():
    need(len(sys.argv)==5,"NATIVE_DLL BASE_FILL_PREVIEW_DLL CANDIDATE_PREVIEW_DLL FRESH_OUTPUT_DIR")
    native,baseline,candidate=(Path(v).resolve(strict=True) for v in sys.argv[1:4])
    out=Path(sys.argv[4]).resolve()
    need(out!=ROOT and ROOT not in out.parents,"test outputs must be outside source")
    out.mkdir()
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("DOTNET_","COREHOST_","CORECLR_","COMPLUS_","COR_","NUGET_","WAYLAND_","XDG_RUNTIME_DIR"))}
    dotnet=Path(shutil.which("dotnet")).resolve(strict=True)
    env.update(DOTNET_CLI_HOME=str(out/"home"),NUGET_PACKAGES=str(out/"packages"),DOTNET_CLI_TELEMETRY_OPTOUT="1",
        DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true",DOTNET_EnableDiagnostics="0",
        MSBuildEnableWorkloadResolver="false",DOTNET_NOLOGO="1")
    def child(args,data=b"",limit=50):
        return subprocess.run([dotnet,*args],input=data,capture_output=True,cwd=out,env=env,timeout=limit)
    def valid(p,label):
        need(p.returncode==0 and not p.stderr,(label,p.returncode,p.stderr[:1500]))
        return p.stdout
    def save(n,b): (out/n).write_bytes(b)
    pc=[native,"capture-synthetic-paper-hour-owners"]
    sc=[native,"capture-synthetic-symbol-explorer"]
    pair=valid(child(pc),"actual native pair"); chart=valid(child(sc),"actual native Explorer")
    need(pair==valid(child(pc),"repeat native pair") and chart==valid(child(sc),"repeat native Explorer"),"actual repeated exact bytes")
    h,o=pair.splitlines(keepends=True)
    fourth=(ROOT/"fixtures/test-hour-authored-advisory-r1.jsonl").read_bytes()
    triple=pair+chart; four=triple+fourth
    need([sha(x) for x in (h,o,chart,fourth)]==[PAIR["HOUR"],PAIR["OWNERS"],ADVISORY["OLD"]["EXPLORER"],ADVISORY["PIN"]]
         and sha(four)==ADVISORY["JOINED"] and four.count(b"\n")==4,"four original LF records")
    for name,b in (("hour.json",h),("owners.json",o),("explorer.json",chart),("fourth.jsonl",fourth),
                   ("triple.jsonl",triple),("four.jsonl",four)):
        save(name,b)
    receipts={}
    test=None
    for key in KEYS:
        a=valid(child([baseline,NATIVE,key],four),"published previous authored profile")
        b=valid(child([candidate,NATIVE,key],four),"new profile without interaction")
        need(a==b and a.count(b"\n")==721 and b'FillInspection' not in b and b'Inspecting recorded fill' not in b,
             "byte-identical unactivated output")
        receipts[key]=dict(bytes=len(b),sha256=sha(b))
        save("untouched-"+key.replace(":","-")+".jsonl",b)
        if key==KEYS[0]:
            test=list(map(json.loads,b.splitlines()))
    p=child([candidate,GTK],four)
    need(p.returncode==3 and not p.stdout and b"no GTK initialization was attempted" in p.stderr,"actual valid EOF still refuses GTK")
    p=child([candidate,GTK,"unexpected"],four)
    need((p.returncode,p.stdout,p.stderr)==(2,b"",b""),"no new mode or GUI flag")
    p=child([candidate,GTK],four[:-1])
    need(p.returncode==1 and not p.stdout and b"exact four fixture receipts through EOF" in p.stderr,"wrong bytes never reach GTK")
    static=static_lifecycle()
    shutil.copyfile(ROOT/"global.json",out/"global.json")
    shutil.copyfile(Path(__file__).with_name("Runner.cs"),out/"Program.cs")
    (out/"Witness.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
        '<Nullable>enable</Nullable></PropertyGroup></Project>',encoding="ascii")
    (out/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
        "<auditSources><clear /></auditSources></configuration>",encoding="ascii")
    p=child(["build","Witness.csproj","-c","Release","--configfile","NuGet.Config","--warnaserror","--disable-build-servers",
        "-m:1","-p:NuGetAudit=false","-p:UseSharedCompilation=false"],limit=90)
    save("witness-build.out",p.stdout); save("witness-build.err",p.stderr)
    if os.name=="nt" and p.stderr.strip()==b"An issue was encountered verifying workloads. For more information, run `dotnet workload update`.":
        p.stderr=b""
    valid(p,"typed managed witness build")
    evidence=valid(child([out/"bin/Release/net10.0/Witness.dll",baseline,candidate,out/"triple.jsonl",out/"four.jsonl"],
                         limit=100),"managed acceptance of exact selection")
    save("managed-output.json",evidence)
    lit=json.loads(evidence)
    need(lit["comparisons"]==3605 and lit["marks"]==660 and lit["selectedWholePlans"]==6 and lit["refused"]==EXPECTED_FAILURES,"complete managed cases")
    h,o=(json.loads(x,parse_float=Decimal) for x in (h,o))
    independent=expected_inspections(h,o,test,lit["proofs"])
    # Compute visible-fill spans directly instead of correlating against an emitted pull request.
    fill_cuts=[cut["index"] for cut in h["cuts"] if any(a["fill"] is not None for a in cut["actions"])]
    enabled=sum(any(n<=cut<=n+59 for n in fill_cuts) for cut in range(721))
    need(lit["tickets"]==enabled,"only visible native fills get a TEST ticket")
    proof=dict(unactivated=receipts,managedViews=3605,markedAppearances=660,inspectableTESTCuts=enabled,
               independentInspections=independent,activeWholePlanComparisons=lit["selectedWholePlans"],refusals=lit["refused"],managedControls=lit["passed"],
               staticRendererLifecycle=static,rawFourSha256=sha(four),visualGtkAccepted=False)
    save("proof.json",(json.dumps(proof,indent=2)+"\n").encode("ascii"))
    print(json.dumps(proof))


if __name__=="__main__":
    main()

