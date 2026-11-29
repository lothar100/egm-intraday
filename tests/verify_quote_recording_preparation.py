"""Check the public preparation-only command with entirely generated fixture data."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "ops" / "prepare_quote_recording.py"
CSV = ROOT / "fixtures" / "synthetic-prepared-quote-recording.csv"
DECL = ROOT / "fixtures" / "synthetic-prepared-quote-recording.json"
EXPECTED = "bb6e41ab69552fabf68e0c7b1c4aefb58b7ebf55f82c8dd2f14ed43ade798a98"
SECRET_MARKERS = (b"secret-watched-path", b"SyntheticDeck", b"ALPHA-X", b"authored-test-only",
                  b"1700000000000000019")


def digest(raw):
    return sha256(raw).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")+b"\n"


def args(mode, d, data, output, *extra, dh=None, rh=None):
    return [sys.executable, "-B", CLI, mode, d, dh or digest(Path(d).read_bytes()),
            data, rh or digest(Path(data).read_bytes()), output, *extra]


def run(argv, root, env=None):
    return subprocess.run(argv, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, timeout=6)


def reject(result, error, *, code=1):
    assert result.returncode==code and not result.stdout and error in result.stderr, result
    assert all(k not in result.stderr for k in SECRET_MARKERS), result


def inspect_receipt(result, out, *, verify=False, missing=1, count=6):
    assert result.returncode==0 and not result.stderr, result
    blob = out.read_bytes()
    receipt = json.loads(result.stdout)
    assert result.stdout==canonical(receipt) and receipt=={
        "kind":"verifiedQuotePacket" if verify else "preparedQuotePacket",
        "packetSha256":digest(blob), "rowCount":count, "missingSelectionClock":missing,
        "preparationOnly":True, "schemaVersion":1}
    body = json.loads(blob)
    assert canonical(body)==blob and stat.S_IMODE(out.stat().st_mode)==0o600
    for k in ("coverageVerified","rightsVerified","clocksVerified","nativeCaptureEmitted","strategyExecuted",
              "providerContacted","executionControls"):
        assert body["boundary"][k] is False
    assert body["boundary"]["preparationOnly"] and "quotes" not in body and "replayEligible" not in body
    assert all(k not in result.stdout for k in SECRET_MARKERS)
    return body


def fixture_positive(root, env):
    one, two = root/"new first packet", root/"new second packet"
    out1 = inspect_receipt(run(args("prepare", DECL, CSV, one), root, env), one)
    inspect_receipt(run(args("prepare", DECL, CSV, two), ROOT, env), two)
    assert one.read_bytes()==two.read_bytes() and digest(one.read_bytes())==EXPECTED
    inspect_receipt(run(args("verify", DECL, CSV, one, EXPECTED), root, env), one, verify=True)
    assert out1["declarationSha256"] == digest(DECL.read_bytes()) and out1["dataSha256"] == digest(CSV.read_bytes())
    assert out1["declaration"]["mapping"]["venueScope"]=="singleVenueTopOfBook"
    assert out1["declaration"]["window"]["clock"]=="localReceiptNs"
    assert out1["declaration"]["units"] == {"timeUnit":"unixNanoseconds",
        "priceDenominator":"1000000000","priceSentinel":"9223372036854775807"}
    rows = out1["records"]
    assert [r["physicalOrdinal"] for r in rows] == list(range(1,7))
    assert [r["physicalRecordSha256"] for r in rows] == [digest(x) for x in CSV.read_bytes().splitlines()[1:]]
    assert rows[1]["physicalRecordSha256"]==rows[2]["physicalRecordSha256"]
    assert [rows[0][v] for v in ("sourceEventNs","providerCaptureNs","localReceiptNs")] == [
        "1700000000000000000","1700000000000000001","1700000000000000002"]
    assert rows[0]["priceStates"]=={"bidRaw":"recordedZero","askRaw":"declaredSentinel"}
    assert rows[1]["bidRaw"] is None and rows[1]["priceStates"]["bidRaw"]=="notCaptured"
    assert rows[3]["bidRaw"]=="100000000001" and rows[3]["askRaw"]=="99999999999"
    assert rows[4]["localReceiptNs"] is None and rows[4]["providerCaptureNs"]=="1700000000000000003"
    assert rows[4]["bidRaw"]=="-9223372036854775808" and rows[5]["sequence"]=="18446744073709551615"
    assert [r["sequence"] for r in rows[:4]]==["1","2","2","1"]
    assert out1["findings"]["selection"]=="withheldMissingSelectionClock"
    assert out1["findings"]["duplicatePhysicalRowsBeyondFirst"]==1
    assert out1["findings"]["clockAndSequence"]["localReceiptNs"]=={"decreases":1,"missing":1,"ties":2}
    assert out1["findings"]["clockAndSequence"]["providerCaptureNs"]=={"decreases":1,"missing":1,"ties":1}
    return one


def modified(root, *, change=None, raw=None):
    body = json.loads(DECL.read_bytes())
    data = CSV.read_bytes() if raw is None else raw
    body["dataSha256"] = digest(data)
    if change:
        change(body)
    d, r = root/"secret-watched-path declaration", root/"secret-watched-path raw"
    d.write_bytes(canonical(body))
    r.write_bytes(data)
    return d, r


def denied(root, fixture, env):
    out=root/"not published"
    p,q=digest(DECL.read_bytes()),digest(CSV.read_bytes())
    reject(run(args("prepare",DECL,CSV,out,dh=q,rh=p),root,env),b"declaration digest mismatch")
    reject(run(args("prepare",DECL,CSV,out,dh="a"*64),root,env),b"declaration digest mismatch")
    reject(run(args("prepare",DECL,CSV,out,rh="a"*64),root,env),b"data digest does not match")
    wrong=bytearray(CSV.read_bytes()); wrong[-3]^=1
    changed=root/"secret-watched-path extra"
    changed.write_bytes(wrong)
    reject(run(args("prepare",DECL,changed,out,rh=q),root,env),b"recording digest mismatch")

    # The requested file is a FIFO. Rights failure is tested separately for each operation grant,
    # before that path is consulted. With compatible rights the same source is rejected as nonregular.
    waiting = root/"secret-watched-path FIFO"
    os.mkfifo(waiting)
    for flag in ("read","derive","retainPrivate"):
        d,_=modified(root,change=lambda obj:obj["permissions"].__setitem__(flag,False))
        reject(run(args("prepare",d,waiting,out,rh=q),root,env),b"explicitly permitted before data is opened")
    reject(run(args("prepare",DECL,waiting,out,rh=q),root,env),b"single-link bounded regular file")

    for transform, reason in (
        (lambda x:x["mapping"].__setitem__("validUntilNs","1700000000000000019"),b"within the supplied symbol mapping"),
        (lambda x:x["mapping"].__setitem__("venueScope","consolidatedNbbo"),b"invalid declared source"),
        (lambda x:x["mapping"].__setitem__("clock","providerCaptureNs"),b"invalid named selection"),
        (lambda x:x["clocks"].__setitem__("localReceiptNs","notCaptured"),b"contradicts an unavailable clock"),
        (lambda x:x["units"].__setitem__("priceDenominator","0"),b"invalid integer"),
        (lambda x:x.__setitem__("rowCount",True),b"invalid declared row count"),
    ):
        d,r=modified(root,change=transform)
        reject(run(args("prepare",d,r,out),root,env),reason)

    base=CSV.read_bytes()
    for changed_raw, reason in (
        (base.replace(b"SyntheticDeck,ALPHA-X",b"not-allowed,ALPHA-X",1),b"mixed or unmapped"),
        (base.replace(b"1700000000000000019",b"1700000000000000020"),b"half-open window"),
        (base.replace(b"1700000000000000019",b"1700000000000000000"),b"half-open window"),
        (base.rstrip(b"\n"),b"final LF"),
        (base.rsplit(b",",1)[0]+b",not-a-number\n",b"invalid integer"),
        (base.replace(b"closed,0,0",b"closed,0,0,bad"),b"field count"),
        (base+b"X"*(512*1024+1),b"bounded regular file"),
    ):
        d,r=modified(root,raw=changed_raw)
        reject(run(args("prepare",d,r,out),root,env),reason)
    d=root/"secret-watched-path duplicated descriptor"
    d.write_bytes(DECL.read_bytes().replace(b'"schemaVersion": 1',b'"schemaVersion": 1,"schemaVersion":1'))
    reject(run(args("prepare",d,CSV,out),root,env),b"duplicate declaration field")
    d.write_bytes(b"["*3500+b"0"+b"]"*3500)
    reject(run(args("prepare",d,CSV,out),root,env),b"Quote preparation refused")

    altered=root/"altered prepared packet"
    obj=json.loads(fixture.read_bytes())
    obj["records"][-1]["askRaw"]="1000"
    altered.write_bytes(canonical(obj))
    altered.chmod(0o600)
    reject(run(args("verify",DECL,CSV,altered,EXPECTED),root,env),b"packet digest mismatch")
    reject(run(args("verify",DECL,CSV,altered,digest(altered.read_bytes())),root,env),b"differs from the pinned original")
    reject(run(args("verify",DECL,CSV,fixture,"a"*64),root,env),b"packet digest mismatch")
    reject(run([sys.executable,CLI,"unknown","secret-watched-path not an argument"],root,env),b"Invalid quote preparation",code=2)
    assert not out.exists()


def nonclaims(root, env):
    base=CSV.read_bytes()
    altered=base.replace(b",1700000000000000003,null,null,",b",1700000000000000003,1700000000000000004,null,")
    assert altered!=base
    def scope(packet):
        packet["origin"]="operatorDeclaredRecording" # Operator-shaped fixture, never an actual data source.
        packet["mapping"].update(venueScope="consolidatedNbbo",venue=None)
        packet["permissions"]["reference"]="synthetic-operator-shaped-test"
    d,r=modified(root,change=scope,raw=altered)
    out=root/"all supplied rows fixture"
    value=inspect_receipt(run(args("prepare",d,r,out),root,env),out,missing=0)
    assert value["findings"]["selection"]=="allSuppliedRowsWithinDeclaredWindow"
    assert value["declaration"]["mapping"]["venueScope"]=="consolidatedNbbo" and value["declaration"]["mapping"]["venue"] is None
    assert value["boundary"]["coverageVerified"] is False

    # Missing the named selection clock withholds the window assessment, without dropping a row or filling it.
    named=base.splitlines()
    # Reverse supplied order only in this explicitly re-pinned counterfixture.
    reorder=b"\n".join([named[0],*reversed(named[1:])])+b"\n"
    d,r=modified(root,raw=reorder)
    out=root/"retained reversed fixture"
    value=inspect_receipt(run(args("prepare",d,r,out),root,env),out)
    assert [x["physicalRecordSha256"] for x in value["records"]]==[digest(x) for x in reversed(named[1:])]
    assert digest(out.read_bytes())!=EXPECTED


def fs_behavior(root, fixture, env):
    target=root/"one-writer packet"
    argv=args("prepare",DECL,CSV,target)
    with subprocess.Popen(argv,cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
        with subprocess.Popen(argv,cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as q:
            results=[(x,*x.communicate(timeout=6)) for x in (p,q)]
    assert sorted(p.returncode for p,_,_ in results)==[0,1] and target.read_bytes()==fixture.read_bytes()
    for child,output,err in results:
        assert (output and not err) if child.returncode==0 else (not output and b"already exists" in err)
    symlink=root/"secret-watched-path target"
    symlink.symlink_to(root/"never created")
    reject(run(args("prepare",DECL,CSV,symlink),root,env),b"already exists")
    assert symlink.is_symlink() and not symlink.exists()
    alias=root/"secret-watched-path alias"
    alias.symlink_to(root,target_is_directory=True)
    reject(run(args("prepare",DECL,CSV,alias/"unwritten"),root,env),b"could not stage")
    assert not (root/"unwritten").exists()
    linked=root/"hardlink arena"
    linked.write_bytes(CSV.read_bytes())
    os.link(linked,root/"another hard link")
    try:
        reject(run(args("prepare",DECL,linked,root/"untouched"),root,env),b"single-link bounded regular file")
    finally:
        linked.unlink()

    person=root/"too open"
    person.mkdir()
    person.chmod(0o755)  # Override the guarded runner's umask 077 for this negative case.
    assert stat.S_IMODE(person.stat().st_mode) == 0o755
    reject(run(args("prepare",DECL,CSV,person/"never"),root,env),b"owner-only directory")
    other=root/"other checkout"
    (other/".git").mkdir(parents=True,mode=0o700)
    (other/".git"/"HEAD").write_text("ref: refs/heads/main\n")
    other.chmod(0o700)
    reject(run(args("prepare",DECL,CSV,other/"never"),root,env),b"outside a checkout")
    reject(run(args("prepare",DECL,CSV,ROOT/"forbidden-prepared-packet-fixture"),root,env),b"outside a checkout")
    assert not (ROOT/"forbidden-prepared-packet-fixture").exists()
    reject(run(args("prepare",DECL,CSV,"/"+str(root/"double root alias")),root,env),b"ambiguous local filename")
    assert not (root/"double root alias").exists()
    aliased=root/"packet symlink"
    aliased.symlink_to(fixture)
    reject(run(args("verify",DECL,CSV,aliased,EXPECTED),root,env),b"single-link bounded regular file")
    assert not list(root.glob(".egm-prep-*"))



def injected_publish_errors(root, env):
    # Inject failure in the native filesystem calls, through the actual CLI. The parser and
    # packet contents are unchanged, and no fault switch exists in the product caller.
    script = r"""
import errno, os, sys
num = int(sys.argv[1])
sys.path.insert(0,sys.argv[2])
import prepare_quote_recording
original=os.fsync
calls=0
def fault(fd):
    global calls
    calls += 1
    if calls == num:
        raise OSError(errno.EIO,"secret-watched-path filesystem fault")
    original(fd)
os.fsync=fault
sys.argv=sys.argv[2:]
raise SystemExit(prepare_quote_recording.main())
"""
    before,after=root/"before link failure",root/"after link failure"
    for phase,dest,message in ((1,before,b"could not stage"),(2,after,b"publication uncertain")):
        cli=args("prepare",DECL,CSV,dest)
        cmd=[sys.executable,"-B","-c",script,str(phase),str(ROOT/"ops"),*cli[3:]]
        reject(run(cmd,root,env),message)
    assert not before.exists() and digest(after.read_bytes())==EXPECTED
    assert not list(root.glob(".egm-prep-*"))

def main():
    if not sys.platform.startswith("linux"):
        print("SKIP: exact local recording preparation uses Linux directory pins.")
        return
    # The execution sandbox places harmless empty .git placeholders under some roots.
    # Use a new 0700 local directory outside the actual checkout.
    with TemporaryDirectory(prefix="quote-preparation-test-",dir="/tmp") as tmp:
        root=Path(tmp)
        trap=root/"never spawn external commands"
        trap.mkdir()
        marker=root/"external invocation"
        for name in ("dotnet","git","curl","python3"):
            f=trap/name
            f.write_text(f"#!/bin/sh\n: > '{marker}'\nexit 99\n")
            f.chmod(0o700)
        env=dict(os.environ,PATH=str(trap))
        packet=fixture_positive(root,env)
        denied(root,packet,env)
        nonclaims(root,env)
        fs_behavior(root,packet,env)
        injected_publish_errors(root,env)
        assert not marker.exists()
    print("PASS: pinned neutral recording preparation, exact three-clock rows/units/ordinals, private create-only packet and no execution")


if __name__=="__main__":
    main()
