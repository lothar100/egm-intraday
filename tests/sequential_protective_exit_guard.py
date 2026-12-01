"""Bounded opt-in actual engine witness for the sealed sequential exit; never official."""
from decimal import Decimal
import errno
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
NEW=ROOT/"fixtures/synthetic-sequential-protective-exit-v1"
PIN=(
    ("plan.json","f8605a97d6f090d879d8d87360a9f5aea1b9496b0976bd31cfc8f9ad64a9d3a1"),
    ("quotes.jsonl","29e8e67be9ae37d5b4c9f6660e2f9d0db41b2a650206d066729d7b68f037000b"),
    ("common.json","70811b516fe1e9f529a359ca6adf53cbff7a1de4195e4e07d33f17c13daf26f1"),
    ("sealed-alternatives.json","dd06824cf045041e300da40220d7009c158867e8c500115f765108fc142a9ed2"),
)
OLD=(
    ("synthetic-paper-protective-limit-plan-v1.json","74711c2784addea43f67edf179fa67d7edd38da49278cc4886f4b412e6f172dd"),
    ("synthetic-paper-marked-loss-quotes-v1.jsonl","16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2"),
    ("synthetic-paper-protective-limit-scenario-v1.json","c6e6e12e8c741163aa70d562e2931296f245caca5e8932522650a5c962041799"),
    ("synthetic-paper-protective-limit-exit-v1.json","d9ceb66a3dda421d61d9bd45ad443817452e672ca170d51ad4d5d49964befdea"),
)
EXPECT={
    "partialHandoff":(8,2,3,2,"BACKUP",2,"actualBackupSellAcceptedUnfilled"),
    "ackUnavailable":(5,1,2,3,"TARGET",3,"originalTargetStillOccupiesNativeSlot"),
    "targetFullyFilled":(6,1,2,0,None,None,"noNonzeroResidualAfterOriginalTarget"),
    "wrongResidual":(6,1,2,3,None,None,"sealedOfferUnitsDoNotMatchResidual"),
    "sameRowConfirmation":(6,1,2,3,None,None,"originalTargetStillOccupiesNativeSlot"),
    "staleOffer":(6,1,2,3,None,None,"sealedOfferQuoteNonReady"),
    "expiredOffer":(6,1,2,3,None,None,"pastSealedTerminalDeadline"),
}


def digest(raw):
    return sha256(raw).hexdigest()


def parse(raw):
    return json.loads(raw,parse_float=Decimal)


def args(root, roster):
    out=[]
    for n,h in roster:
        p=root/n
        assert digest(p.read_bytes())==h
        out.extend([str(p),h])
    return out


def run(dotnet, binary, params, output, code=0, error=None):
    assert dotnet.is_absolute() and binary.is_absolute()
    with subprocess.Popen([str(dotnet),str(binary),*params],stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True) as child:
        try:
            out,err=child.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate(timeout=1)
            raise
        rc=child.returncode
    assert rc==code,(rc,len(out),err)
    assert len(out)<512<<10 and len(err)<4096
    assert (not err and out.endswith(b"\n")) if code==0 else (not out and (error is None or error in err))
    for suffix,raw in ((".stdout",out),(".stderr",err),(".exit",f"{rc}\n".encode("ascii"))):
        with output.with_suffix(suffix).open("xb") as h:h.write(raw)
    return out


def native_assertions(raw, oracle):
    doc=parse(raw)
    assert doc["syntheticOnly"] is True and all(doc[n] is False for n in
        ("tradingAuthority","venueProtectionVerified","accountFlatnessVerified","atomicOcoAssumed","brokerOrderSent"))
    assert doc["controlledRuleProof"]==dict(provenance="controlledPredicateNoNativeCall",
        equalSource="notStrictlyAfterOriginalTerminal",validMinimum="eligibleTerminalClock",
        validMaximum="eligibleTerminalClock",afterMaximum="pastSealedTerminalDeadline",
        injectedCalls=1,cannotRetakeAfterControlledFault=True)
    assert doc["firstTriggerBasis"]=="explicitFixedL4WithNativeReadyBid"
    assert (doc["targetContract"]["minimumExecutableBidCents"],doc["fallbackContract"]["minimumExecutableBidCents"])==(10000,9000)
    arms={x["id"]:x for x in doc["arms"]}
    assert tuple(arms)==tuple(EXPECT)
    native_count=fill_count=sell_count=0
    for key,arm in arms.items():
        count,sells,fills,held,order,leaves,state=EXPECT[key]
        trace=arm["applies"]
        # Reconstruct independently from the underlying canonical native ledger, not from labels.
        lines=tuple(x.encode("utf-8") for x in arm["nativeLedgerLines"])
        assert digest(b"\n".join(lines)+b"\n")==arm["nativeLedgerSha256"]
        native=[parse(x) for x in lines]
        actions,end=native[:-1],native[-1]
        assert len(actions)==count==arm["actualApplyCount"]==end["actionCount"]==len(trace)
        assert sum(x["fill"] is not None for x in actions)==fills==end["fillCount"]==arm["actualNativeFills"]
        assert sum(x["type"]=="submit" and x["side"]=="sell" and x["outcome"]=="accepted" for x in actions)==sells==arm["acceptedSellSubmits"]
        assert (end["position"],end["workingOrderId"],end["quoteCount"])==(held,order,14)
        final_slot=arm["end"]["working"]
        assert arm["end"]["heldUnits"]==held
        assert (final_slot["orderId"],final_slot["outstanding"])==(order,leaves) if final_slot else order is None
        assert arm["maximumWorkingSellSlots"]==1 and arm["actualDrainCount"]==1 and arm["outcome"]==state
        assert arm["backupAdmissionConsumed"] is (key=="partialHandoff")
        assert [x["id"] for x in trace]==[x["id"] for x in actions]
        assert [x["index"] for x in actions]==list(range(1,count+1))
        assert [(x["line"],x["type"],x["orderId"]) for x in actions[:5]]==[
             (1,"submit","ENTRY"),(2,"fill","ENTRY"),(3,"submit","TARGET"),
             (5,"requestCancel","TARGET"),(6,"fill","TARGET")]
        assert actions[1]["fill"]==dict(id="buyFill",orderId="ENTRY",side="buy",units=4,price=101)
        assert actions[2]["fill"] is None and actions[3]["fill"] is None and actions[3]["order"]["cancelPending"] is True
        assert actions[3]["order"]["outstanding"]==4 and actions[3]["position"]==4
        assert actions[4]["fill"]==dict(id="targetExecution",orderId="TARGET",side="sell",
                                         units=4 if key=="targetFullyFilled" else 1,price=102)
        observed={x["cut"]["line"]:x for x in arm["rows"]}
        assert len(observed)==14 and all(x["cut"]["quoteVerdict"]==("StaleQuote" if n==9 else "Ready") for n,x in observed.items())
        first=[x for x in arm["events"] if x["label"]=="fixedL4Drain"]
        assert len(first)==1 and first[0]["cut"]["line"]==4 and first[0]["disposition"]=="workingSellUntouched"
        assert first[0]["apply"] is None and first[0]["before"]["working"]==first[0]["after"]["working"]
        one=[x for x in arm["events"] if x["label"]=="soleSealedBackupOffer"]
        assert len(one)==1 and ((one[0]["apply"] is not None)==(key=="partialHandoff"))
        if key=="ackUnavailable":
            assert arm["targetTerminal"] is None and final_slot["cancelPending"] is True
        elif key=="targetFullyFilled":
            assert arm["targetTerminal"]["cut"]["line"]==6 and arm["targetTerminal"]["exactResidual"]==0
            assert actions[5]["line"]==7 and actions[5]["reason"]=="terminalOrder" and actions[5]["position"]==0
        else:
            assert arm["targetTerminal"]["cut"]["line"]==7 and arm["targetTerminal"]["exactResidual"]==3
            assert actions[5]["outcome"]=="accepted" and actions[5]["order"]["canceled"]==3 and actions[5]["fill"] is None
            assert observed[7]["afterActionsCoverage"]==observed[8]["afterActionsCoverage"]==observed[9]["afterActionsCoverage"]=="fixtureCoverageGapKnownHeldNoWorkingExit"
            assert observed[8]["terminalClockDiagnostic"]=="notStrictlyAfterOriginalTerminal"
        after=[x for x in actions if x["orderId"]=="BACKUP"]
        if key=="partialHandoff":
            assert [(x["line"],x["type"]) for x in after]==[(10,"submit"),(12,"fill")]
            assert after[0]["fill"] is None and after[1]["fill"]==dict(id="protectiveAtLimit",orderId="BACKUP",side="sell",units=1,price=90)
            assert final_slot["lifecycle"]=="partial" and final_slot["cancelPending"] is False
            rejected=[x for x in arm["events"] if x["disposition"]=="readyBidBelowBackupSellLimit"]
            assert len(rejected)==1 and rejected[0]["cut"]["line"]==11 and rejected[0]["apply"] is None
            duplex=[e for e in arm["events"] if e["label"] in ("exactOfferRepeat","exactCallbackRepeat")]
            assert len(duplex)==2 and all(e["apply"] is None and e["before"]==e["after"] for e in duplex)
            assert observed[13]["after"]==observed[14]["after"]==observed[12]["after"]
        else:
            assert not after
        # Separate original CLI gives physically observed quote order and readiness.
        assert [(x["cut"]["line"],x["cut"]["sequence"]) for x in arm["rows"]]==[(q["line"],q["quote"]["sequence"]) for q in oracle]
        native_count+=len(actions)
        fill_count+=fills
        sell_count+=sells
    assert (native_count,fill_count,sell_count)==(43,15,8)


def main():
    os.umask(0o077)
    for f in (socket.AF_INET,socket.AF_INET6):
        try:
            with socket.socket(f):pass
        except OSError as e:assert e.errno==errno.EACCES
        else:raise AssertionError("Expected physical IPv4/6 denial.")
    dotnet,true,default,false,legacy,out=map(Path,sys.argv[1:])
    chosen=args(NEW,PIN)
    cmd=["rehearse-sequential",*chosen]
    oracle=run(dotnet,true.with_name("Egm.Replay.dll"),[str(NEW/"quotes.jsonl"),"--max-quote-age-ms","250"],out/"true-quote-oracle")
    generated=run(dotnet,true,cmd,out/"actual-optin")
    native_assertions(generated,[parse(line) for line in oracle.splitlines()])
    assert run(dotnet,true,cmd,out/"second-optin")==generated
    oldp=["rehearse",*args(ROOT/"fixtures",OLD)]
    old=legacy.read_bytes()
    for key,flavor in (("true",true),("default",default),("false",false)):
        assert run(dotnet,flavor,oldp,out/("old-"+key))==old
        if key!="true":
            run(dotnet,flavor,cmd,out/("absent-"+key),2,b"Usage:")
    # Explicit cross-role / digest / changed co-pinned tail / physical path refusal without partial output.
    def refusal(label,values):
        run(dotnet,true,["rehearse-sequential",*values],out/("refused-"+label),1,b"refused:")
    for i in range(4):
        bad=chosen.copy()
        bad[2*i+1]="0"*64
        refusal("pin-"+str(i),bad)
    tail=out/"changed-tail.json"
    tail.write_bytes((NEW/"sealed-alternatives.json").read_bytes().replace(b'"units":3',b'"units":5',1))
    with_original=chosen[:6]+[str(tail),chosen[7]]
    refusal("altered-tail",with_original)
    with_repinned=with_original[:7]+[digest(tail.read_bytes())]
    refusal("repinned-caller",with_repinned)
    refusal("mixed-role",chosen[:6]+[chosen[0],chosen[7]])
    link=out/"link.json";link.symlink_to(NEW/"sealed-alternatives.json")
    refusal("symlink",chosen[:6]+[str(link),chosen[7]])
    print("7 independent synthetic native arms; 43 actual Apply, 7 distinct Drain, 8 accepted sell submits and 15 actual fills.")
    print("One partial handoff: true original cancel terminal, known coverage gap, one fallback, actual Bid fill, held2/working2; no second fallback.")
    print("8 strict input refusals; two ordinary modes reject the new command and preserve the authentic legacy branch byte output.")
    print("Controlled-only strict-source and one-shot fault predicate; no native gap, brokerage, readiness, release or real-account claims.")


if __name__=="__main__":
    main()
