"""Exercises the sealed candidate register through actual CLI processes, including independent adversarial reconstruction checks."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT/"ops/strategy_batch.py"
PROPOSALS = ROOT/"fixtures/synthetic-strategy-batch-v1.json"
SEAL, LEDGER, REPORT = "batch-seal.json", "evaluation-ledger.json", "selector-report.json"
BUILD = ["Egm.Replay.dll", "Egm.Snapshot.dll", "Egm.Replay.deps.json", "Egm.Replay.runtimeconfig.json"]
PINS = {"frozen": "90c3cc7678df7d30521a384fd55c60937c51df6881ee4db6215637559447282f",
        "stress": "87c017bda1d04ffd340c00996b14992c6232174deaa0548b5b59f60f1e5c6666"}


def check(ok, reason):
    if not ok:
        raise AssertionError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(obj):
    return (json.dumps(obj, separators=(",", ":"), sort_keys=True)+"\n").encode()


def key(domain, *fields):
    return digest(canonical([domain, *fields]))


def verify(dll, evidence):
    release = dll.parent
    with TemporaryDirectory() as name:
        work = Path(name)
        empty = work/"no-dotnet"; empty.mkdir()
        no_dotnet = dict(os.environ, PATH=str(empty))
        def cli(*args, nodot=False):
            return subprocess.run([sys.executable, TOOL, *args], capture_output=True, timeout=20, cwd=work,
                                  env=no_dotnet if nodot else None)

        def good(p):
            check(p.returncode == 0 and not p.stderr and p.stdout.count(b"\n") == 1, (p.returncode,p.stderr))
            return json.loads(p.stdout)

        def bad(p, why):
            check(p.returncode == 1 and not p.stdout and why in p.stderr, (why,p.returncode,p.stderr))

        def validate_scores(row, session):
            recipe = row["attempt"]["proposal"]["recipe"]
            controls = {c["constantArm"]: c["outcome"] for c in session["controls"]}
            arm = session["outcome"] if recipe == "two-ready-bids-v1" else controls[recipe]
            net, bench = arm["resolvedNet"], controls["noTrade"]["resolvedNet"]
            money = lambda n: None if n is None else format(n, ".2f")
            return dict(sessionId=session["id"], split=session["split"], selectedArm=arm["arm"], fills=arm["fillCount"],
                        attempted=arm["intent"] is not None, remainingUnits=arm["remainingUnits"], feesPaid=money(arm["feesPaid"]),
                        slippagePaid=money(arm["slippagePaid"]), cashMovement=money(arm["cashMovement"]),
                        resolvedNet=money(net), matchedNetMinusNoTrade=money(None if None in (net,bench) else net-bench))

        original = json.loads(PROPOSALS.read_bytes())
        artifacts = {}
        for case in PINS:
            sdir, dest = work/("seal-"+case), work/("ledger-"+case)
            ack = good(cli("seal", PROPOSALS, case, release, sdir, nodot=True))
            sraw = (sdir/SEAL).read_bytes(); spin = digest(sraw); b = json.loads(sraw)
            check(ack == dict(kind="batchSealed", sealSha256=spin, attempts=9, admissions=3), "seal receipt")
            check(set(p.name for p in sdir.iterdir()) == {SEAL} and sraw == canonical(b), "seal changed before evaluate")
            rows = b["attempts"]
            check(b["proposals"] == original and [r["proposal"] for r in rows] == original["proposals"] and
                  [r["rejection"] for r in rows] == [None, "duplicateRecipe", "unsupportedRecipe", "parentNotAdmitted",
                  None, None, "admissionCap", "aliasAlreadySubmitted", "attemptBudget"], "lost or misordered attempts")
            ctx = b["context"]
            check(ctx["selectorReportSha256"] == PINS[case] and ctx["releaseSha256"] ==
                  {n: digest((release/n).read_bytes()) for n in BUILD} and
                  b["batchSha256"] == key("egm.batch.v1", ctx, original), "batch identity")
            for i,r in enumerate(rows,1):
                check(r["ordinal"] == i and r["attemptId"] == key("egm.attempt.v1", b["batchSha256"], i) and
                      (r["versionSha256"] is not None) == (r["admission"] == "admitted"), "attempt ID")
                if r["versionSha256"]:
                    check(r["versionSha256"] == key("egm.strategy-version.v1", ctx, r["recipeSha256"],
                          r["parentVersionSha256"], r["proposal"]["hypothesis"]), "frozen strategy version identity")
            check(rows[1]["recipeSha256"] == rows[0]["recipeSha256"] and rows[1]["duplicateOf"] == rows[0]["versionSha256"]
                  == rows[4]["parentVersionSha256"] == rows[5]["parentVersionSha256"], "cosmetic duplicate or lost parent")
            bad(cli("seal", PROPOSALS, case, release, sdir), b"Choose a new artifact")
            bad(cli("evaluate", sdir, "0"*64, release, dest), b"External batch seal digest mismatch")
            good(cli("evaluate", sdir, spin, release, dest))
            lraw = (dest/LEDGER).read_bytes(); lpin = digest(lraw); ledger = json.loads(lraw)
            rraw = (dest/REPORT).read_bytes(); report = json.loads(rraw, parse_float=Decimal)
            check(digest(rraw) == PINS[case] and (dest/SEAL).read_bytes() == sraw and
                  ledger["evaluatedVersions"] == 2 and ledger["scorerInvocations"] == 1, "not precommitted fixed scorer")
            check([r["status"] for r in ledger["attempts"]] == ["evaluated","rejected","rejected","rejected","evaluated",
                                                              "skippedAsSealed","rejected","rejected","rejected"], "retention")
            for a,r in zip(rows,ledger["attempts"],strict=True):
                check(a == r["attempt"], "changed proposal or history")
                if r["status"] != "evaluated":
                    check(r["evaluationId"] is None and r["result"] is None, "invented job or score")
                    continue
                check(r["evaluationId"] == key("egm.evaluation.v1", spin, a["attemptId"], a["versionSha256"], PINS[case]),
                      "unbound evaluation")
                values = [validate_scores(r,s) for s in report["sessions"]]
                check(r["result"]["sessions"] == values, "outcome/fees/cash/abstentions changed")
                for split in r["result"]["splits"]:
                    v = [row for row in values if row["split"] == split["split"]]
                    omitted = [row["sessionId"] for row in v if row["matchedNetMinusNoTrade"] is None]
                    subtotal = sum(Decimal(row["matchedNetMinusNoTrade"]) for row in v if row["matchedNetMinusNoTrade"] is not None)
                    check(split["sessions"] == len(v) and split["unresolvedSessionIds"] == omitted and
                          split["bothResolved"] == len(v)-len(omitted) and split["matchedResolvedOnlySubtotal"] == format(subtotal,".2f")
                          and split["completeMatchedNet"] == (None if omitted else format(subtotal,".2f")), "wrong denominator")
            verified = good(cli("verify", dest, lpin, spin, nodot=True))
            check(verified["ledgerSha256"] == lpin and verified["sealSha256"] == spin and
                  verified["attempts"] == 9 and verified["evaluatedVersions"] == 2 and
                  not verified["rankingsComputed"], "verification receipt")
            if evidence:
                with (evidence/("strategy-batch-"+case+".json")).open("xb") as f:
                    f.write(canonical(verified))
            bad(cli("evaluate", sdir, spin, release, dest), b"Choose a new artifact")
            artifacts[case] = (sdir,spin,dest,lpin,ledger,rraw)

        sdir,spin,dest,lpin,ledger,rraw = artifacts["frozen"]
        # Give the verifier an attacker's freshly rehashed forged ledger plus the ORIGINAL independently held seal pin.
        path = dest/LEDGER
        raw = path.read_bytes()
        def forged(fn):
            clone = deepcopy(ledger)
            fn(clone)
            fraw = canonical(clone); check(fraw != raw, "ineffective mutation")
            path.write_bytes(fraw)
            bad(cli("verify", dest, digest(fraw), spin, nodot=True), b"diverges from sealed")
        forged(lambda l: l["attempts"].pop(2))
        forged(lambda l: l["attempts"].reverse())
        forged(lambda l: l["attempts"].append(l["attempts"][0]))
        forged(lambda l: l["attempts"][5].update(status="evaluated",result=l["attempts"][0]["result"]))
        forged(lambda l: l["attempts"][1]["attempt"].update(rejection=None,admission="admitted"))
        for n in ("0.00","0.06"):
            forged(lambda l: next(s for s in l["attempts"][0]["result"]["sessions"] if s["sessionId"]=="eval-halt")
                   .update(resolvedNet=n,matchedNetMinusNoTrade=n))
        forged(lambda l: l["attempts"][0]["result"]["splits"][1].update(completeMatchedNet="0.00"))
        forged(lambda l: l["attempts"][0].update(evaluationId=l["attempts"][4]["evaluationId"]))
        path.write_bytes(raw)
        report = dest/REPORT
        report.write_bytes(artifacts["stress"][5])
        bad(cli("verify", dest, lpin, spin, nodot=True), b"Invalid byte count")
        report.write_bytes(rraw); bad(cli("verify",dest,lpin,artifacts["stress"][1],nodot=True), b"seal digest mismatch")
        (dest/"extra").write_bytes(b"x")
        bad(cli("verify",dest,lpin,spin,nodot=True), b"unexpected artifact")
        (dest/"extra").unlink(); report.unlink()
        bad(cli("verify",dest,lpin,spin,nodot=True), b"unexpected artifact")
        report.write_bytes(rraw)

        # Seals recompute admission, even if a modified self-reported seal is independently rehashed.
        sraw = (sdir/SEAL).read_bytes()
        b = json.loads(sraw); b["attempts"][2]["admission"]="admitted"
        forgedseal = canonical(b); (sdir/SEAL).write_bytes(forgedseal)
        bad(cli("evaluate",sdir,digest(forgedseal),release,work/"fake-eval"),b"Sealed proposal/admission/context mismatch")
        (sdir/SEAL).write_bytes(sraw)
        changed = work/"changed-release"; changed.mkdir()
        for n in BUILD: shutil.copyfile(release/n,changed/n)
        with (changed/BUILD[0]).open("ab") as f: f.write(b"x")
        bad(cli("evaluate",sdir,spin,changed,work/"bad-build",nodot=True),b"Release differs")
        bad(cli("evaluate",sdir,spin,release,work/"no-engine",nodot=True),b"Strategy batch failed")
        check(not (work/"no-engine").exists() and not (work/"bad-build").exists() and (sdir/SEAL).read_bytes()==sraw,
              "failed evaluator produced completion or altered seal")
        # Two valid Release identities may produce precisely the same report bytes. They are different experiments:
        # an output hash is not an attestation of its producer. Try inserting the other run under the original seal.
        shutil.copyfile(release/BUILD[0], changed/BUILD[0])
        with (changed/"Egm.Replay.deps.json").open("ab") as f: f.write(b"\n")
        osdir, odd = work/"other-seal", work/"other-ledger"
        opin = good(cli("seal",PROPOSALS,"frozen",changed,osdir,nodot=True))["sealSha256"]
        otherpin = good(cli("evaluate",osdir,opin,changed,odd))["ledgerSha256"]
        good(cli("verify",odd,otherpin,opin,nodot=True))
        other = json.loads((odd/LEDGER).read_bytes())
        check((odd/REPORT).read_bytes() == rraw and opin != spin and otherpin != lpin and
              other["attempts"][0]["attempt"]["versionSha256"] != ledger["attempts"][0]["attempt"]["versionSha256"],
              "material build change did not create a distinct version")
        path.write_bytes((odd/LEDGER).read_bytes())
        bad(cli("verify",dest,otherpin,spin,nodot=True),b"diverges from sealed")
        path.write_bytes(raw)
        # Prove seal-time authority cannot be edited by replacing the proposal file; no runtime needed for empty cohorts.
        source = work/"input.json"
        for i,(updates,status) in enumerate([({"maxAttempts":0},"rejected"),({"maxAdmissions":0},"rejected"),
                ({"proposals":[dict(original["proposals"][0],disposition="skip")]},"skippedAsSealed")]):
            m = dict(original,**updates); source.write_bytes(canonical(m))
            ss,dd = work/f"s-{i}",work/f"d-{i}"
            pin = good(cli("seal",source,"frozen",release,ss,nodot=True))["sealSha256"]
            source.write_bytes(b"not even JSON")
            lp = good(cli("evaluate",ss,pin,release,dd,nodot=True))["ledgerSha256"]
            l = json.loads((dd/LEDGER).read_bytes())
            check(all(r["status"] == status and r["result"] is None for r in l["attempts"]) and
                  l["evaluatedVersions"] == l["scorerInvocations"] == 0 and not (dd/REPORT).exists(),
                  "no-job path launched evaluator or fabricated evidence")
            good(cli("verify",dd,lp,pin,nodot=True))

        # All four approved recipes may be admitted; no absolute trading cap or market threshold is inferred.
        m=dict(original,maxAdmissions=4,proposals=[dict(original["proposals"][0],alias=f"v{i}",recipe=recipe,
               parentAlias=None if i == 0 else f"v{i-1}") for i,recipe in enumerate(
                   ["fixedEntry","two-ready-bids-v1","trailingBid","noTrade"])])
        source.write_bytes(canonical(m)); ss=work/"four-s"; dd=work/"four-l"
        four=good(cli("seal",source,"stress",release,ss,nodot=True)); check(four["admissions"]==4,"missing allowed arms")
        fp=four["sealSha256"]; lp=good(cli("evaluate",ss,fp,release,dd))["ledgerSha256"]
        good(cli("verify",dd,lp,fp,nodot=True))
        rl=json.loads((dd/LEDGER).read_bytes()); rep=json.loads((dd/REPORT).read_bytes(),parse_float=Decimal)
        check(rl["scorerInvocations"]==1 and all(r["result"]["sessions"] == [validate_scores(r,s) for s in rep["sessions"]]
              for r in rl["attempts"]), "all recipe outcomes or fixed baseline")
        # Bounded malformed envelopes fail, but a forward parent is well-formed and remains in the ledger as a rejection.
        m["proposals"][0]["parentAlias"]="v3"; source.write_bytes(canonical(m))
        fs=work/"forward"; good(cli("seal",source,"stress",release,fs,nodot=True))
        check(json.loads((fs/SEAL).read_bytes())["attempts"][0]["rejection"]=="parentNotAdmitted","forward link admitted")
        for payload in [b'{"schemaVersion":1,"schemaVersion":1}',canonical(dict(original,maxAttempts=True)),
                        canonical(dict(original,proposals=original["proposals"]*4)),canonical(dict(original,extra="x"))]:
            source.write_bytes(payload); bad(cli("seal",source,"frozen",release,work/"bad-wire",nodot=True),b"Strategy batch failed")
    print("PASS: sealed candidate and parent identities, bounded admissions, no evaluator on empty, matched nullable outcomes, tamper/replay isolation")


if __name__=="__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]) if len(sys.argv)>2 else None)
