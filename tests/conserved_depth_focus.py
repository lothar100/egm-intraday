"""Opt-in deployed-native synthetic depth acceptance. No networking or full suite."""
from decimal import Decimal
import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"fixtures/synthetic-conserved-depth-v1"
EXPECTED=ROOT/"tests/conserved_depth_literal"
MANIFEST="bef1cd14ea3cfaf26622673baf0356b2db4b2e134a778b5f7052cece1c24729e"
ORACLES={"timeline":"54be9c5bc4263402e75d9211e4545ed7c5c043d0e01a9613b6fe1fc2888dac8f",
         "ledger":"261412cb35750f1700e2901cbdafe5580da786bf2342adee2983b2c3568849f4",
         "pool":"baa157a85adabb8554bdff0cb03f7937073e78c379622a253815954225ab6b6c"}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def execute(*args,cwd=None):
    process=subprocess.run([str(p) for p in args],cwd=cwd,capture_output=True,timeout=90)
    return process.returncode,process.stdout,process.stderr


def ok(*args,cwd=None):
    rc,out,err=execute(*args,cwd=cwd)
    assert rc==0 and not err,(rc,out,err)
    return out


def witness(out):
    p=out/"Witness.csproj"
    p.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
        '<Nullable>enable</Nullable></PropertyGroup></Project>')
    (out/"NuGet.Config").write_text("<configuration><packageSources><clear/></packageSources>"
        "<auditSources><clear/></auditSources></configuration>")
    (out/"Program.cs").write_bytes((ROOT/"tests/conserved_depth_apply_witness.cs").read_bytes())
    dotnet=Path(shutil.which("dotnet")).resolve()
    log=ok(dotnet,"build","-c","Release","--configfile","NuGet.Config","-p:UseSharedCompilation=false",
           "-p:NuGetAudit=false","-m:1","-nr:false","--warnaserror",cwd=out)
    (out/"witness-build.stdout").write_bytes(log)
    return dotnet,out/"bin/Release/net10.0/Witness.dll"


def roles():
    raw=(EXPECTED/"manifest.tsv").read_bytes()
    assert sha(raw)==MANIFEST and raw.endswith(b"\n")
    files={}
    for text in raw.decode("ascii").splitlines():
        arm,role,n,digest=text.split("\t")
        leaf={"quote":"quotes.jsonl","depth":"depth.json","plan":"plan.json"}
        sub="invalid-a" if "/" in role else arm.lower()
        path=FIX/sub/leaf[role.split("/")[-1]]
        data=path.read_bytes()
        assert (len(data),sha(data),data[-1])==(int(n),digest,10)
        files[(arm,role)]=(path,digest)
    assert len(files)==8
    return files


def table(name):
    raw=(EXPECTED/(name+".tsv")).read_bytes()
    assert sha(raw)==ORACLES[name]
    return list(csv.DictReader(raw.decode("ascii").splitlines(),delimiter="\t"))


def depth_args(files,arm,invalid=False):
    return [y for role in ("quote","depth","plan")
            for y in files[(arm,"eofDuplicateIssue/"+role if invalid and role!="quote" else role)]]


def csv_value(v):
    if v is None:return "~"
    if type(v) is bool:return str(int(v))
    return str(v)


def compare(actual,expected):
    assert {k:csv_value(v) for k,v in actual.items()}==expected,(actual,expected)


def visibility(arm,rows):
    if arm=="A":
        assert rows[9]["availableObservationId"] is None and rows[9]["knownDisplayUnits"] is None
        assert "A-O3" not in json.dumps(rows[9])
        assert rows[10]["availableObservationId"]=="A-O3"
    else:
        for row in rows[7:10]:
            assert "B-O4" not in json.dumps(row) and row["availableObservationId"]=="B-O3"
            assert row["activeGeneration"]==3 and row["knownDisplayUnits"]==0
        assert rows[10]["availableObservationId"]=="B-O4" and rows[10]["knownDisplayUnits"]==3
    assert all("pendingRecorded" not in row and "pendingOffer" not in row for row in rows)


def report(arm,data,pending,files):
    assert data.count(b"\n")==1 and data[-1:]==b"\n"
    parsed=json.loads(data)
    assert parsed["syntheticOnly"] is True and parsed["tradingAuthority"] is False
    assert parsed["liquidityEstimated"] is False and parsed["calibratedToVenue"] is False
    assert parsed["nativeComplete"] is True and parsed["run"]=="depth-"+arm.lower()
    assert [parsed[k] for k in ("quoteSha256","depthSha256","planSha256")]==[
        files[(arm,r)][1] for r in ("quote","depth","plan")]
    expected=[r for r in table("timeline") if r["arm"]==arm]
    rows=parsed["rows"]
    assert len(rows)==len(expected)
    visibility(arm,rows)
    for a,e in zip(rows,expected):
        fill=a["actualFill"]
        w=a["workingOrder"]
        compare(dict(arm=arm,line=a["line"],nativeQuote=a["nativeQuote"],effectiveLine=a["effectiveLine"],
            timeExpiredForCurrentAdmission=a["timeExpiredForCurrentAdmission"],activeGeneration=a["activeGeneration"],
            usableUnits=a["usableUnits"],pendingRecorded=a["line"] in pending,disposition=a["disposition"],
            fillUnits=fill["units"] if fill else 0,realControl=a["controlId"] or "-",held=a["held"],
            working=w["orderId"] if w else "-",buyLeaves=a["buyLeaves"],cancelPending=a["cancelPending"]),e)
    native=parsed["nativeLedgerJsonl"]
    assert native.endswith("\n") and not native.endswith("\n\n")
    *actions,finish=(json.loads(s,parse_float=Decimal) for s in native.splitlines())
    expected=[r for r in table("ledger") if r["arm"]==arm]
    assert len(actions)==len(expected)==parsed["nativeApplyCount"]
    assert {x["quoteResult"] for x in actions}=={"ready"}
    for l,e in zip(actions,expected):
        o=l["order"]
        fill=l["fill"]
        at=rows[l["line"]-1]
        w=at["workingOrder"]
        if fill:
            assert fill["side"]=="buy" and l["kind"]=="action" and fill["price"]*100==int(fill["price"]*100)
            assert fill["id"]==at["actualFill"]["id"] and fill["units"]==at["actualFill"]["units"]
        if l["type"]!="fill":assert (l["id"],l["outcome"],l["reason"])==(at["controlId"],at["controlOutcome"],at["controlReason"])
        assert l["originalIndex"] is None
        compare(dict(arm=arm,applyIndex=l["index"],line=l["line"],type=l["type"],id=l["id"],orderId=l["orderId"],
            commandUnits=l["units"],outcome=l["outcome"],reason=l["reason"] or "-",actualFillUnits=fill["units"] if fill else 0,
            actualBuyAskCents=int(fill["price"]*100) if fill else None,original=o["original"] if o else None,
            filled=o["filled"] if o else None,canceled=o["canceled"] if o else None,leaves=o["outstanding"] if o else None,
            lifecycle=o["lifecycle"] if o else None,cancelPending=o["cancelPending"] if o else None,
            heldAfter=l["position"],workingOrderAfter=w["orderId"] if w else "-"),e)
    assert finish["kind"]=="complete" and finish["schemaVersion"]==1
    assert finish["actionCount"]==len(actions) and finish["index"]==len(actions)+1
    assert finish["quoteSha256"]==parsed["quoteSha256"] and finish["maxQuoteAgeMs"]==250 and finish["quoteCount"]==len(rows)
    name,leaves,size=("A-B2",1,3) if arm=="A" else ("B-B3",2,2)
    assert (parsed["held"],parsed["buyLeaves"],parsed["workingOrder"]["orderId"])==(4,leaves,name)
    assert (finish["position"],finish["workingOrderId"],finish["fillCount"],parsed["actualAcceptedFillCount"])==(4,name,size,size)
    orders=[(o["orderId"],o["original"],o["filled"],o["canceled"],o["outstanding"],o["lifecycle"],o["cancelPending"]) for o in finish["orders"]]
    assert orders==([("A-B1",4,3,1,0,"canceled",False),("A-B2",2,1,0,1,"partial",False)] if arm=="A"
        else [("B-B1",2,2,0,0,"filled",False),("B-B2",2,2,0,0,"filled",False),("B-B3",2,0,0,2,"open",False)])
    expected_pools=[r for r in table("pool") if r["arm"]==arm]
    assert len(parsed["pools"])==len(expected_pools)==4
    for a,e in zip(parsed["pools"],expected_pools):
        assert a["issued"]==a["accepted"]+a["discarded"]+a["remaining"]
        compare({"arm":arm,**{k:a[k] for k in e if k!="arm"}},e)
    return native.encode("ascii")


def do_refused(dotnet,proof,dll,args):
    r,raw,err=execute(dotnet,dll,"rehearse",*args)
    assert (r,raw,err)==(1,b"",b"Conserved depth refused: expected closed, matching synthetic evidence.\n")
    actual=json.loads(ok(dotnet,proof,dll,"refuse",*args))
    assert actual=={"applies":0,"pending":[],"observed":[],"bytes":0,"refused":True}


def edits(out,files):
    a=depth_args(files,"A")
    b=depth_args(files,"B")
    def make(label,old,rewrite):
        plan=json.loads(Path(old[4]).read_bytes())
        depth=json.loads(Path(old[2]).read_bytes())
        rewrite(depth,plan)
        d=out/(label+"-depth.json");p=out/(label+"-plan.json")
        d.write_bytes((json.dumps(depth,separators=(",",":"))+"\n").encode("ascii"))
        plan["depthSha256"]=sha(d.read_bytes())
        p.write_bytes((json.dumps(plan,separators=(",",":"))+"\n").encode("ascii"))
        return old[:2]+[d,sha(d.read_bytes()),p,sha(p.read_bytes())]
    # Coherent substitute roles, not merely stale pins. Mutable test input
    # never touches the locked production sample or the reference oracle.
    yield make("foreign-run",a,lambda d,p:d.update(run="depth-b"))
    yield make("unknown-anchor",a,lambda d,p:d["rows"][-1].update(rawQuoteLfSha256="0"*64))
    yield make("time-reversal-eof",a,lambda d,p:d["rows"][-1]["observation"].update(sourceAtUtc="2032-02-17T14:30:01.5000000Z"))
    yield make("foreign-reference",b,lambda d,p:d["rows"][-1]["observation"].update(observationId="A-O4"))
    yield make("control-on-ignored",b,lambda d,p:p["actions"].append({"line":9,"type":"requestCancel","id":"BQ","orderId":"B-B3"}))
    yield a[:1]+["0"*64]+a[2:]


def retained_unactivated(dotnet,probe,dll,files,out):
    # Supplemental disclosure check, not a third enrolled performance profile.
    # Whole B replay through its out-of-order row; g4 was never activated.
    old=depth_args(files,"B")
    plan=json.loads(Path(old[4]).read_bytes())
    depth=json.loads(Path(old[2]).read_bytes())
    quotes=b"".join(Path(old[0]).read_bytes().splitlines(keepends=True)[:10])
    q=out/"b-before-activation.jsonl"
    q.write_bytes(quotes)
    depth["rows"]=depth["rows"][:10]
    depth["quoteSha256"]=sha(quotes)
    raw=(json.dumps(depth,separators=(",",":"))+"\n").encode("ascii")
    d=out/"b-before-activation.depth";d.write_bytes(raw)
    plan["quoteSha256"]=sha(quotes)
    plan["depthSha256"]=sha(raw)
    raw=(json.dumps(plan,separators=(",",":"))+"\n").encode("ascii")
    p=out/"b-before-activation.plan";p.write_bytes(raw)
    args=[q,sha(quotes),d,plan["depthSha256"],p,sha(raw)]
    actual=ok(dotnet,dll,"rehearse",*args)
    assert b"B-O4" not in actual
    result=json.loads(actual)
    assert [r["generation"] for r in result["pools"]]==[1,2,3]
    assert result["nativeComplete"] is True and result["buyLeaves"]==2
    assert result["rows"][-1]["effectiveLine"]==8
    seen=json.loads(ok(dotnet,probe,dll,"positive",*args))
    assert seen["pending"]==[8,9,10] and seen["applies"]==6
    (out/"b-unactivated-output.json").write_bytes(actual)


def compare_original(dotnet,probe,original,ordinary,explicit_false,out):
    names=("quotes.jsonl","allowances.json","opening.json","plan.json")
    fixed=("d4c2bff77238a16fb7d1610b44dbf9642f36570e96d629a78e5601d57878c87e",
           "d90b07dbf2d39f73e9a4514ca2f7c09c4419a39a23b121aed4b1ecf3ab49e947",
           "ff8c3e3d9dc41857ccd0c003aa18c81b9c2a576f2c5a6e2a7fbf3e4d341bf086",
           "e694a6ffe2ccc609565dd6fb120fc2698c428b6f8e29ffb02b2f8b2b25711670")
    args=[y for n,p in zip(names,fixed) for y in (ROOT/"fixtures"/("synthetic-paper-match-"+n),p)]
    prior=ok(dotnet,original,"synthetic-paper-match",*args)
    (out/"legacy-paper-match.json").write_bytes(prior)
    for dll in (ordinary,explicit_false):
        assert ok(dotnet,dll,"synthetic-paper-match",*args)==prior
        stem=dll.parents[3].name
        assert dll.stat().st_size==original.stat().st_size
        native=ok(dotnet,probe,original,"methodParity",dll)
        assert native.startswith(b"methods:") and native.endswith(b";different:0\n")
        (out/f"{stem}-method-parity.txt").write_bytes(native)
        rc,raw,err=execute(dotnet,dll,"rehearse",*args[:6])
        assert rc!=0 and not raw and b"Usage" in err
    print("Default and explicit false have exact old native method bodies and old synthetic per-row allowance output.")


def main():
    dll,ordinary,explicit_false,true_replay,original,out=(Path(x).resolve() for x in sys.argv[1:])
    assert not out.is_relative_to(ROOT)
    out.mkdir(mode=0o700)
    dotnet,probe=witness(out)
    assert ok(dotnet,probe,ordinary,"friendOff")==b"friend:False\n"
    assert ok(dotnet,probe,explicit_false,"friendOff")==b"friend:False\n"
    assert ok(dotnet,probe,true_replay,"friendOn")==b"friend:True\n"
    compare_original(dotnet,probe,original,ordinary,explicit_false,out)
    files=roles()
    for arm,count,pending in (("A",7,[10]),("B",6,[8,9,10])):
        args=depth_args(files,arm)
        data=ok(dotnet,dll,"rehearse",*args)
        assert data==ok(dotnet,dll,"rehearse",*args)
        actual=json.loads(ok(dotnet,probe,dll,"positive",*args))
        want={"applies":count,"pending":pending,
              "observed":list(range(1,13 if arm=="A" else 12)),"bytes":len(data),"refused":False}
        assert actual==want,(actual,want)
        ledger=report(arm,data,pending,files)
        (out/(arm+"-report.json")).write_bytes(data)
        (out/(arm+"-native.jsonl")).write_bytes(ledger)
        (out/(arm+"-apply-probe.json")).write_text(json.dumps(actual,separators=(",",":"))+"\n")
    retained_unactivated(dotnet,probe,dll,files,out)
    do_refused(dotnet,probe,dll,depth_args(files,"A",True))
    for args in edits(out,files):do_refused(dotnet,probe,dll,args)
    print("23 exact cuts, 13 genuine native Apply calls (one cap rejection), five true fills and two genuine Complete rows with outstanding leaves.")
    print("Same-book positive leftover carried across two terminal orders, positive replacement and price discards; duplicate/out-of-order preserved frontier, withheld IDs absent, delayed activation and one-tick deadline proved.")
    print("Seven separate malformed runs including the re-pinned EOF issue crossed zero actual Apply edges and produced no report. Ordinary/explicit false emit no native friend attribute.")
    print("Offline authored fixture only: no exchange depth, queue rank, model training, account, live trading or release qualification.")


if __name__=="__main__":
    main()
