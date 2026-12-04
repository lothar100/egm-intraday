"""Independent authored-receipt and full Windows Preview verification."""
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
OLD=runpy.run_path(str(ROOT/"tests/paper_hour_explorer_strategy_results/verify.py"))
PAIR=runpy.run_path(str(ROOT/"tests/paper_hour_strategy_results/verify.py"))
FILL_ORACLE=runpy.run_path(str(Path(__file__).with_name("chart_fills.py")))["FillOracle"]
need,sha=PAIR["need"],PAIR["sha"]
KEYS=OLD["KEYS"]
NATIVE="--native-paper-hour-authored-advisory"
GTK="--gtk-paper-hour-authored-advisory"
PIN="b9350d97b69ec9dc438cf6e4e65f0168047d58edc91a605ee9e56435ffbd4ab7"
JOINED="1aa198cddfd2f327b60eda7913cc30694e1a83decc7f285ede90b352e5ef8548"
IDS=("targetFirst","stopFirst","timeout")
LABELS=("Target first","Stop first","Timeout")
SCOPE="Authored TEST outcome distribution (fictional). No model or provider call. Not market odds or a paper decision."
ORIGINAL="Authored forecast, not live Jev or the cause of a paper decision."
PRECISE={
  29: (None,[500000,500000,0],40), 38: (None,[680000,210000,110000],499),
  47: (None,[333333,333334,333333],180),
  54: ("lateReceipt",[],500), 61: ("notObservedAtAsOf",[],1001), 71: ("notObservedAtAsOf",[],None),
  108: ("identityMismatch",[],100), 124: ("invalidDistribution",[],120),
  192: ("invalidPayload",[],100), 209: ("receiptBeforeRequest",[],39)
}
NOTES={
  None:" Recorded outcome bars; fixture clocks only.",
  "notObservedAtAsOf":" No response observed by the display cut. No outcome bars.",
  "receiptBeforeRequest":" Response preceded the authored request. No outcome bars.",
  "lateReceipt":" Response reached or missed the exclusive deadline. No outcome bars.",
  "identityMismatch":" Response did not match this TEST request. No outcome bars.",
  "invalidDistribution":" Invalid authored outcome distribution. No outcome bars.",
  "invalidPayload":" Invalid authored response. No outcome bars."
}


class Pairs(tuple):
    """Preserve duplicate object properties until required-field checks."""


def integer(value):
    return int(value) if value.isascii() and value.isdigit() else value


def fields(v,keys):
    if type(v) is not Pairs:
        return None
    d={}
    for k,item in v:
        if k not in keys or k in d:
            return None
        d[k]=item
    return d if len(d)==len(keys) else None


def response(case,run,artifact):
    cap=case["capture"]
    at=None if cap is None else cap["observerReceivedAtMs"]
    if at is None or at>case["displayAtMs"]:
        return "notObservedAtAsOf",[],None
    if at<case["issuedAtMs"]:
        return "receiptBeforeRequest",[],at
    if at>=case["deadlineAtMs"]:
        return "lateReceipt",[],at
    raw=cap["rawPayload"]
    if not 1<=len(raw.encode("utf-8"))<=1024:
        return "invalidPayload",[],at
    expected=dict(kind="fictionalChoiceResponse", instrument="TEST",artifact=artifact,
                  requestId=case["requestId"],runId=run,cutIndex=case["cutIndex"],
                  rawQuoteSha256=case["rawQuoteSha256"],snapshotSha256=case["snapshotSha256"])
    try:
        obj=fields(json.loads(raw,object_pairs_hook=Pairs,parse_int=integer,parse_float=lambda s:s,parse_constant=lambda s:s),
                   {*expected,"schemaVersion","distributionPpm"})
    except json.JSONDecodeError:
        return "invalidPayload",[],at
    if obj is None or type(obj["schemaVersion"]) is not int or obj["schemaVersion"]!=1 or type(obj["cutIndex"]) is not int or obj["kind"]!=expected["kind"]:
        return "invalidPayload",[],at
    if any(obj[k]!=t for k,t in expected.items()):
        return "identityMismatch",[],at
    parts=fields(obj["distributionPpm"],IDS)
    if parts is None or any(type(v) is not int or not 0<=v<=1000000 for v in parts.values()) or sum(parts.values())!=1000000:
        return "invalidDistribution",[],at
    return None,[parts[k] for k in IDS],at


def oracle(h,o,e,body):
    run=h["quoteSha256"]
    need(h["syntheticOnly"] and o["syntheticOnly"] and e["syntheticOnly"] and not h["forecastInfluencedPaper"]
         and not o["forecastInfluencedPaper"],"native provenance")
    header=dict(schemaVersion=1,kind="sealedTestHourAuthoredAdvisory",syntheticOnly=True,tradingAuthority=False,
                instrument="TEST",recipe="test-hour-authored-advisory-r1",responseArtifact="fictional-local-choice-r1",
                hourReceiptSha256=PAIR["HOUR"],ownerReceiptSha256=PAIR["OWNERS"],explorerReceiptSha256=OLD["EXPLORER"],
                originUtc=h["originUtc"],runId=run,ownerRunId=o["runId"],stepMs=5000,durationMs=3600000,
                outcomeIds=list(IDS))
    need({k:v for k,v in body.items() if k!="cases"}==header,"exact type/header/provenance shape")
    need(h["originUtc"]==o["originUtc"]==e["originUtc"]=="2026-01-05T14:30:00Z"
         and h["stepMs"]==o["stepMs"]==e["stepMs"]==5000 and o["legacyHourSha256"]==PAIR["HOUR"],"Three clocks")
    need([v["cutIndex"] for v in body["cases"]]==list(PRECISE),"ten exact authored cases")
    expected={}
    for case in body["cases"]:
        i=case["cutIndex"]
        cut=h["cuts"][i]
        t=5000*i
        quote=cut["rawQuoteSha256"]
        req=f"test-hour-choice-{i:03d}"
        snap=sha(("\n".join(("egm:test-hour-advisory-snapshot:r1",run,str(i),quote,str(t),req))+"\n").encode("ascii"))
        lineage=dict(cutIndex=i,rawQuoteSha256=quote,requestId=req,snapshotSha256=snap,sourceAvailableAtMs=t,
                     issuedAtMs=t+40,deadlineAtMs=t+500,displayAtMs=t+1000)
        need({k:v for k,v in case.items() if k!="capture"}==lineage and cut["index"]==i and cut["instrument"]=="TEST"
             and cut["quoteStatus"]=="ready" and not cut["complete"] and o["cuts"][i][:3]==[i,quote,0],"exact native join")
        why,weights,visible=response(case,run,body["responseArtifact"])
        ctl=PRECISE[i]
        actual_offset=None if case["capture"] is None else case["capture"]["observerReceivedAtMs"]-t
        need((why,weights,actual_offset)==ctl,("independently reproduced case control",i))
        state="valid" if why is None else "not-observed" if visible is None else \
            "not-validated" if why in ("receiptBeforeRequest","lateReceipt") else "invalid"
        rows=[]
        for j,n in enumerate(weights):
            percent=Decimal(n)/10000
            text=f"{percent:.4f}".rstrip("0").rstrip(".")+"%"
            rows.append(dict(id=IDS[j],label=LABELS[j],probabilityPpm=n,percent=percent,barText=text,
                             barFraction=Decimal(n)/1000000))
        expected[i]=(dict(evidenceStatus="eligibleSyntheticEvidence" if why is None else "abstain",
            distributionState=state,abstainReason=why,sourceAvailableTick=t,requestTick=t+40,deadlineTick=t+500,
            asOfTick=t+1000,observerReceivedTick=visible,latencyTicks=None,sourceAgeTicks=None,rows=rows),SCOPE+NOTES[why])
    return expected


def replace_line(text,mark):
    start=text.index(mark)
    need(text.count(mark)==1,"one advisory line")
    end=text.find("\n",start)
    return text[:start]+"<forecast section>"+("" if end<0 else text[end:])


def main():
    need(len(sys.argv)==6,"NATIVE_DLL PRE_ADVISORY_DLL CANDIDATE_PREVIEW_DLL FRESH_OUTPUT_DIR PRIOR_AUTHORED_DLL")
    native,base,candidate=(Path(p).resolve(strict=True) for p in sys.argv[1:4])
    prior_authored=Path(sys.argv[5]).resolve(strict=True)
    out=Path(sys.argv[4]).resolve()
    need(out!=ROOT and ROOT not in out.parents,"evidence outside source")
    out.mkdir()
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("DOTNET_","COREHOST_","CORECLR_","COMPLUS_","COR_","NUGET_","WAYLAND_","XDG_RUNTIME_DIR"))}
    dotnet=Path(shutil.which("dotnet")).resolve(strict=True)
    env.update(DOTNET_CLI_HOME=str(out/"home"),DOTNET_CLI_TELEMETRY_OPTOUT="1",
        DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true",DOTNET_EnableDiagnostics="0",
        MSBuildEnableWorkloadResolver="false",DOTNET_NOLOGO="1",NUGET_PACKAGES=str(out/"packages"))
    def child(args,data=b"",limit=50):
        return subprocess.run([dotnet,*args],input=data,cwd=out,env=env,capture_output=True,timeout=limit)
    def valid(p,label):
        need(p.returncode==0 and not p.stderr,(label,p.returncode,p.stderr[:1000]))
        return p.stdout
    def save(n,data): (out/n).write_bytes(data)
    def rows(b):
        need(b.endswith(b"\n") and b.count(b"\n")==721,"strict cut roster")
        return [json.loads(raw,parse_float=Decimal) for raw in b.splitlines()]
    native_pair=[native,"capture-synthetic-paper-hour-owners"]
    native_chart=[native,"capture-synthetic-symbol-explorer"]
    pair=valid(child(native_pair),"native original pair")
    third=valid(child(native_chart),"native original Explorer")
    need(pair==valid(child(native_pair),"repeated original pair") and third==valid(child(native_chart),"repeat Explorer"),"native same bytes")
    first,second=pair.splitlines(keepends=True)
    fourth=(ROOT/"fixtures/test-hour-authored-advisory-r1.jsonl").read_bytes()
    need([sha(b) for b in (first,second,third,fourth)]==[PAIR["HOUR"],PAIR["OWNERS"],OLD["EXPLORER"],PIN]
         and len(fourth)==9124 and fourth.count(b"\n")==1 and fourth.endswith(b"\n"),"exact four LF records")
    triple=pair+third
    whole=triple+fourth
    need(len(whole)==691357 and sha(whole)==JOINED,"joined fourth fixture pin")
    for n,b in zip(("hour.json","owners.json","explorer.json","fourth.jsonl","triple.jsonl","four-lines.jsonl"),
                   (first,second,third,fourth,triple,whole),strict=True):save(n,b)
    h,o,e=map(json.loads,(first,second,third))
    expected=oracle(h,o,e,json.loads(fourth))
    overlay=FILL_ORACLE(json.loads(first,parse_float=Decimal),json.loads(second,parse_float=Decimal),PAIR["PLAN"],need)
    counts=Counter()
    output={}
    baselinecmd=OLD["NATIVE"]
    native_note=[NATIVE,KEYS[0]]
    marker=b"Recorded TEST authored advisory refused:"
    for key in KEYS:
        prev=valid(child([base,baselinecmd,key,"--decision-timeline"],triple),"old combined timeline")
        current=valid(child([candidate,baselinecmd,key,"--decision-timeline"],triple),"legacy path still exact")
        need(prev==current,("old fixture and forecast output preserved",key))
        prod=valid(child([candidate,NATIVE,key],whole),("authored entry",key))
        prior=valid(child([prior_authored,NATIVE,key],whole),("published prior authored profile",key))
        if key!=KEYS[0]:
            need(prod==prior,("companion output remains entirely byte-identical",key))
        fname=key.replace(":","-")
        save(f"prior-authored-{fname}.jsonl",prior)
        save(f"actual-{fname}.jsonl",prod)
        save(f"baseline-{fname}.jsonl",prev)
        output[key]=dict(actualBytes=len(prod),actualSha256=sha(prod),legacyBytes=len(prev),legacySha256=sha(prev),
            priorAuthoredBytes=len(prior),priorAuthoredSha256=sha(prior))
        for i,(before,now,old_authored) in enumerate(zip(rows(prev),rows(prod),rows(prior),strict=True)):
            marks=now.pop("markers",None)
            overlay.check(i,key,old_authored["chart"],now["chart"],marks)
            need(before["chart"]==old_authored["chart"],("original chart scope",i,key))
            now["chart"]=old_authored["chart"]
            need(now==old_authored,("no prior authored field changed outside approved overlay",i,key))
            f=now.pop("forecast"); rule=now.pop("nativeRule")
            a,b=before.pop("detail"),now.pop("detail")
            need(before==now and now["cut"]==i and now["key"]==key,"identical chart/Paper/clock and selection")
            typed_cap=h["cuts"][i]["actions"][0]["cap"] if h["cuts"][i]["actions"] else None
            if typed_cap is None:
                need(rule is None,"no fake rule evaluation")
            else:
                need(rule["percent"]==(100 if typed_cap["passed"] else 0)
                     and rule["disposition"]==("Pass" if typed_cap["passed"] else "Block"),"native binary rule unchanged")
            if i in expected:
                forecast,note=expected[i]
                need(f==forecast,("typed advisory shape, timing and outcomes",i,key,f))
                counts[f["abstainReason"] or "eligible"]+=1
            else:
                cut=h["cuts"][i]
                desc=(" No current advisory; the recording ended." if cut["complete"] else
                      " No authored advisory at this unavailable TEST quote." if cut["quoteStatus"]!="ready" else
                      " No authored advisory request at this cut.")
                note=SCOPE+desc
                need(f is None,"no legacy carry or inactive bars")
                counts["noRequest"]+=1
            for field in ("summary","technicalBody"):
                need(note in b[field] and replace_line(a[field],ORIGINAL)==replace_line(b[field],SCOPE),
                     ("no unintended Detail or timeline change",i,key,field))
            if i==61:
                need("306001" not in b["technicalBody"] and "Accepted simulated buy 1 at 100.14" in b["technicalBody"],
                     "invisible future independent of actual fill")
            if i==38:
                need([x["barText"] for x in f["rows"]]==["68%","21%","11%"] and "Blocked (working order)" in b["technicalBody"]
                     and "Unit cap: Not evaluated" in b["technicalBody"],"bars are not the native rule")
        if key==KEYS[0]:
            code,std,err=PAIR["paused_stream"]([dotnet,candidate,*native_note],whole,env,out)
            need((code,std,err)==(0,prod,b""),"actual native role holds valid bytes before physical EOF")
    code,std,err=PAIR["paused_stream"]([dotnet,candidate,GTK],whole,env,out)
    need(code==3 and not std and b"no GTK initialization was attempted." in err,"normal GTK refusal after four-line EOF")
    negatives=dict(no_input=b"",three_only=triple,missing_lt=whole[:-1],extra_lf=whole+b"\n",extra_bytes=whole+b"x",
        extra_record=whole+b"{}\n",swapped=pair+fourth+third,duplicated=pair+third+third,
        wrong_fourth=triple+fourth.replace(b"680000",b"680001",1),
        wrong_hour=first.replace(b'"TEST"',b'"FAIL"',1)+second+third+fourth,
        wrong_owner=first+second.replace(b'"TEST"',b'"FAIL"',1)+third+fourth,
        wrong_explorer=pair+third.replace(b'"AAPL"',b'"FAIL"',1)+fourth,
        bad_flag=triple+fourth.replace(b'"tradingAuthority":false',b'"tradingAuthority":true',1),
        fourth_overflow=triple+b"x"*(32*1024)+b"\n", aggregate=b"x"*(1696*1024+1),
        bom=b"\xef\xbb\xbf"+whole,crlf=triple+fourth[:-1]+b"\r\n")
    neg=[]
    for role,tail in ((NATIVE,[KEYS[0]]),(GTK,[])):
        for name,b in negatives.items():
            need(b!=whole,("bad control must differ",name))
            p=child([candidate,role,*tail],b)
            need(p.returncode==1 and not p.stdout and p.stderr.startswith(marker),(role,name,p.returncode,p.stderr[:200]))
            neg.append([role,name,1])
    for args in ([NATIVE],[NATIVE,"stock:AAPL"],[NATIVE,"stock:TSLA"],[NATIVE,KEYS[0],"--decision-timeline"],
                 [GTK,"--decision-timeline"],[GTK,"some-path"]):
        p=child([candidate,*args],whole)
        need((p.returncode,p.stdout,p.stderr)==(2,b"",b""),("exact CLI shapes",args))
        neg.append([*args,2])
    old_bad=child([candidate,baselinecmd,KEYS[0]],whole)
    need(old_bad.returncode==1 and not old_bad.stdout,"old route refuses fourth evidence instead of silently widening")
    shutil.copyfile(ROOT/"global.json",out/"global.json")
    shutil.copyfile(Path(__file__).with_name("Runner.cs"),out/"Program.cs")
    (out/"Witness.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
        '<Nullable>enable</Nullable></PropertyGroup></Project>',encoding="ascii")
    (out/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
        "<auditSources><clear /></auditSources></configuration>",encoding="ascii")
    p=child(["build","Witness.csproj","-c","Release","--configfile","NuGet.Config","--warnaserror","--disable-build-servers",
        "-m:1","-p:NuGetAudit=false","-p:UseSharedCompilation=false"],limit=90)
    save("witness-build.out",p.stdout);save("witness-build.err",p.stderr)
    if os.name=="nt" and p.stderr.strip()==b"An issue was encountered verifying workloads. For more information, run `dotnet workload update`.":
        p.stderr=b""
    valid(p,"exact witness build")
    evidence=json.loads(valid(child([out/"bin/Release/net10.0/Witness.dll",base,candidate,out/"triple.jsonl",out/"four-lines.jsonl"],
                                    limit=100),"whole-plan and core witness"))
    need(evidence["comparisons"]==3605 and evidence["forecasts"]==15 and evidence["invisibleBodyDecodes"]==0 and
         evidence["pauseSymbolInvariant"] and evidence["restartNoLookahead"] and
         evidence["withheldWithoutFallback"]==35 and evidence["eligibleIndependentVectors"]==15 and
         evidence["rendererMarkAppearances"]==660 and evidence["actualPayloadPauseSwitchBack"] and
         evidence["restartClearsFutureMarks"] and evidence["rejectsRevalidateDecoratedPlot"],"managed witness acceptance")
    need(counts["eligible"]==15 and sum(counts.values())==3605,"all cuts and keys")
    proof=dict(rows=3605,outputs=output,dispositions=counts,chartOverlay=overlay.receipt(),
               fourthPin=PIN,joinedPin=JOINED,joinedBytes=len(whole),mutations=neg,
               fixtureProducerRepeated=True,physicalEofModes=2,managedWitness=evidence,visualGtkAccepted=False,liveProviderAccess=False)
    save("proof.json",(json.dumps(proof,indent=2)+"\n").encode("ascii"))
    print(json.dumps(proof))


if __name__=="__main__":
    main()

