"""Reconcile pre-authored full and leave-one-block scopes against the native matched CLI."""
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "fixtures"
STUDY = FIX / "synthetic-strategy-study-v1.json"
STRESS = FIX / "synthetic-strategy-exit-stress-v1.json"
ROSTER = FIX / "synthetic-session-block-roster-v1.json"
MODE = "synthetic-paired-block-omission"
PINNED_NATIVE = {
    "frozen": "b6b9b6215356afaa86a94b852f3d0a4ec774a37801a82cac29e54313e82fc341",
    "stress": "f81e42b3eb676c88fc72400736ab0b0e3662a5bfb45cfc37b613d2fff9ab87d8",
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def pack(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()


def run(dll, *args, code=0, error=None, cwd=ROOT, tz="UTC"):
    r = subprocess.run(["dotnet", str(dll), *map(str, args)], cwd=cwd,
                       env=dict(os.environ, TZ=tz, LC_ALL="C"), capture_output=True, check=False, timeout=18)
    assert r.returncode == code, (r.args, r.returncode, r.stdout, r.stderr)
    if error is None:
        assert not r.stderr
    else:
        assert not r.stdout and error in r.stderr, (r.args, r.stdout, r.stderr)
    return r.stdout


def assert_report(dll, study, case, raw):
    native_bytes = run(dll, "strategy-matched-report", study)
    assert sha(native_bytes) == PINNED_NATIVE[case], sha(native_bytes)
    native = json.loads(native_bytes, parse_float=Decimal)
    actual = json.loads(raw, parse_float=Decimal)
    r = json.loads(ROSTER.read_bytes())
    roster = next(x for x in r["rosters"] if x["case"] == case)
    assert actual["schemaVersion"] == 1 and actual["kind"] == "syntheticPairedBlockOmission"
    assert actual["representedUtcDates"] == 1 and actual["blockBasis"] == "authoredWindowGroupsNotMarketDays"
    assert actual["syntheticOnly"] and not any(actual[k] for k in
        ("independentMarketDaysProved", "uncertaintyEstimated", "tradingAuthority", "rankingsComputed"))
    assert actual["nativeMatchedProtocol"] == native["protocol"] and actual["nativeMatchedProtocolSha256"] == native["protocolSha256"]
    assert actual["inputSha256"] == native["inputSha256"] == roster["studySha256"] == sha(study.read_bytes())
    assert actual["blocks"] == roster["blocks"]
    assert actual["normalizedRosterSha256"] == sha(pack(dict(protocol=r["protocol"],
        inputSha256=actual["inputSha256"], blocks=roster["blocks"])))
    original = study.read_text()
    snippets = re.finditer(r'"quotes"\s*:\s*(?=\[)', original)
    evidence = {}
    for x, start in zip(native["sessions"], snippets, strict=True):
        _, end = json.JSONDecoder().raw_decode(original, start.end())
        evidence[x["id"]] = sha(original[start.end():end].encode())
    joined = []
    for block in actual["blocks"]:
        for member in block["members"]:
            identifier = member["sessionId"]
            assert identifier not in joined and member["quoteEvidenceSha256"] == evidence[identifier]
            joined.append(identifier)
    assert set(joined) == set(evidence)

    def view(rows):
        missing = [identifier for identifier, amount in rows if amount is None]
        return dict(expectedWindows=len(rows), bothResolvedWindows=len(rows)-len(missing),
                    unresolvedSessionIds=missing,
                    completeNetDifference=sum(amount for _, amount in rows) if rows and not missing else None)

    scopes = actual["scopes"]
    assert len(scopes) == len(native["splits"]) == 6
    for original_split, scope in zip(native["splits"], scopes, strict=True):
        split, pair = scope["split"], scope["pair"]
        assert (split, pair) == (original_split["split"], original_split["pair"])
        cohort = []
        for item in native["sessions"]:
            if item["split"] != split:
                continue
            matched = next(x for x in item["pairs"] if x["pair"] == pair)
            cohort.append((item["id"], matched["resolvedNetDifference"]))
        full = view(cohort)
        assert scope["full"] == full == dict(expectedWindows=original_split["sessionCount"],
            bothResolvedWindows=original_split["bothResolvedSessions"], unresolvedSessionIds=original_split["unresolvedSessionIds"],
            completeNetDifference=original_split["completeNetDifference"])
        blocks = [b for b in roster["blocks"] if b["split"] == split]
        for cut, block in zip(scope["omissions"], blocks, strict=True):
            assert cut["blockId"] == block["id"]
            ids = {m["sessionId"] for m in block["members"]}
            omit_rows = [e for e in cohort if e[0] in ids]
            retain_rows = [e for e in cohort if e[0] not in ids]
            omitted, retained = view(omit_rows), view(retain_rows)
            assert cut["omitted"] == omitted and cut["retained"] == retained
            assert omitted["expectedWindows"] + retained["expectedWindows"] == full["expectedWindows"]
            assert omitted["bothResolvedWindows"] + retained["bothResolvedWindows"] == full["bothResolvedWindows"]
            assert set(omitted["unresolvedSessionIds"]) | set(retained["unresolvedSessionIds"]) == set(full["unresolvedSessionIds"])
            a, b = full["completeNetDifference"], retained["completeNetDifference"]
            assert cut["fullMinusRetained"] == (None if a is None or b is None else a-b)
            if not retain_rows:
                assert cut["reconciliation"] == "noRetainedContrast" and b is None
            elif a is None:
                assert cut["reconciliation"] == "fullContrastUnresolved" and cut["fullMinusRetained"] is None
            elif not omit_rows:
                assert cut["reconciliation"] == "noObservedWindowsOmitted"
                assert b == a and cut["fullMinusRetained"] == 0 and omitted["completeNetDifference"] is None
            else:
                assert cut["reconciliation"] == "exactOmittedContribution"
                assert cut["fullMinusRetained"] == omitted["completeNetDifference"]

    def select(split, candidate, reference):
        s = next(x for x in scopes if x["split"] == split and x["pair"] == dict(candidate=candidate, reference=reference))
        return s["full"], {x["blockId"]: x for x in s["omissions"]}

    if case == "frozen":
        full, dev = select("dev", "fixedEntry", "noTrade")
        assert full["completeNetDifference"] == Decimal("-0.12") and full["bothResolvedWindows"] == 2
        assert dev["rise-block"]["fullMinusRetained"] == Decimal("0.05")
        assert dev["rise-block"]["retained"]["completeNetDifference"] == Decimal("-0.17")
        assert dev["gap-block"]["fullMinusRetained"] == Decimal("-0.17")
        assert dev["gap-block"]["retained"]["completeNetDifference"] == Decimal("0.05")
        assert dev["empty-dev"]["fullMinusRetained"] == 0 and dev["empty-dev"]["omitted"]["bothResolvedWindows"] == 0
        full, cuts = select("eval", "trailingBid", "fixedEntry")
        assert full == dict(expectedWindows=4,bothResolvedWindows=3,unresolvedSessionIds=["eval-halt"],completeNetDifference=None)
        assert cuts["halt-block"]["retained"] == dict(expectedWindows=3,bothResolvedWindows=3,unresolvedSessionIds=[],
                                                      completeNetDifference=Decimal("0.08"))
        assert cuts["halt-block"]["fullMinusRetained"] is None and cuts["halt-block"]["reconciliation"] == "fullContrastUnresolved"
        assert cuts["chop-block"]["omitted"]["completeNetDifference"] == Decimal("0.08")
        assert cuts["chop-block"]["retained"] == dict(expectedWindows=3,bothResolvedWindows=2,unresolvedSessionIds=["eval-halt"],
                                                      completeNetDifference=None)
        assert cuts["chop-block"]["fullMinusRetained"] is None
    else:
        for s in scopes[:3]:
            assert s["split"]=="dev" and s["full"]["expectedWindows"]==1 and s["full"]["completeNetDifference"]==0
            (drop, empty) = s["omissions"]
            assert drop["blockId"] == "flat-only" and drop["retained"] == dict(
                expectedWindows=0,bothResolvedWindows=0,unresolvedSessionIds=[],completeNetDifference=None)
            assert drop["fullMinusRetained"] is None and empty["fullMinusRetained"]==0


def main():
    dll, out = (Path(v).resolve() for v in sys.argv[1:])
    frozen = run(dll, MODE, STUDY, ROSTER, "frozen")
    stress = run(dll, MODE, STRESS, ROSTER, "stress")
    assert frozen == run(dll, MODE, STUDY, ROSTER, "frozen-copy")
    assert frozen == run(dll, MODE, STUDY, ROSTER, "frozen", tz="America/New_York")
    for case, study, raw in (("frozen", STUDY, frozen), ("stress", STRESS, stress)):
        assert_report(dll, study, case, raw)
        (out/f"block-omission-{case}.json").write_bytes(raw)
    for case, marker in (("cross-block-alias",b"Conflicting alias"), ("wrong-split", b"window and split"),
                         ("missing-window",b"every original"), ("interleaved-block",b"contiguous and follow original"),
                         ("FROZEN",b"exact sealed block roster case")):
        run(dll, MODE, STUDY, ROSTER, case, code=1, error=marker)
    run(dll, MODE, STRESS, ROSTER, "frozen", code=1, error=b"independently enrolled")
    run(dll, MODE, STUDY, ROSTER, "stress", code=1, error=b"independently enrolled")
    run(dll, MODE, STUDY, ROSTER, code=2, error=b"Usage")
    with TemporaryDirectory(dir=out.parent) as folder:
        p = Path(folder)
        wrong = p/"roster"
        raw = ROSTER.read_bytes()
        for tampered in (raw+b" ", raw.replace(b"rise-block",b"evil-block",1), raw[:-2], b"{\n}\n"):
            wrong.write_bytes(tampered)
            run(dll, MODE, STUDY, wrong, "frozen", code=1, error=b"independently sealed")
        wrong.write_bytes(STUDY.read_bytes()+b" ")
        run(dll, MODE, wrong, ROSTER, "frozen", code=1, error=b"independently enrolled")
        route = p/MODE
        quotes = (FIX/"synthetic-quotes.jsonl").read_bytes()
        route.write_bytes(quotes)
        alternate = run(dll, MODE, "--max-quote-age-ms", "250", cwd=p)
        assert alternate == run(dll, route, "--max-quote-age-ms", "250")
    print("PASS: typed native pairs, copied membership/alias guard, exact whole-block partitions and nonzero dev contributions, withheld eval and empty contrasts.")


if __name__ == "__main__":
    main()
