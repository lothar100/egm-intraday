"""Independent fixed-stage oracle and actual production argv/EOF checks."""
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
ACCOUNT=runpy.run_path(str(ROOT/"tests/paper_hour_strategy_results/verify.py"))
EXPLORER=runpy.run_path(str(ROOT/"tests/paper_hour_explorer_strategy_results/verify.py"))
NATIVE,GTK,KEYS=EXPLORER["NATIVE"],EXPLORER["GTK"],EXPLORER["KEYS"]
need,sha=ACCOUNT["need"],ACCOUNT["sha"]
MARKER="\n\nRecorded TEST decision\n"
FLAG="--decision-timeline"
TAGS=("Quote: ","Admission: ","Unit cap: ","Order action: ","Fill: ")
FILL_WORDS={
    "submit":"Working order opened",
    "requestCancel":"Cancel requested (still working)",
    "confirmCancel":"Cancel confirmed (remaining leaves released)",
    "fill":"Accepted fill recorded",
}
VETO={
    "quoteNotReady":"Not reached (quote not ready)",
    "workingOrderExists":"Blocked (working order)",
    "potentialUnitCap":"Blocked (unit cap)",
}
OWNERS=("Momentum Watch","Range Guard")
STAGE_EXACT_CONTROLS={
    11:("Quote: Ready","Admission: Blocked (unit cap)","Unit cap: 0% Block","Order action: Refused","Fill: No fill","action A01"),
    29:("Admission: Accepted","Unit cap: 100% Pass","Order action: Working order opened","Fill: No fill","action A02"),
    38:("Admission: Blocked (working order)","Unit cap: Not evaluated","Fill: No fill","action A03"),
    54:("Admission: Not a new submission","Order action: Cancel requested (still working)","Fill: No fill","action A04"),
    61:("Admission: Not a new submission","Order action: Accepted fill recorded","Fill: Accepted simulated buy 1 at 100.14","action F02"),
    62:("Admission: No attempt","Fill: No fill"),
    71:("Order action: Cancel confirmed (remaining leaves released)","Fill: No fill","action C01"),
    175:("Quote: Unavailable (staleQuote)","Admission: Not reached (quote not ready)","Unit cap: Not evaluated","action A06"),
    229:("Admission: Blocked (unit cap)","Unit cap: 0% Block","Fill: No fill","action A08"),
    364:("Quote: Unavailable (marketHalted)","Admission: Not reached (quote not ready)","action A12"),
    450:("Quote: Unavailable (staleQuote)","Admission: No attempt","Fill: No fill"),
    720:("Admission: No attempt","Unit cap: Not evaluated","Order action: No action","Fill: No fill"),
}


def oracle(hour, owner):
    # First reuse the independent integer-cent/action ownership oracle. The
    # decision rendering below is computed from raw native facts, not any
    # display label or copied scoreboard. The action owner is predeclared.
    _, economics=ACCOUNT["oracle"](hour,owner)
    plan_rows=ACCOUNT["PLAN"]
    from_plan={line:(index,plan_owner,action_type,ident,order,side,qty)
               for index,(line,plan_owner,action_type,ident,order,side,qty) in enumerate(plan_rows,1)}
    need(len(from_plan)==len(plan_rows)==34,"authored physical action membership")
    tally=Counter()
    labels=[]
    for i,c in enumerate(hour["cuts"]):
        need(i==c["index"] and i*5000==c["elapsedMs"] and c["complete"]==(i==720),"raw cut identity")
        state=c["quoteStatus"]
        need(state in {"ready","sequenceGap","staleQuote","marketHalted"},"raw quote state")
        quote="Ready" if state=="ready" else f"Unavailable ({state})"
        attrs=""
        if not c["actions"]:
            need((i+1) not in from_plan,"must not hide a declared attempt")
            admission,cap,order,fill="No attempt","Not evaluated","No action","No fill"
            tally["idle"]+=1
        else:
            need(len(c["actions"])==1,"one recorded action at this cut")
            a=c["actions"][0]
            index,declared_owner,kind,ident,orderid,side,qty=from_plan[i+1]
            need(tuple(a[x] for x in ("index","type","id","orderId","side","units"))==(index,kind,ident,orderid,side,qty),
                 ("authored owner binding",i))
            attrs=f"\nEvidence: {OWNERS[declared_owner]} | action {ident} | order {orderid}"
            tally["attempts"]+=1
            f=a["fill"]
            if a["outcome"]=="rejected":
                need(a["reason"] in VETO and kind=="submit" and f is None,("no accepted fill on refused action",i))
                admission,order=VETO[a["reason"]],"Refused"
                tally["refused"]+=1
                need((state!="ready")== (a["reason"]=="quoteNotReady"),("quote blocks exactly before admission",i))
            else:
                need(a["outcome"]=="accepted" and a["reason"] is None and state=="ready","native accepted action")
                admission="Accepted" if kind=="submit" else "Not a new submission"
                order=FILL_WORDS[kind]
                need((f is not None)==(kind=="fill"),("typed fill, not status inference",i))
                tally["accepted"]+=1
            if a["cap"] is None:
                cap="Not evaluated"
            else:
                ok=a["cap"]["passed"]
                need(type(ok) is bool and kind=="submit" and state=="ready" and side=="buy","typed cap only")
                cap="100% Pass" if ok else "0% Block"
                need((a["reason"]=="potentialUnitCap")== (not ok),("native typed cap blocker",i))
            fill="No fill"
            if f is not None:
                native_side=f["side"]
                need(f["id"]==ident and f["orderId"]==orderid and f["units"]==qty and native_side in {"buy","sell"}
                     and f["price"]==c["ask" if native_side=="buy" else "bid"],("same-cut accepted fill price",i))
                fill=f"Accepted simulated {native_side} {qty} at {f['price']:.2f} (synthetic quote units)"
                tally["fills"]+=1
        tally[cap]+=1
        text=(f"{MARKER}Quote: {quote} → Admission: {admission} → Unit cap: {cap}\n"
              f"Order action: {order} → Fill: {fill}"+attrs)
        labels.append(text)
    need(tally["attempts"]==34 and tally["fills"]==11 and tally["refused"]==5 and tally["idle"]==687,
         ("native action totals",tally))
    need(all(tally[cap] for cap in ("0% Block","100% Pass","Not evaluated")),"null cap not conflated with numeric")
    for i,tokens in STAGE_EXACT_CONTROLS.items():
        need(all(x in labels[i] for x in tokens),("explicit control",i,labels[i]))
    for i in (0,62,450,720):
        need("\nEvidence:" not in labels[i],("owner/action not carried",i))
    return labels,dict(tally=tally,ownerFIFO=economics,controls={str(i):labels[i] for i in STAGE_EXACT_CONTROLS})


def main():
    need(len(sys.argv)==5,"NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL NEW_OUTPUT_DIR")
    native,base,candidate=(Path(p).resolve(strict=True) for p in sys.argv[1:4])
    out=Path(sys.argv[4]).resolve()
    need(out!=ROOT and ROOT not in out.parents,"evidence outside source")
    out.mkdir()
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("DOTNET_","COREHOST_","CORECLR_","COMPLUS_","COR_","NUGET_","WAYLAND_","XDG_RUNTIME_DIR"))}
    dotnet=Path(shutil.which("dotnet")).resolve(strict=True)
    env.update(DOTNET_CLI_HOME=str(out/"home"),DOTNET_CLI_TELEMETRY_OPTOUT="1",
               DOTNET_EnableDiagnostics="0",MSBuildEnableWorkloadResolver="false",DOTNET_NOLOGO="1")
    def child(args,data=b""):
        return subprocess.run([dotnet,*args],input=data,cwd=out,env=env,capture_output=True,timeout=35)
    def valid(p,label):
        need(p.returncode==0 and not p.stderr,(label,p.returncode,p.stderr[:1000]))
        return p.stdout
    def write(name,b):
        (out/name).write_bytes(b)
    def read_lines(b):
        need(b.endswith(b"\n") and b.count(b"\n")==721,"full strict output")
        return list(map(json.loads,b.splitlines()))
    pc=[native,"capture-synthetic-paper-hour-owners"]
    ec=[native,"capture-synthetic-symbol-explorer"]
    p1=valid(child(pc),"native pair")
    e1=valid(child(ec),"native Explorer")
    need(p1==valid(child(pc),"repeat owner native") and e1==valid(child(ec),"repeat Explorer native"),"native repeat exact")
    h,o=p1.splitlines(keepends=True)
    need([sha(x) for x in (h,o,e1)]==[ACCOUNT["HOUR"],ACCOUNT["OWNERS"],EXPLORER["EXPLORER"]],"original individual LF pins")
    triple=p1+e1
    need(sha(triple)=="e0721188d1c709f370a6bf64380d53ff136961678436b5e0a3b329ddb986cf71","original triple")
    write("native-hour.json",h);write("native-owners.json",o);write("native-explorer.json",e1)
    labels,proof=oracle(json.loads(h,parse_float=Decimal),json.loads(o,parse_float=Decimal))
    checks,archive=0,{}
    for key in KEYS:
        old=valid(child([base,NATIVE,key],triple),"baseline unsuffixed "+key)
        plain=valid(child([candidate,NATIVE,key],triple),"candidate unsuffixed "+key)
        need(old==plain,("existing native JSONL byte equality",key))
        audit=valid(child([candidate,NATIVE,key,FLAG],triple),"actual timeline audit "+key)
        orig,rows=read_lines(old),read_lines(audit)
        for i,(before,now) in enumerate(zip(orig,rows,strict=True)):
            detail=now.pop("detail")
            need(before==now and now["cut"]==i and now["status"]==("Complete" if i==720 else "Playing")
                 and now["key"]==key,("only intended audit field and aligned cut",key,i))
            for prop in ("summary","technicalBody"):
                body=detail[prop]
                need(body.count(MARKER)==1 and body[body.index(MARKER):]==labels[i],("exact independent stages",key,i,prop,body))
                need("Authored forecast, not live Jev or the cause of a paper decision." in body[:body.index(MARKER)],
                     ("forecast explanation remains separate",key,i,prop))
                term_positions=[labels[i].index(tag) for tag in TAGS]
                need(term_positions==sorted(term_positions),"fixed stage order")
            need(f"Cut: {i+1}/721" in detail["technicalBody"],("actual Detail lineage",key,i))
            if i==61:
                need("cancellation pending" in detail["technicalBody"],"fill does not erase pending cancellation")
            checks+=1
        filekey=key.replace(":","-")
        write("audit-"+filekey+".jsonl",audit)
        archive[key]=dict(auditBytes=len(audit),auditSha256=sha(audit),legacyBytes=len(old),legacySha256=sha(old))
        if key==KEYS[0]:
            code,std,err=ACCOUNT["paused_stream"]([dotnet,candidate,NATIVE,key,FLAG],triple,env,out)
            need((code,std,err)==(0,audit,b""),"optional audit waits for physical EOF")
    code,std,err=ACCOUNT["paused_stream"]([dotnet,candidate,GTK],triple,env,out)
    need(code==3 and not std and "no GTK initialization was attempted." in err.decode(),"normal GTK refusal after verified EOF")
    neg=[]
    for tail in ((FLAG,), (KEYS[0],"--Decision-timeline"), (KEYS[0],FLAG,"extra"), ("stock:TSLA",FLAG),
                 ("STOCK:AAPL",FLAG),(FLAG,KEYS[0])):
        p=child([candidate,NATIVE,*tail],triple)
        need((p.returncode,p.stdout,p.stderr)==(2,b"",b""),("invalid audit shape",tail))
        neg.append(list(tail))
    p=child([candidate,GTK,FLAG],triple)
    need((p.returncode,p.stdout,p.stderr)==(2,b"",b""),"GTK never accepts audit flag")
    neg.append(["gtk",FLAG])
    bad=[]
    for label,raw in (("truncated",triple[:-1]),("altered owner",h+o.replace(b'"TEST"',b'"XEST"',1)+e1),
                       ("extra fourth line",triple+b"{}\n"),("wrong order",h+e1+o)):
        p=child([candidate,NATIVE,KEYS[0],FLAG],raw)
        need(p.returncode==1 and not p.stdout and p.stderr.startswith(b"Recorded Hour Explorer and strategy results refused:"),
             ("audit admission refuses before output",label,p.returncode))
        bad.append(label)
    need(checks==3605,"edges tested over every symbol and all cuts")
    proof.update(rows=checks,rawTripleSha256=sha(triple),rawTripleBytes=len(triple),outputs=archive,
                 invalidFlagControls=neg,invalidTripleControls=bad,fragmentedPhysicalEOFModes=2,
                 windowsGtkRefusedWithoutInit=True,visualGtkAccepted=False)
    data=(json.dumps(proof,ensure_ascii=True,indent=2)+"\n").encode()
    write("proof.json",data)
    print(json.dumps(proof,ensure_ascii=True))


if __name__=="__main__":
    main()

