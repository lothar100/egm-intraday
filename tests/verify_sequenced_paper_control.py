"""Verify the native sequence/branch evidence against separately captured raw control states."""
import array
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0,str(ROOT/"ops"))
import inspect_sequenced_paper_control as view

EMITTER, REPLAY, REPORT = (Path(arg).absolute() for arg in sys.argv[1:4])
FIXTURES = ROOT/"fixtures"
FILES = tuple(FIXTURES/f for f in ("synthetic-quotes.jsonl","synthetic-risk-scenario.json","synthetic-risk-policy.json"))
INSPECT = ROOT/"ops/inspect_sequenced_paper_control.py"
BRANCHES = {
    "pause": (23577,"7a8d737505ddc0c02812fc05772be9f712dcc53f53c7f177df46815a158ad451",
              "c904fac557e8acb006c44be6e70bb182c46ad1851428c60b5916648081d4f60e",
              "a2e13e7edb12ff6c34d11cfe213f562916fc75715264f56278cf7fa623ce7d2a"),
    "drain": (23617,"3a3122bd894186adc7f0bf4ab4a92a40972f800366699a1dfb5114c2ea2406fe",
              "b94ca74eb2ccd852368a4800349f99cd8aba126e31ef5415cfb05638905e4c4c",
              "312df915325ebf01425f803229bb80164055509497080fbdcb8f5b758a46dde6"),
}
SAFE_OLD_RECEIPT = "f4ac01aa8658e0adf29bbb2a243ce3d8e4ddff9aecdd131ee565981fa6630807"
SAFE_OLD_PIPE = "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae"
ORIGINAL_NATIVE_DIAGNOSTICS = (
    b"Snapshot pipe completed at revision 12; risk SHA-256 "
    b"86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025.\n"
)
EMITTER_ISSUE = b"Sequenced synthetic control observation refused: exact fixture evidence not available.\n"
SCOPE = "sealed-synthetic-sequenced-control-v1"

ORACLE_CODE = r"""
using System.Reflection;
using System.Text.Json;
using Egm.Snapshot;
const BindingFlags flags = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;

if(args[0]=="spy")
{
    var fixture=Assembly.Load("Egm.PaperOrderTelemetryEvidence").GetType("SequencedControlObservation")!;
    var invoke=fixture.GetMethod("WriteCaptured",flags)!;
    try
    {
        invoke.Invoke(null,new object?[]{args[1],File.ReadAllBytes(args[2]),File.ReadAllBytes(args[3]),File.ReadAllBytes(args[4]),
            Console.OpenStandardOutput(),(Action<string,int>)((eventKind,rev)=>Console.Error.WriteLine($"{eventKind}:{rev}"))});
        return 0;
    }
    catch(TargetInvocationException)
    {
        Console.Error.WriteLine("refused");
        return 1;
    }
}
object? Prop(object? o, string name) => o?.GetType().GetProperty(name, flags)!.GetValue(o);
string Token(object x) => JsonNamingPolicy.CamelCase.ConvertName(x.ToString()!);
var assembly = Assembly.Load("Egm.Replay");
var r = assembly.GetType("Egm.Replay.RiskRehearsal")!.GetMethod("LoadPinned",flags)!.Invoke(null,args[1..])!;
var t = assembly.GetType("Egm.Replay.IncrementalRiskAuthority")!;
var advancing = t.GetMethods(flags).Single(m => m.Name=="Advance" && m.GetParameters().Length==1);
var read = t.GetMethod("Read",flags)!;
var state = t.GetMethod("ReadFixtureControlState",flags)!;
var apply = t.GetMethod("ApplyFixtureEntryControl",flags)!;
using var native = (IDisposable)Activator.CreateInstance(t,flags,null,[r.GetType().GetField("Item1")!.GetValue(r),
    r.GetType().GetField("Item2")!.GetValue(r),250],null)!;
void Record(string label, object? step=null, string? disposition=null, string? risk=null)
{
  byte[] raw=(byte[])read.Invoke(native,null)!;
  var actual=state.Invoke(native,null)!;
  Console.WriteLine(JsonSerializer.Serialize(new { @event=label, snapshotBase64=Convert.ToBase64String(raw),
    entryMode=Token(Prop(actual,"EntryControl")!),workingOrder=Prop(actual,"WorkingOrder"),nativeStep=step,
    controlDisposition=disposition,terminalRiskSha256=risk },SnapshotCodec.Json));
}
Record("genesis");
for(int i=1;i<=11;i++)
{
  var preceding=state.Invoke(native,null);
  object?[] scratch=[null];
  if(advancing.Invoke(native,scratch)!.ToString()!="ActionPublished")return 3;
  var action=scratch[0];
  var rawAction=Prop(action,"Action");
  var quoteAudit=Prop(action,"Audit");
  bool filled=(bool)Prop(action,"Filled")!;
  object? fill=null;
  if(filled)
  {
    var work=Prop(preceding,"WorkingOrder");
    fill=new { orderId=Prop(work,"OrderId"), side=Prop(work,"Side"), units=Prop(rawAction,"Units") };
  }
  Record("nativeAction",new {quoteLine=Prop(quoteAudit,"Line"),quoteSequence=Prop(Prop(quoteAudit,"Quote"),"Sequence"),
      quoteResult=Token(Prop(quoteAudit,"Result")!),fillApplied=filled,fill});
  if(i==3)
  {
    var mode=Enum.Parse(assembly.GetType("Egm.Replay.PaperEntryControl")!,args[0]=="pause"?"Paused":"Draining");
    var actual=(string)apply.Invoke(native,[mode])!;
    Record("fixtureControl",null,actual);
  }
}
object?[] terminal=[null];
if(advancing.Invoke(native,terminal)!.ToString()!="Completed" || terminal[0] is not null) return 4;
Record("terminal",null,null,(string)Prop(native,"FinalRiskReportSha256")!);
return 0;
"""


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def compact(x,sort=False):
    return json.dumps(x,separators=(",",":"),ensure_ascii=True,sort_keys=sort).encode("ascii")


def parts(data):
    i=0
    while i<len(data):
        n,=struct.unpack_from(">I",data,i)
        assert 1 <= n <= 4096 and i+4+n <= len(data)
        yield data[i+4:i+4+n]
        i+=4+n


def boxed(raw):
    return struct.pack(">I",len(raw))+raw


def oracle_build(work):
    w=work/"independent reference native host"
    w.mkdir()
    for name in (REPLAY.name,"Egm.Snapshot.dll"):
        shutil.copyfile(REPLAY.parent/name,w/name)
    shutil.copyfile(EMITTER,w/EMITTER.name)
    (w/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    (w/"Oracle.csproj").write_text("""<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>
<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings><Nullable>enable</Nullable>
</PropertyGroup><ItemGroup><Reference Include="Egm.Replay"><HintPath>Egm.Replay.dll</HintPath></Reference>
<Reference Include="Egm.Snapshot"><HintPath>Egm.Snapshot.dll</HintPath></Reference>
<Reference Include="Egm.PaperOrderTelemetryEvidence"><HintPath>Egm.PaperOrderTelemetryEvidence.dll</HintPath></Reference>
</ItemGroup></Project>""")
    (w/"Program.cs").write_text(ORACLE_CODE)
    build=subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config","-p:NuGetAudit=false",
                          "-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],cwd=w,
                         timeout=50,capture_output=True)
    assert build.returncode==0,build
    out=w/"bin/Release/net10.0"
    if not (out/"Egm.Snapshot.dll").exists():
        shutil.copyfile(w/"Egm.Snapshot.dll",out/"Egm.Snapshot.dll")
    return out/"Oracle.dll"


def encode_oracle(rows,branch):
    q,s,p=(sha(f.read_bytes()) for f in FILES)
    scope=dict(domain=SCOPE,branch=branch,quoteSha256=q,scenarioSha256=s,policySha256=p,maxQuoteAgeMs=250)
    out=[]
    older=None
    for i,row in enumerate(rows):
        # No emitter/consumer helpers or pre-authored JSON from the producer;
        # the reflection host observed the genuine old authority independently.
        assert not any(x in row["snapshotBase64"] for x in "+<>&")
        body=dict(schemaVersion=1,scope=scope,sequence=i,previousObservationSha256=older)|row
        older=sha(compact(body))
        out.append(boxed(compact(dict(observation=body,observationSha256=older))))
    return b"".join(out), older


def call(argv,**params):
    return subprocess.run(argv,capture_output=True,timeout=15,**params)


def successful(result):
    assert (result.returncode,result.stderr)==(0,b""),result
    return result.stdout


def producer(branch,*files):
    return ["dotnet",EMITTER,"capture-sequenced-control",branch,*(files or FILES)]


def consumer(branch,digest=None):
    return [sys.executable,"-I",INSPECT,branch,digest or BRANCHES[branch][1]]


def no_state(result):
    assert (result.returncode,result.stdout,result.stderr)==(1,b"",view.ISSUE),result


def run_pipeline(branch):
    with subprocess.Popen(producer(branch),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL) as source:
        try:
            result=call(consumer(branch),stdin=source.stdout)
            source.stdout.close()
            assert source.wait(timeout=8)==0 and not source.stderr.read()
            return successful(result)
        finally:
            if source.poll() is None:
                source.kill()
                source.wait()


def fragmented_verified(branch,raw):
    with subprocess.Popen(consumer(branch),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                         bufsize=0) as c:
        try:
            for i in range(0,len(raw),137):
                piece=raw[i:i+137]
                assert c.stdin.write(piece)==len(piece)
            # Complete input is physically present, but the writer edge is not EOF.
            assert not select.select([c.stdout,c.stderr],[],[],.20)[0] and c.poll() is None
            stdout,stderr=c.communicate(timeout=6)
            assert c.returncode==0 and not stderr
            return stdout
        finally:
            if c.poll() is None:
                c.kill()
                c.wait()


def inspect_stalled(raw,branch,pin):
    result=[]
    ready=threading.Event()
    read,write=os.pipe()
    def writer():
        try:
            rest=memoryview(raw)
            while rest: rest=rest[os.write(write,rest):]
            ready.set()
        except OSError as ex:
            result.append(ex)
        # Deliberately do not close the otherwise clean writer.
    t=threading.Thread(target=writer,daemon=True)
    t.start()
    try:
        start=time.monotonic()
        try:
            view.inspect(read,branch,pin,lambda:None,seconds=.65)
        except ValueError:
            assert ready.is_set() and time.monotonic()-start >= .6
        else:
            raise AssertionError("Accepted a complete exact prefix without physical EOF")
        assert os.get_blocking(read)
    finally:
        os.close(read)
        t.join(1)
        os.close(write)
    assert not result and not t.is_alive()


def drain_raw_result(branch,stream,delivered):
    for sig in (signal.SIGINT,signal.SIGTERM):
        with subprocess.Popen(consumer(branch),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              pipesize=4096,bufsize=0) as c:
            try:
                incoming=memoryview(stream)
                while incoming: incoming=incoming[c.stdin.write(incoming):]
                c.stdin.close()
                available=array.array("i",[0])
                until=time.monotonic()+5
                while time.monotonic()<until:
                    fcntl.ioctl(c.stdout.fileno(),termios.FIONREAD,available,True)
                    if available[0]==4096: break
                    assert c.poll() is None
                    time.sleep(.02)
                assert available[0]==4096
                c.send_signal(sig)
                assert c.wait(timeout=4)==128+sig and not c.stderr.read()
                prefix=c.stdout.read()
                assert delivered.startswith(prefix) and 0<len(prefix)<len(delivered)
            finally:
                if c.poll() is None:
                    c.kill()
                    c.wait()


def verify(work):
    for name in ("Egm.Replay.dll","Egm.Snapshot.dll"):
        assert (EMITTER.parent/name).read_bytes()==(REPLAY.parent/name).read_bytes()
    assert REPLAY.stat().st_size<=2_097_152
    assert sha(successful(call(["dotnet",EMITTER,"capture",*FILES])))==SAFE_OLD_RECEIPT
    old=call(["dotnet",REPLAY,"snapshot-pipe",FILES[0],"--scenario",FILES[1],"--policy",FILES[2],"--max-quote-age-ms","250"])
    assert old.returncode==0 and old.stderr==ORIGINAL_NATIVE_DIAGNOSTICS and sha(old.stdout)==SAFE_OLD_PIPE
    reference=oracle_build(work)
    data={}
    report={}
    rows={}
    for branch,(size,wire_hash,head,risk) in BRANCHES.items():
        vals=list(map(json.loads,successful(call(["dotnet",reference,branch,*FILES])).splitlines()))
        witness,computed_head=encode_oracle(vals,branch)
        assert len(vals)==14 and len(witness)==size and sha(witness)==wire_hash and computed_head==head
        assert vals[-1]["terminalRiskSha256"]==risk
        stream=successful(call(producer(branch),env=os.environ|{"TZ":"Pacific/Honolulu"}))
        assert stream==witness
        displayed=run_pipeline(branch)
        data[branch]=stream
        report[branch]=json.loads(displayed)
        rows[branch]=[json.loads(w)["observation"] for w in parts(stream)]
        proof=report[branch]
        assert proof["transcriptSha256"]==wire_hash and proof["terminalNativeRiskSha256"]==risk
        assert proof["syntheticOnly"] and proof["historicalOnly"] and proof["physicalEofVerified"] and proof["completeFixture"]
        assert not any(proof[k] for k in ("current","controlsAvailable","authenticatedSource","producerExitVerified"))
        assert len(proof["observations"])==14
        assert [x["sequence"] for x in proof["observations"]]==list(range(14))
        assert [x["revision"] for x in proof["observations"]]==[0,1,2,3,3,4,5,6,7,8,9,10,11,12]
        assert fragmented_verified(branch,stream)==displayed
        probed=call(["dotnet",reference,"spy",branch,*FILES])
        assert probed.returncode==0 and probed.stdout==stream and probed.stderr.decode().splitlines()==[
            "advance:1","advance:2","advance:3","fixtureControl:3",*[f"advance:{i}" for i in range(4,12)],"complete:12"]
        if branch=="drain":
            inspect_stalled(stream,branch,wire_hash)
            drain_raw_result(branch,stream,displayed)

    # New seq4 asserts actual type at the same embedded v1 revision; later v1
    # reconvergence must never erase the selected branch identity/risk.
    pa,dr=rows["pause"],rows["drain"]
    assert pa[3]["snapshotBase64"]==pa[4]["snapshotBase64"]==dr[3]["snapshotBase64"]==dr[4]["snapshotBase64"]
    assert pa[4]["entryMode"]=="paused" and not pa[4]["workingOrder"]["cancelPending"]
    assert dr[4]["entryMode"]=="draining" and dr[4]["workingOrder"]["cancelPending"]
    assert pa[5]["snapshotBase64"]!=dr[5]["snapshotBase64"] and pa[6]["snapshotBase64"]==dr[6]["snapshotBase64"]
    assert pa[13]["snapshotBase64"]==dr[13]["snapshotBase64"]
    assert pa[13]["terminalRiskSha256"]!=dr[13]["terminalRiskSha256"]
    assert report["pause"]["observations"][5]["nativeAction"]["outcome"]=="accepted"
    assert report["drain"]["observations"][5]["nativeAction"]["reason"]=="alreadyPending"
    assert report["drain"]["observations"][6]["nativeStep"]["fill"]==dict(orderId="B",side="buy",units=1)

    normal=list(parts(data["drain"]))
    alternate=list(parts(data["pause"]))
    invalid=[
        b"",data["drain"][:-1],data["drain"]+b"x",data["pause"],old.stdout,
        b"".join(boxed(p) for p in (normal[:6]+alternate[6:])),  # real reconvergent r5/tail
        b"".join(boxed(p) for p in (normal[:4]+normal[5:])),
        b"".join(boxed(p) for p in (normal[:4]+normal[3:4]+normal[5:])),
        b"".join(boxed(p) for p in (normal[:3]+[normal[4],normal[3]]+normal[5:])),
        struct.pack(">I",4097)+data["drain"][4:],
    ]
    # Rewrite whole suffix with internally consistent hashes and branch labels
    # from genuine opposite typed data. An old terminal wire match cannot help.
    changed=[]
    previous=None
    for i,raw in enumerate(normal):
        material=json.loads(raw)["observation"]
        if i>=6:
            other=pa[i]
            material.update(entryMode=other["entryMode"],workingOrder=other["workingOrder"])
        material["previousObservationSha256"]=previous
        previous=sha(compact(material))
        changed.append(boxed(compact(dict(observation=material,observationSha256=previous))))
    splice=b"".join(changed)
    invalid.append(splice)
    last=json.loads(normal[-1])["observation"]
    last["terminalRiskSha256"]=pa[-1]["terminalRiskSha256"]
    forged_final=b"".join(boxed(x) for x in normal[:-1])+boxed(compact(
        dict(observation=last,observationSha256=sha(compact(last)))))
    invalid.append(forged_final)
    for raw in invalid:
        no_state(call(consumer("drain"),input=raw))
    no_state(call(consumer("drain",sha(splice)),input=splice))
    no_state(call(consumer("drain",BRANCHES["pause"][1]),input=data["pause"]))
    for candidate in (splice,forged_final,b"".join(boxed(p) for p in normal[:6]+alternate[6:])):
        try:
            view.structural(candidate,"drain")
        except ValueError:
            pass
        else:
            raise AssertionError("Coherently relabeled or mixed branch survived structure")
    # Accept an actual pipe, not a seekable artifact that might be replaced.
    detached=work/"ordinary file not a pipe"
    detached.write_bytes(data["drain"])
    with detached.open("rb") as source:
        no_state(call(consumer("drain"),stdin=source))
    for output_descriptor in ("stdout","stderr"):
        r,w=os.pipe()
        try:
            for cmd in (consumer("drain"),[sys.executable,"-I",INSPECT,"bad-scope"]):
                if output_descriptor=="stdout": described={"stdout":w,"stderr":subprocess.PIPE}
                else: described={"stdout":subprocess.PIPE,"stderr":w}
                denied=subprocess.run(cmd,stdin=r,timeout=3,**described)
                assert denied.returncode==1 and not denied.stdout and not denied.stderr
            os.set_blocking(r,False)
            try:
                os.read(r,1)  # no output was looped into the source pipe
            except BlockingIOError:
                pass
            else:
                raise AssertionError("Miswired reader injected bytes")
        finally:
            os.close(w)
            os.close(r)
    changed_final=work/"malformed final row"
    changed_final.write_bytes(FILES[0].read_bytes()+b'{"schedule":"future"}\n')
    rejected=call(producer("drain",changed_final,*FILES[1:]))
    assert (rejected.returncode,rejected.stdout,rejected.stderr)==(1,b"",EMITTER_ISSUE)
    rejected=call(["dotnet",reference,"spy","drain",changed_final,*FILES[1:]])
    assert (rejected.returncode,rejected.stdout,rejected.stderr)==(1,b"",b"refused\n")
    alias=work/"quote alias"
    alias.symlink_to(FILES[0])
    rejected=call(producer("drain",alias,*FILES[1:]))
    assert rejected.returncode==1 and rejected.stdout==b"" and rejected.stderr==EMITTER_ISSUE
    REPORT.write_bytes(compact(dict(schemaVersion=1,kind="syntheticSequencedControlComparison",profiles=report),sort=True)+b"\n")


with TemporaryDirectory(prefix="sequenced-control-verify-") as temp:
    verify(Path(temp))
print("PASS: source-bound control observation sequence, distinct native risks across reconvergent cursors, physical EOF with no partial state")
