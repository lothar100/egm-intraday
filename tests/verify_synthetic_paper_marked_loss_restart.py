#!/usr/bin/env python3
"""Verify actual fresh-process native restart with checkpoints at physical quote and action cuts."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

LOSS = Path(sys.argv[1]).resolve()
REPORT = Path(sys.argv[2])
ROOT = Path(__file__).resolve().parents[1]
FILES = tuple(ROOT/"fixtures"/f"synthetic-paper-marked-loss-{name}" for name in
              ("plan-v1.json", "quotes-v1.jsonl", "scenario-v1.json"))
PINS = ("27a10ba3563dce63b45e60430a545d45c018716109b8420e10bce86ab1c0ceae",
        "16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2",
        "80ef7ff7eeb6dee4deba122e1bad139c7585bc7ab2b82f038e98eb4ec9c0ab1c")
FULL = "8e3bbb6402247d7993531b0ff0dbb381839a25e3413da2dbe4de1e61609bcfe9"
REFUSED = b"Synthetic marked-loss rehearsal refused: invalid or unavailable fixture evidence.\n"
QUOTE, ACTION = "beforeActionsAtQuote", "afterNativeAction"
ROOT_CUT = (QUOTE, "3", "2")
PREFIX_ROOT = ("nativeQuote:1","nativeAction:1","nativeQuote:2","nativeAction:2","nativeQuote:3","nativeDrain:3")
DOMAIN = "egm-synthetic-marked-loss-native-prefix-v1"


def sha(value):
    return hashlib.sha256(value).hexdigest()


def wire(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True).encode()


def invoke(dll,*args,tz="UTC"):
    return subprocess.run(["dotnet",dll,*args], check=False, capture_output=True, timeout=8,
                          env=os.environ|{"TZ":tz})


def cmd(mode, cut=(), *, inputs=FILES, pins=PINS, receipt=None, pin=None, tz="UTC"):
    args = [str(x) for pair in zip(inputs,pins,strict=True) for x in pair]
    if receipt is not None:
        return invoke(LOSS, mode, *args, *cut, receipt, pin, tz=tz)
    return invoke(LOSS, mode, *args, *cut, tz=tz)


def passed(r):
    assert (r.returncode,r.stderr) == (0,b""), r
    return r.stdout


def refused(r):
    assert (r.returncode,r.stdout,r.stderr) == (1,b"",REFUSED), r


def syntax(r):
    assert r.returncode == 2 and not r.stdout and r.stderr.startswith(b"Usage:"),r


def trace(r):
    return tuple(r.stderr.decode().splitlines())


def same_prefix(result, checkpoint, whole):
    """Reconstruct the documented exact prefix independently from legacy full native output."""
    quote_count, action_count = checkpoint["nativeQuoteCount"], checkpoint["nativeActionCount"]
    assert quote_count == checkpoint["boundary"]["quoteLine"] and action_count == checkpoint["boundary"]["afterActions"]
    assert whole["quotes"][quote_count-1]["cut"]["quote"] == checkpoint["currentQuote"]
    assert result["recovered"] == checkpoint
    new = result["continuation"]
    assert new["nativeCompleted"] and not checkpoint["nativeCompleted"]
    assert new["quotes"] == whole["quotes"][quote_count:] and new["actions"] == whole["actions"][action_count:]
    history = result["historicalReplay"]
    assert history == dict(quoteCount=quote_count,actionCount=action_count,
                           nativeDrainCalls=checkpoint["nativeDrainCalls"])
    assert (checkpoint["nativeDrainCalls"] + new["nativeDrainCalls"]) == whole["actualNativeDrainCalls"]
    assert result["firstStop"] == whole["firstStop"] and result["terminal"] == whole["terminal"]
    assert all(result[k] is False for k in ("externalExactlyOnce","durabilityVerified","tradingAuthority","maximumLossGuaranteed"))
    prefix = dict(domain=DOMAIN,pins=checkpoint["pins"],boundary=checkpoint["boundary"],
                  currentQuote=checkpoint["currentQuote"],value=checkpoint["value"],firstStop=checkpoint["firstStop"],
                  quotes=whole["quotes"][:quote_count],actions=whole["actions"][:action_count])
    assert checkpoint["nativePrefixSha256"] == sha(wire(prefix))
    assert result["checkpointSha256"] == sha(wire(checkpoint)+b"\n")


def save(work, name, raw):
    path = work/name
    path.write_bytes(raw)
    return path


def material(work,name,quoted=None,actions=None,stop=None):
    folder = work/name
    folder.mkdir(mode=0o700)
    quotes = FILES[1].read_bytes() if quoted is None else quoted
    scenario = json.loads(FILES[2].read_bytes())
    scenario["quoteSha256"] = sha(quotes)
    if actions is not None:
        scenario["actions"] = actions
    sb = wire(scenario)+b"\n"
    plan = json.loads(FILES[0].read_bytes())
    plan.update(quoteSha256=sha(quotes),scenarioSha256=sha(sb))
    if stop is not None:
        plan["lossStop"] = stop
    raw = (wire(plan)+b"\n",quotes,sb)
    return tuple(save(folder,"input"+str(i),v) for i,v in enumerate(raw)),tuple(map(sha,raw))


def spy(work):
    folder = work/"separate native continuation observer"
    folder.mkdir(mode=0o700)
    tested = folder/"tested"
    tested.mkdir(mode=0o700)
    for name in (LOSS.name,"Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(LOSS.parent/name,tested/name)
    (folder/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
                                       "<auditSources><clear /></auditSources></configuration>\n")
    (folder/"TraceRecovery.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
        '<Reference Include="Egm.PaperLossStopEvidence"><HintPath>tested/Egm.PaperLossStopEvidence.dll</HintPath></Reference>'
        '</ItemGroup></Project>\n')
    (folder/"Program.cs").write_text("""
using System;
using System.IO;
using System.Reflection;
var type = Assembly.Load("Egm.PaperLossStopEvidence").GetType("Egm.PaperLossStopEvidence.LossStopRehearsal")!;
var method = type.GetMethod("WriteRestartCaptured", BindingFlags.NonPublic | BindingFlags.Static)!;
var p = new[] { args[3], args[4], args[5] };
try
{
    method.Invoke(null, new object[] {File.ReadAllBytes(args[0]), File.ReadAllBytes(args[1]), File.ReadAllBytes(args[2]), p,
        args[6], args[7], args[8], args.Length == 11 ? File.ReadAllBytes(args[9]) : null,
        args.Length == 11 ? args[10] : null, Console.OpenStandardOutput(),
        (Action<string, int>)((phase, n) => Console.Error.WriteLine(phase + ":" + n))});
    return 0;
}
catch (TargetInvocationException)
{
    Console.Error.WriteLine("refused");
    return 1;
}
""")
    r = subprocess.run(["dotnet","build","-c","Release","--configfile","NuGet.Config",
                        "-p:NuGetAudit=false","-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],
                       cwd=folder,check=False,capture_output=True,timeout=40)
    assert r.returncode == 0,r
    rel = folder/"bin/Release/net10.0"
    for name in ("Egm.Replay.dll","Egm.Snapshot.dll"):
        shutil.copyfile(tested/name,rel/name)
    return rel/"TraceRecovery.dll"


def main(work):
    assert tuple(sha(path.read_bytes()) for path in FILES) == PINS
    full_raw = passed(cmd("rehearse"))
    assert sha(full_raw) == FULL
    whole = json.loads(full_raw)
    trace_dll = spy(work)
    a2 = (ACTION,"2","2")
    first = (QUOTE,"1","0")
    q2 = (QUOTE,"2","1")
    q4 = (QUOTE,"4","2")
    stale = (QUOTE,"5","3")
    final_before = (QUOTE,"11","12")
    final_after = (ACTION,"11","13")

    checkpoints = {}
    for i,cut in enumerate((a2,ROOT_CUT,first,q2,q4,stale,final_before,final_after)):
        raw = passed(cmd("checkpoint",cut))
        assert raw == passed(cmd("checkpoint",cut,tz="America/New_York"))
        checkpoint = json.loads(raw)
        assert checkpoint["boundary"] == {"phase": cut[0],"quoteLine": int(cut[1]),"afterActions":int(cut[2])}
        assert checkpoint["kind"] == "syntheticPaperMarkedLossCheckpoint"
        assert checkpoint["historicalOnly"] and "terminal" not in checkpoint and not checkpoint["nativeCompleted"]
        assert checkpoint["pins"] == whole["pins"]
        path = save(work,f"cut {i}.json",raw)
        continued = passed(cmd("resume",cut,receipt=path,pin=sha(raw)))
        result = json.loads(continued)
        same_prefix(result,checkpoint,whole)
        checkpoints[cut] = (path,sha(raw),checkpoint,continued)

    p,pin,root,receipt = checkpoints[ROOT_CUT]
    earlier = checkpoints[a2][2]
    assert pin == "066942f63974566c6eda83a274612d1f6352136f719432ad52a80cdaefd0cb32"
    assert checkpoints[a2][1] == "6d051bac24064a92cb1d8ad4cc207e501a570dac0de83c71ca144dc7fbdc0060"
    assert earlier["nativePrefixSha256"] != root["nativePrefixSha256"]
    assert earlier["value"]["bookedGrossCash"] == root["value"]["bookedGrossCash"] == "-303"
    assert earlier["value"]["markedGrossTradingResult"] == "-3"
    assert earlier["value"]["position"]["entryControl"] == "open" and earlier["firstStop"] is None
    assert earlier["value"]["position"]["working"]["cancelPending"] is False
    assert root["value"]["markedGrossTradingResult"] == "-21"
    position = root["value"]["position"]
    assert (position["heldUnits"],position["contingentBuyUnits"],position["entryControl"]) == (3,2,"draining")
    assert position["working"]["cancelPending"] is True and root["nativeDrainCalls"] == 1
    result = json.loads(receipt)
    assert result["historicalReplay"]["nativeDrainCalls"] == 1 and result["continuation"]["nativeDrainCalls"] == 0
    a = result["continuation"]["actions"]
    assert a[0]["id"] == "inflight-fill" and a[0]["fill"]["units"] == 1
    assert a[0]["immediatelyAfterNativeAction"]["working"]["outstanding"] == 1
    assert a[3]["id"] == "confirm-old" and a[3]["immediatelyAfterNativeAction"]["working"] is None
    assert a[4]["reason"] == "entriesDraining" and a[4]["id"] == "under-cap-retry"
    assert result["terminal"]["value"]["markedGrossTradingResult"] == "-34"
    assert json.loads(checkpoints[a2][3])["continuation"]["nativeDrainCalls"] == 1
    assert checkpoints[stale][2]["value"]["markedGrossTradingResult"] is None
    assert checkpoints[stale][2]["value"]["position"]["heldUnits"] == 4
    assert checkpoints[stale][2]["value"]["position"]["working"]["cancelPending"]
    fa = json.loads(checkpoints[final_after][3])
    assert fa["continuation"] == dict(quotes=[],actions=[],nativeDrainCalls=0,nativeCompleted=True)
    assert fa["terminal"]["value"]["position"]["heldUnits"] == 0

    observed_cut = invoke(trace_dll,*FILES,*PINS,*ROOT_CUT)
    assert (observed_cut.returncode,observed_cut.stdout,trace(observed_cut)) == (0,p.read_bytes(),PREFIX_ROOT)
    observed = invoke(trace_dll,*FILES,*PINS,*ROOT_CUT,p,pin)
    assert observed.returncode == 0 and observed.stdout == receipt
    cut_trace = trace(observed)
    assert cut_trace[:len(PREFIX_ROOT)+3] == PREFIX_ROOT+("checkpointVerified:2","nativeQuote:4","nativeAction:3")
    assert cut_trace[-1] == "nativeComplete:13" and cut_trace.count("nativeDrain:3") == 1
    fpath,fpin,_,full_tail = checkpoints[final_after]
    partial = invoke(trace_dll,*FILES,*PINS,*final_after)
    assert (partial.returncode,partial.stdout,trace(partial)[-1]) == (0,fpath.read_bytes(),"nativeAction:13")
    fdone = invoke(trace_dll,*FILES,*PINS,*final_after,fpath,fpin)
    assert fdone.returncode == 0 and fdone.stdout == full_tail
    assert trace(fdone)[-3:] == ("nativeAction:13","checkpointVerified:13","nativeComplete:13")

    refused(cmd("resume",ROOT_CUT,receipt=p,pin="0"*64))
    reused = invoke(trace_dll,*FILES,*PINS,*ROOT_CUT,p,"0"*64)
    assert (reused.returncode,reused.stdout,trace(reused)) == (1,b"",("refused",))
    for bad in ((QUOTE,"3","3"),(ACTION,"3","2"),(ACTION,"11","12"),(QUOTE,"12","13")):
        refused(cmd("checkpoint",bad))
        no_walk = invoke(trace_dll,*FILES,*PINS,*bad)
        assert (no_walk.returncode,no_walk.stdout,trace(no_walk)) == (1,b"",("refused",))
    for bad in (("afterNativeFill","2","2"),(QUOTE,"03","2"),(QUOTE,"+3","2"),(QUOTE,"3","02"),
                (QUOTE,"129","2"),(ACTION,"2","0"),(QUOTE,"3","-1")):
        syntax(cmd("checkpoint",bad))
    for i, (section,key,value) in enumerate((
        (("value",),"bookedGrossCash","-302"),(("value",),"markedGrossTradingResult","-20"),
        (("value","position","working"),"cancelPending",False),(("value","position","working"),"outstanding",1),
        (("value","position"),"entryControl","open"),((),"firstStop",None),(("firstStop","cut"),"afterActions",1),
        ((),"nativePrefixSha256","f"*64),((),"nativeCompleted",True),(("boundary",),"phase",ACTION),
    )):
        changed = deepcopy(root)
        obj = changed
        for part in section:
            obj = obj[part]
        obj[key] = value
        raw = wire(changed)+b"\n"
        bad = save(work,f"coherently repinned {i}.json",raw)
        refused(cmd("resume",ROOT_CUT,receipt=bad,pin=sha(raw)))
        probed = invoke(trace_dll,*FILES,*PINS,*ROOT_CUT,bad,sha(raw))
        assert (probed.returncode,probed.stdout,trace(probed)) == (1,b"",PREFIX_ROOT+("refused",)),probed
    for i, raw in enumerate((checkpoints[a2][0].read_bytes(),checkpoints[q4][0].read_bytes(),
                            p.read_bytes().rstrip(b"\n"),p.read_bytes()+b"\n",b'{"schemaVersion":1,"schemaVersion":1}\n')):
        wrong = save(work,f"canonicality and position {i}.json",raw)
        refused(cmd("resume",ROOT_CUT,receipt=wrong,pin=sha(raw)))
        probed = invoke(trace_dll,*FILES,*PINS,*ROOT_CUT,wrong,sha(raw))
        assert (probed.returncode,probed.stdout,trace(probed)) == (1,b"",PREFIX_ROOT+("refused",)),probed
    fifo = work/"not a checkpoint"
    os.mkfifo(fifo)
    refused(cmd("resume",ROOT_CUT,receipt=fifo,pin=pin))
    alias = work/"alias"
    alias.symlink_to(p)
    refused(cmd("resume",ROOT_CUT,receipt=alias,pin=pin))
    for name,raw in (("empty",b""),("oversize",b"x"*8193)):
        refused(cmd("resume",ROOT_CUT,receipt=save(work,name,raw),pin=sha(raw)))

    qbytes = FILES[1].read_bytes()
    invalid_inputs,invalid_pins = material(work,"malformed later observation",quoted=qbytes+b'{bad}\n')
    refused(cmd("checkpoint",ROOT_CUT,inputs=invalid_inputs,pins=invalid_pins))
    refused(cmd("resume",ROOT_CUT,inputs=invalid_inputs,pins=invalid_pins,receipt=p,pin=pin))
    for extra in ((),(p,pin)):
        no_native = invoke(trace_dll,*invalid_inputs,*invalid_pins,*ROOT_CUT,*extra)
        assert (no_native.returncode,no_native.stdout,trace(no_native)) == (1,b"",("refused",)),no_native
    tail = json.loads(qbytes.splitlines()[-1])
    tail.update(sequence=12,eventAtUtc="2026-01-05T14:30:11.95Z",receivedAtUtc="2026-01-05T14:30:12Z",
                marketStatus="halted")
    tail_inputs,tail_pins = material(work,"valid changed later observation",quoted=qbytes+wire(tail)+b"\n")
    refused(cmd("resume",ROOT_CUT,inputs=tail_inputs,pins=tail_pins,receipt=p,pin=pin))
    no_suffix = invoke(trace_dll,*tail_inputs,*tail_pins,*ROOT_CUT,p,pin)
    assert (no_suffix.returncode,no_suffix.stdout,trace(no_suffix)) == (1,b"",PREFIX_ROOT+("refused",)),no_suffix
    stale_flat_cut = (QUOTE,"12","13")
    raw = passed(cmd("checkpoint",stale_flat_cut,inputs=tail_inputs,pins=tail_pins))
    real_flat = json.loads(raw)
    assert real_flat["currentQuote"]["result"] == "marketHalted"
    assert real_flat["value"]["position"]["heldUnits"] == 0 and real_flat["value"]["markedGrossTradingResult"] == "-34"

    rows = [json.loads(x) for x in qbytes.splitlines()[:2]]
    rows[1].update(bid=80,ask=100)
    actions = [dict(line=1,type="submit",id="seed",orderId="B",side="buy",units=1),
               dict(line=2,type="fill",id="fill",orderId="B",units=1),
               dict(line=2,type="fill",id="fill",orderId="B",units=1),
               dict(line=2,type="submit",id="second",orderId="X",side="buy",units=1)]
    ins,ips = material(work,"one-row post-fill split",quoted=b"".join(wire(x)+b"\n" for x in rows),actions=actions,stop="20")
    alt_whole = json.loads(passed(cmd("rehearse",inputs=ins,pins=ips)))
    alt_raw = passed(cmd("checkpoint",a2,inputs=ins,pins=ips))
    alt = json.loads(alt_raw)
    assert alt["nativeDrainCalls"] == 1 and alt["firstStop"]["cut"]["phase"] == "afterNativeFill"
    ap = save(work,"true same-row checkpoint.json",alt_raw)
    pp = sha(alt_raw)
    alt_resumed = passed(cmd("resume",a2,inputs=ins,pins=ips,receipt=ap,pin=pp))
    cont = json.loads(alt_resumed)
    same_prefix(cont,alt,alt_whole)
    assert not cont["continuation"]["quotes"]
    kept = cont["continuation"]["actions"]
    assert [a["outcome"] for a in kept] == ["duplicate","rejected"]
    assert kept[0]["fill"] is kept[0]["afterFill"] is None
    assert cont["terminal"]["value"]["bookedGrossCash"] == "-100" and kept[1]["reason"] == "entriesDraining"
    cuts_taken = invoke(trace_dll,*ins,*ips,*a2)
    assert trace(cuts_taken) == ("nativeQuote:1","nativeAction:1","nativeQuote:2","nativeAction:2","nativeDrain:2")
    restarted = invoke(trace_dll,*ins,*ips,*a2,ap,pp)
    assert restarted.returncode == 0 and restarted.stdout == alt_resumed
    assert trace(restarted) == trace(cuts_taken)+("checkpointVerified:2","nativeAction:3","nativeAction:4","nativeComplete:4")
    REPORT.write_bytes(receipt)
    print("PASS: actual marked-loss historical cuts, exact checkpoint binding, no premature native work, and real continuation")


with tempfile.TemporaryDirectory(prefix="native-marked-loss-restart-") as temp:
    main(Path(temp))
