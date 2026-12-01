"""Opt-in focused physical parity and independently authored native account-cap oracle."""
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
FIX=ROOT/"fixtures/synthetic-two-symbol-native-account-cap-v1"
PROFILES={
    "original":([("plan.json","ea1dfc72983fa400d2384125c2f91c191d00ddbb97df8ecac309bc17fb0ddfd0"), ("quotes-a.jsonl","4b1d2e08e868eedb4f944e26784cacc6e735642660a8eee4fc865eb8e496142b"), ("quotes-b.jsonl","f76efd94060d6361c3c6d69daea9a70390ada0c7184753812337563fd06b5bbc"), ("ordered-actions.json","2d8882b43cc81fae52ce59896064075082456825e9660f608d1c12b6bc11ca1e")],("SYNTH-A","SYNTH-B"),"lexicalDeclaredRoleOrder"),
    "nonlexical":([("plan.json","6915c5e7c47f78cc0ed3faee7a3bbc101f2ddcff1cead83f4e949f1c80a32791"), ("quotes-a.jsonl","0c82bd7f9d57f28bd017def7ff2483e9aa7ef836289d8bd3b361b80338a62287"), ("quotes-b.jsonl","681f1909174c5cd0c8fea51a129ff7d599cf74b32ff1d321c79a669775b30a1e"), ("ordered-actions.json","2f27e71a9aa748e873b37069a8fb049c2793e50e5cb0a1e36bd20b01f345493d")],("SYNTH-Z","SYNTH-G"),"nonLexicalDeclaredRoleOrder"),
}
OLD=[
    ("synthetic-portfolio-roster-v1.json","4d1c32386945fe2c6f92bc7463a7ea1d9b8647e124e95862b68987eed8951019"),
    ("synthetic-portfolio-truth-v1.json","2f61e12350e3117a3ec80441cfb453757ef57f30c217d755a33eb400bd094f43"),
    ("synthetic-portfolio-detail-v1.json","1a137583d07b9bdb15b988e8b33f327ed23e109e7c76d893286bd30c739def1f"),
    ("synthetic-portfolio-marks-v1.json","c01ba26fd6c3c17d70ce89cb33a689b4bc257d493719664a6d46ba9a9363417a"),
    ("synthetic-portfolio-cohorts/plan-v1.json","91f3643bf30d7a9f03729d95dce5298ee6c0ad0522d38f1d49c154a4d29defd5"),
    ("synthetic-portfolio-cohorts/native-tapes-v1.json","dac35c9a60bd08976bdc94df1721d82279f26601cc59cad8b809b79c9d97f679"),
]
OLD_SHA="80a52b60d1cd93f9948c8d83f74bb7e776fb12ce8a5efada04bbb9f91e5e36ce"
ROSTER="A1 B1 A2 A3 B2 B3 A4 B4 A5 B5 A6 B6 A7 B7 A8 A9 B8 A10 B9 B10 A11 B11 A12 B12 A13 B13".split()
FAST=[None,0,200,200,400,400,600,600,600,600,600,600,None,None,None,None,600,500,500,700,700,700,None,None,700,700]
SLOW=FAST.copy()
for k in (20,21,22,25,26):SLOW[k-1]=500
CAUSAL_TICKS=10000  # One ms in 100 ns UTC ticks.


def digest(raw):
    return sha256(raw).hexdigest()


def decode(raw):
    return json.loads(raw,parse_float=Decimal)


def args(where, inventory):
    lst=[]
    for name,h in inventory:
        p=where/name
        assert digest(p.read_bytes())==h
        lst.extend([str(p),h])
    return lst


def command(host,binary,params,out,expected=0,marker=None):
    assert host.is_absolute() and binary.is_absolute()
    with subprocess.Popen([str(host),str(binary),*params],stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True) as child:
        try:
            stdout,stderr=child.communicate(timeout=7)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate(timeout=1)
            raise
        rc=child.returncode
    assert (rc,len(stdout)<512<<10,len(stderr)<4096)==(expected,True,True)
    assert (stdout.endswith(b"\n") and not stderr) if expected==0 else (not stdout and marker in stderr)
    for suffix,b in ((".stdout",stdout),(".stderr",stderr),(".exit",f"{rc}\n".encode())):
        with out.with_suffix(suffix).open("xb") as f:f.write(b)
    return stdout


def role_native(report,symbols,high):
    fills=[]
    for ix,book in enumerate(report["nativeBooks"]):
        expected=("A" if ix==0 else "B", symbols[ix])
        assert (book["role"],book["instrument"])==expected
        end=book["end"]
        assert (end["role"],end["instrument"],end["heldUnits"],end["working"])==(
            *expected,3 if ix==0 else 2 if high else 1,None)
        raw=book["ledgerLines"]
        assert digest(("\n".join(raw)+"\n").encode())==book["ledgerSha256"]
        *actions,term=map(decode,raw)
        native_fills=[(x["id"],x["fill"]) for x in actions if x["fill"] is not None]
        assert all(x["outcome"]=="accepted" for x in actions)
        assert book["actualApplyCount"]==term["actionCount"]==len(actions)==(6 if ix==0 else 4 if high else 2)
        assert book["actualFillCount"]==term["fillCount"]==len(native_fills)==(2 if ix==0 or high else 1)
        assert term["quoteCount"]==13 and term["workingOrderId"] is None and term["position"]==end["heldUnits"]
        assert [x["index"] for x in actions]==list(range(1,len(actions)+1))
        if ix==0:
            assert [(x["line"],x["id"],x["type"]) for x in actions]==[(2,"AOpenSubmit","submit"),(3,"AOpenFill","fill"),
                (4,"AAddSubmit","submit"),(5,"AAddCancelRequest","requestCancel"),(6,"AAddPartial","fill"),(10,"AAddTerminal","confirmCancel")]
            assert actions[3]["order"]["cancelPending"] is True and actions[3]["order"]["outstanding"]==2 and actions[3]["fill"] is None
            assert actions[4]["order"]["cancelPending"] is True and actions[4]["order"]["outstanding"]==1
            assert actions[5]["order"]==dict(orderId="AADD",side="buy",original=2,filled=1,canceled=1,outstanding=0,
                lifecycle="canceled",cancelPending=False)
            assert actions[5]["position"]==3 and actions[5]["fill"] is None
        else:
            assert [(x["line"],x["id"],x["type"]) for x in actions]==(
                [(2,"BOpenSubmit","submit"),(3,"BOpenFill","fill")]+
                ([(10,"BFreshAfter","submit"),(11,"BFinalFill","fill")] if high else []))
            assert actions[0]["fill"] is None and (not high or actions[2]["fill"] is None)
        fills.extend((identity,f["orderId"],f["side"],f["units"],f["price"]) for identity,f in native_fills)
    expected=[("AOpenFill","AOPEN","buy",2,1),("AAddPartial","AADD","buy",1,1),("BOpenFill","BOPEN","buy",1,2)]
    if high:expected.append(("BFinalFill","BFINAL","buy",1,Decimal("1.95")))
    assert fills==expected


def verify(raw,profile,rola,rold,inputs):
    roster,symbols,label=PROFILES[profile]
    doc=decode(raw)
    assert doc["syntheticOnly"] is True and all(doc[k] is False for k in
        ("accountCashComputed","accountFlatnessVerified","tradingAuthority","liveRiskLimit","brokerOrderSent"))
    assert doc["roleMapping"]==label and doc["inputPins"]==[x[1] for x in roster]
    assert [(v["label"],v["instrument"],v["basisCents"],v["multiplier"]) for v in doc["roles"]]==[
        ("A",symbols[0],100,1),("B",symbols[1],200,1)]
    if profile=="nonlexical":assert symbols[1]<symbols[0] and "NONLEXICAL" in doc["scope"]["run"]
    else:assert symbols[0]<symbols[1] and "NONLEXICAL" not in doc["scope"]["run"]
    high_raw,low_raw=doc["arms"]
    audits=dict(A=rola,B=rold)
    assert [high_raw["id"],low_raw["id"]]==["equal","oneCentOver"]
    for high,arm in ((True,high_raw),(False,low_raw)):
        cap,totals=(700,FAST) if high else (699,SLOW)
        frames={x["frontier"]:x for x in arm["frames"]}
        assert list(frames)==list(range(1,27))
        assert arm["capCents"]==cap and (arm["actualApplies"],arm["actualFills"])==((10,4) if high else (8,3))
        for i,(where,gross) in enumerate(zip(ROSTER,totals,strict=True),1):
            v=frames[i]; s,c=where[0],int(where[1:]); observed=v["observation"]
            independent=audits[s][c-1]
            assert (observed["role"],observed["instrument"],observed["physicalLine"],observed["sequence"])==(
                s,symbols[0 if s=="A" else 1],c,independent["quote"]["sequence"])
            assert independent["quote"]["instrument"]==observed["instrument"]
            assert (observed["nativeVerdict"],observed["askCents"])==(
                independent["result"][0].upper()+independent["result"][1:], independent["quote"]["ask"]*100)
            after=v["after"]
            assert after["currentGrossCents"]==gross and after["currentRoomCents"]==(None if gross is None else cap-gross)
            if gross is None:assert after["aCents"] is None and after["bCents"] is None
            else:
                native_subtotals=[]
                for prefix,num in (("a",100),("b",200)):
                    book=v[prefix+"After"]
                    add=0 if book["working"] is None else book["working"]["outstanding"]
                    native_subtotals.append((book["heldUnits"]+add)*num)
                assert native_subtotals==[after["aCents"],after["bCents"]]
        origin,old,partial,unknown,dup,recover,marks,terminal,retry,offer,cancel_retry,fill,bad_price,blocked,healed=(
            frames[i] for i in (8,9,11,14,15,16,17,18,19,20,21,22,23,24,25))
        assert old["aAfter"]["heldUnits"]==2 and old["aAfter"]["working"]["cancelPending"] is True
        assert partial["aAfter"]["heldUnits"]==3 and partial["aAfter"]["working"]["outstanding"]==1
        assert all(frames[i]["decision"]["native"] is None and frames[i]["decision"]["prospectiveGrossCents"]==800
                   for i in (8,12))
        assert unknown["observation"]["nativeVerdict"]=="Ready" and unknown["bBefore"]["working"] is None
        assert unknown["aAfter"]["heldUnits"]==3 and unknown["aAfter"]["working"]["outstanding"]==1 and unknown["aAfter"]["working"]["cancelPending"] is True
        assert unknown["after"]["lastKnownGrossCents"]==600 and unknown["decision"]["native"] is None and unknown["decision"]["prospectiveGrossCents"] is None
        assert dup["observation"]["nativeVerdict"]=="Duplicate" and dup["after"]["aQuote"]["effective"]["physicalLine"]==7
        assert recover["after"]["aQuote"]["disposition"]=="currentExactScopeQuote" and recover["after"]["bQuote"]["disposition"]=="originalScopeQuoteStaleAtFrontier"
        assert marks["observation"]["askCents"]==180 and marks["decision"] is None and marks["aBefore"]==marks["aAfter"] and marks["bBefore"]==marks["bAfter"]
        proof=arm["acceptedATerminal"]
        assert (proof["scope"],proof["role"],proof["instrument"],proof["orderId"],proof["generation"],proof["releasedLeaves"])==(
            doc["scope"],"A",symbols[0],"AADD",2,1)
        assert proof["acceptedReceipt"]==terminal["decision"]["native"] and terminal["aBefore"]["working"]["outstanding"]==1
        assert terminal["aBefore"]["working"]["cancelPending"] is True and terminal["aAfter"]["heldUnits"]==3 and terminal["aAfter"]["working"] is None
        assert retry["decision"]["native"] is None and retry["decision"]["originalFrontier"]==origin["frontier"]
        assert retry["decision"]["originalDisposition"]==origin["decision"]["disposition"]=="withheldSharedCap"
        assert retry["decision"]["disposition"]=="originalConsumedProposalRetryNoApply" and retry["decision"]["prospectiveGrossCents"] is None
        assert offer["decision"]["prospectiveGrossCents"]==700 and offer["decision"]["observed"]["id"]=="BFreshAfter"
        clock=proof["terminal"]
        assert offer["observation"]["sourceTicks"]-clock["receiptTicks"]==50*CAUSAL_TICKS
        assert offer["observation"]["receiptTicks"]-clock["receiptTicks"]==100*CAUSAL_TICKS
        assert cancel_retry["decision"]["native"] is None and cancel_retry["decision"]["originalFrontier"]==terminal["frontier"]
        assert cancel_retry["decision"]["disposition"]=="originalAcceptedTerminalRetryNoCredit"
        assert cancel_retry["aBefore"]==cancel_retry["aAfter"] and cancel_retry["bBefore"]==cancel_retry["bAfter"]
        assert bad_price["observation"]["nativeVerdict"]=="Ready" and bad_price["observation"]["askCents"]==101
        assert blocked["after"]["aQuote"]["disposition"]=="nativeAskBeyondFrozenBasis" and blocked["observation"]["nativeVerdict"]=="Ready"
        assert blocked["decision"]["native"] is None and blocked["decision"]["prospectiveGrossCents"] is None
        assert healed["after"]["aQuote"]["effective"]["askCents"]==99
        if high:
            assert offer["decision"]["native"]["fill"] is None and offer["bAfter"]["working"]["outstanding"]==1 and offer["bAfter"]["heldUnits"]==1
            assert fill["observation"]["askCents"]==195 and fill["decision"]["native"]["fill"]["price"]==Decimal("1.95")
        else:
            assert offer["decision"]["native"] is None and offer["decision"]["disposition"]=="withheldSharedCap"
            assert fill["decision"]["native"] is None and fill["decision"]["disposition"]=="originBuyWasNeverAcceptedNoNativeCallback"
        role_native(arm,symbols,high)


def main():
    os.umask(0o077)
    for fam in (socket.AF_INET,socket.AF_INET6):
        try:
            with socket.socket(fam):pass
        except OSError as e:
            assert e.errno==errno.EACCES
        else:
            raise AssertionError("Expected actual IPv4/6 denial.")
    host,true,default,false,legacy,out=map(Path,sys.argv[1:])
    assert digest(legacy.read_bytes())==OLD_SHA
    same=legacy.read_bytes()
    old=["rehearse",*args(ROOT/"fixtures",OLD)]
    options={}
    for key,(pin,syms,label) in PROFILES.items():
        p=FIX/key
        cmd=args(p,pin)
        options[key]=cmd
        native=command(host,true,["rehearse-native-pair",*cmd],out/("native-"+key))
        oracle=tuple([decode(l) for l in command(host,true.with_name("Egm.Replay.dll"),
                [str(p/f"quotes-{slot}.jsonl"),"--max-quote-age-ms","250"],out/f"oracle-{key}-{slot}").splitlines()] for slot in ("a","b"))
        verify(native,key,*oracle,cmd)
        assert command(host,true,["rehearse-native-pair",*cmd],out/("repeat-"+key))==native
    for label,flavor in (("true",true),("default",default),("false",false)):
        assert command(host,flavor,old,out/("legacy-"+label))==same
        if label!="true":
            command(host,flavor,["rehearse-native-pair",*options["original"]],out/("absent-"+label),2,b"Usage:")
    n=0
    def refuse(label,argv):
        nonlocal n
        command(host,true,["rehearse-native-pair",*argv],out/("refused-"+label),1,b"refused:")
        n+=1
    for key,cmd in options.items():
        swap=cmd[:2]+[cmd[4],cmd[3],cmd[2],cmd[5]]+cmd[6:]
        refuse(key+"-swapped-paths",swap)
        refuse(key+"-swapped-and-repinned",cmd[:2]+cmd[4:6]+cmd[2:4]+cmd[6:])
        refuse(key+"-same-file-twice",cmd[:4]+[cmd[2],cmd[5]]+cmd[6:])
        malformed=out/("bad-"+key+".jsonl")
        malformed.write_bytes(Path(cmd[4]).read_bytes()+b'{"not":true}\n')
        refuse(key+"-malformed-end",cmd[:4]+[str(malformed),cmd[5]]+cmd[6:])
        refuse(key+"-malformed-and-repinned",cmd[:4]+[str(malformed),digest(malformed.read_bytes())]+cmd[6:])
    alpha=options["original"];beta=options["nonlexical"]
    refuse("mixed-real-enrolled-plan",beta[:2]+alpha[2:])
    refuse("mixed-real-enrolled-tapes",alpha[:2]+beta[2:6]+alpha[6:])
    print("Two separately enrolled role mappings; 4 real synthetic native arms, 104 paired frontiers, 36 Apply, 14 actual fills.")
    print("Both mirror 700c equality vs 699c veto, native pending leaves survive partial, actual terminal credits once, diagnostic unknown never zero.")
    print(f"{n} strict malformed or unbound-input refusals; two ordinary modes refuse new entry and all three retain exact genuine old cohort output.")
    print("No device, native live route, installer, actual account cash or authority.")


if __name__=="__main__":
    main()
