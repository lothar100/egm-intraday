"""Detached offline proof. The study executable reads none of these oracle files."""
import csv
import hashlib
import io
import json
import subprocess
import sys
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "fixtures/synthetic-corporate-action-feature-v1"
LITERAL = ROOT / "tests/corporate_action_feature_literal"
PROFILE_ORDER = ("forward-early", "forward-factor-late", "forward-late-alternate",
                 "forward-basis-late", "forward-neutral", "reverse")
ORIGIN = "2032-04-09T15:00:00.0000000Z"
ORACLE_PINS = {
    "route.tsv": "b5113af046d5fd58d7f7400a925c36078bacc2ea181753b43d3b3491e6f6fbf4",
    "clockInputs.tsv": "1cb46849285f68650993a3ad456a5e90be53e1e5418106bf4bb637223cbd7a59",
    "provenance.tsv": "14f6315275074924b9314be8a7ad7e83283831638efee2fdbdf37c2eea9518e5",
    "linkProof.tsv": "c313294a40be4f813fd9d3dc67b8c21dd2e43703ecf54ac520e577812186411e",
    "positiveCausalGroups.tsv": "68e6d96650676cdfbccadd21ad745cab067c57e1fe849c5d96640a1c531dafc3",
    "negative.tsv": "5731ff76992f9b511d42beb68849e019994f033feebe812fdce2e8f0d1e2a767",
    "negative-splices.jsonl": "de8aed6517a7c0d4842d1f0c60153dcc2633f81289458e75f9e580a95d87a536",
    "refuse.stderr": "80203feec25ac06f3f1e052d3f8a940a2601eb53cc8f649029f8d354dc2b5300",
}
MANIFEST_PIN = "5bf3ab53129e47e571b2ec8f4ee87aa5f112b4eaa6e6726ed229cc0196a7ed83"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tsv(data):
    return list(csv.DictReader(io.StringIO(data.decode("ascii")), delimiter="\t"))


def ticks(text):
    # Source inter-event spacing is 100 ms, but this independent calculation retains 100ns.
    assert text.endswith("Z")
    whole, _, sub = text[:-1].partition(".")
    delta = datetime.fromisoformat(whole) - datetime.fromisoformat(ORIGIN[:19])
    return (delta.days * 86400 + delta.seconds) * 10_000_000 + int((sub + "0000000")[:7])


def witness(tool, exe, args, name, out):
    answer = subprocess.run([tool, exe, *args], capture_output=True, timeout=12, check=False)
    (out / (name + ".stdout")).write_bytes(answer.stdout)
    (out / (name + ".stderr")).write_bytes(answer.stderr)
    (out / (name + ".status")).write_text(f"{answer.returncode}\n", encoding="ascii")
    return answer.returncode, answer.stdout, answer.stderr


def bind(profile, plan, records):
    keys = ("contractSha256", "referenceRequestsSha256", "basisCaptureSha256",
            "factorCaptureSha256", "rawQuotesSha256")
    plan_role = "plans/" + profile
    data = json.loads(plan)
    assert data["profile"] == profile
    by_pin = {digest: role for role, (digest, _) in records.items() if not role.startswith("plans/")}
    chosen = [by_pin[data[key]] for key in keys] + [plan_role]
    return chosen


def compare_role_proof(proof, source, receipt, basis=True):
    assert type(proof) is dict
    if basis:
        assert proof == {"receiptId": source["receiptId"], "basisId": source["basisId"],
                         "source": "synthetic-basis-observer",
                         "sourceEventOffsetTicks": source["basisSourceEventOffsetTicks"],
                         "observerReceiptOffsetTicks": source["observerReceiptOffsetTicks"]}
        assert source["observerReceiptOffsetTicks"] < receipt
    else:
        assert proof == {"observationId": source["observationId"], "actionId": source["actionId"],
                         "source": "synthetic-factor-observer", "actionKind": source["actionKind"],
                         "newSharesNumerator": source["newSharesNumerator"],
                         "oldSharesDenominator": source["oldSharesDenominator"],
                         "effectiveEventOffsetTicks": source["effectiveEventOffsetTicks"],
                         "announcedSourceEventOffsetTicks": source["announcedSourceEventOffsetTicks"],
                         "observerReceiptOffsetTicks": source["observerReceiptOffsetTicks"],
                         "newSharesPerOldShares": f'{source["newSharesNumerator"]}/{source["oldSharesDenominator"]}',
                         "oldSharesPerNewShares": f'{source["oldSharesDenominator"]}/{source["newSharesNumerator"]}'}
        assert source["observerReceiptOffsetTicks"] < receipt


def run():
    tool, exe, reflection, native, out_path = sys.argv[1:]
    output = Path(out_path).resolve()
    output.mkdir()
    literal = {name: (LITERAL / name).read_bytes() for name in ORACLE_PINS}
    assert {name: sha(data) for name, data in literal.items()} == ORACLE_PINS
    manifest = (FIXTURE / "manifest.tsv").read_bytes()
    assert sha(manifest) == MANIFEST_PIN

    records = {}
    for row in manifest.decode("ascii").splitlines():
        role, size, pin = row.split("\t")
        p = FIXTURE / "roles" / (role + ".wire")
        content = p.read_bytes()
        assert role not in records and len(content) == int(size) and sha(content) == pin
        records[role] = (pin, p)
    assert len(records) == 17
    assert set((FIXTURE / "roles").rglob("*.wire")) == {p for _, p in records.values()}

    def raw_args(chosen, replacement=None):
        alternate = {} if replacement is None else replacement
        return [str(item) for role in chosen for item in reversed(alternate.get(role, records[role]))]

    expected = tsv(literal["route.tsv"])
    clocks = tsv(literal["clockInputs.tsv"])
    link = {r["profile"]: r for r in tsv(literal["linkProof.tsv"])}
    scope = json.loads(records["contract"][1].read_bytes())["scope"]
    raw_whole = {}
    provenance = {}
    seen = {}
    for profile in PROFILE_ORDER:
        chosen = bind(profile, records["plans/" + profile][1].read_bytes(), records)
        args = raw_args(chosen)
        rc, stdout, err = witness(tool, exe, args, profile, output)
        assert rc == 0 and not err and stdout.endswith(b"\n") and stdout.count(b"\n") == 1
        result = json.loads(stdout, parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))
        envelope = {k: v for k, v in result.items() if k != "rows"}
        assert envelope == {"schemaVersion": 1, "domain": "egm-synthetic-corporate-action-feature-v1/result",
                            "syntheticOnly": True, "researchFeatureOnly": True, "executionPricesAdjusted": False,
                            "accountEconomicsModeled": False, "clock": ORIGIN}
        assert type(envelope["schemaVersion"]) is int
        assert all(type(envelope[k]) is bool for k in ("syntheticOnly", "researchFeatureOnly",
                                                       "executionPricesAdjusted", "accountEconomicsModeled"))

        quotes = records[chosen[4]][1].read_bytes().splitlines(keepends=True)
        if chosen[4] not in raw_whole:
            c, r, e = witness(tool, native, [args[8], "--max-quote-age-ms", "250"],
                              "native-raw-" + chosen[4].split("/")[1], output)
            assert c == 0 and not e and len(r.splitlines()) == 6
            raw_whole[chosen[4]] = [json.loads(line, parse_float=Decimal) for line in r.splitlines()]
        audit = raw_whole[chosen[4]]
        sources = [json.loads(l) for l in records[chosen[2]][1].read_bytes().splitlines()]
        factor = json.loads(records[chosen[3]][1].read_bytes())
        for suffix, obs in ((chosen[2], sources), (chosen[3], [factor])):
            provenance[suffix] = obs
            assert all(p["scope"] == scope for p in obs)

        assert len(result["rows"]) == 6
        raw_by_cut = {}
        for idx, (row, quote, native_row, clock) in enumerate(zip(result["rows"], quotes, audit, clocks, strict=True), 1):
            check = next(row for row in expected if row["profile"] == profile and int(row["cut"]) == idx)
            assert type(row["physicalCut"]) is int and row["physicalCut"] == idx
            assert set(row) == set("physicalCut rawReference rawCurrent rawReferenceMidCents rawCurrentMidCents "
                                   "referenceBasis currentBasis state usedAction alignedCurrentInReference "
                                   "alignedReferenceInCurrent comparableReturn".split())
            authored = json.loads(quote, parse_float=Decimal)
            q = native_row["quote"]
            assert native_row["line"] == idx and native_row["entryDataReady"] is True and native_row["result"] == "ready"
            assert q["sequence"] == idx and q["bid"] == authored["bid"] and q["ask"] == authored["ask"]
            assert ticks(q["eventAtUtc"]) == ticks(authored["eventAtUtc"]) == int(clock["eventTick"])
            assert ticks(q["receivedAtUtc"]) == ticks(authored["receivedAtUtc"]) == int(clock["receivedTick"])
            raw = row["rawCurrent"]
            expected_raw = {"physicalCut": idx, "sequence": idx, "source": authored["source"], "instrument": authored["instrument"],
                            "eventOffsetTicks": int(clock["eventTick"]), "receiptOffsetTicks": int(clock["receivedTick"]),
                            "bidCents": int(authored["bid"] * 100), "askCents": int(authored["ask"] * 100),
                            "quoteRawLfSha256": sha(quote)}
            assert raw == expected_raw and all(type(raw[k]) is int for k, v in expected_raw.items() if type(v) is int)
            raw_by_cut[idx] = raw
            assert clock["referenceCut"] == check["referenceCut"]
            assert row["rawReference"] == (raw_by_cut[int(clock["referenceCut"])] if clock["referenceCut"] != "-" else None)
            for k in ("rawReferenceMidCents", "rawCurrentMidCents"):
                assert row[k] == (None if check[k] == "-" else f'{check[k]}/1')
            assert row["state"] == check["state"]
            for wire, column in (("current", "currentBasis"), ("reference", "referenceBasis")):
                proof = row[column]
                if check[column] == "-":
                    assert proof is None
                    continue
                assert proof["basisId"] == check[column]
                assert str(proof["observerReceiptOffsetTicks"]) == check[wire + "BasisObservedTicks"]
                actual = next(s for s in sources if s["basisId"] == check[column])
                compare_role_proof(proof, actual, raw["receiptOffsetTicks"])
                qev = (raw if wire == "current" else row["rawReference"])["eventOffsetTicks"]
                assert actual["effectiveFromOffsetTicks"] <= qev and (actual["effectiveUntilExclusiveOffsetTicks"] is None or
                                                                        qev < actual["effectiveUntilExclusiveOffsetTicks"])
            for k in ("alignedCurrentInReference", "alignedReferenceInCurrent", "comparableReturn"):
                assert row[k] == (None if check[k] == "-" else check[k])
            a = row["usedAction"]
            if check["usedActionId"] == "-":
                assert a is None
            else:
                compare_role_proof(a, factor, raw["receiptOffsetTicks"], basis=False)
                assert a["actionId"] == check["usedActionId"] and str(a["observerReceiptOffsetTicks"]) == check["usedActionObservedTicks"]
                assert a["newSharesPerOldShares"] == check["newOverOld"]
                assert raw["eventOffsetTicks"] >= a["effectiveEventOffsetTicks"]
                assert factor["oldBasisId"] == row["referenceBasis"]["basisId"] and factor["newBasisId"] == row["currentBasis"]["basisId"]

        r = result["rows"][int(link[profile]["firstReconciledCut"]) - 1]
        oracle = link[profile]
        a = r["usedAction"]
        assert (a["actionKind"], str(a["newSharesNumerator"]), str(a["oldSharesDenominator"])) == (
            oracle["direction"], oracle["newShares"], oracle["oldShares"])
        assert r["alignedCurrentInReference"] == oracle["currentInReference"]
        assert r["alignedReferenceInCurrent"] == oracle["referenceInCurrent"]
        assert Fraction(r["rawCurrentMidCents"]) / Fraction(r["rawReferenceMidCents"]) - 1 == Fraction(oracle["rawMidRatioMinusOne"])
        assert r["comparableReturn"] == oracle["researchReturn"]
        seen[profile] = result["rows"]
        # Private reflection witness is not a substitute result. It confirms its semantic bypass invokes the real gate.
        assert witness(tool, reflection, [exe, *args], profile + "-semantic-path", output) == (
            0, b"physical and semantic preflight completed\n", b"")

    assert len(expected) == 36 and len(raw_whole) == 3
    for evid in tsv(literal["provenance.tsv"]):
        docs = provenance[evid["observedRole"]]
        if evid["observedRole"].startswith("basis/"):
            b = next(b for b in docs if b["receiptId"] == evid["typedReceiptId"])
            observed = (b["basisId"], b["effectiveFromOffsetTicks"], b["effectiveUntilExclusiveOffsetTicks"],
                        b["basisSourceEventOffsetTicks"], b["observerReceiptOffsetTicks"])
        else:
            a = docs[0]
            assert a["observationId"] == evid["typedReceiptId"]
            observed = (a["oldBasisId"] + "_to_" + a["newBasisId"], a["effectiveEventOffsetTicks"], None,
                        a["announcedSourceEventOffsetTicks"], a["observerReceiptOffsetTicks"])
        assert tuple("-" if x is None else str(x) for x in observed) == tuple(evid[k] for k in (
            "basisId", "startEventInclusive", "endEventExclusive", "sourcePublishedOrAnnounced", "observedReceipt"))

    groups = {"all_six_before_effective": PROFILE_ORDER,
              "late_factor_changed_future_ratio": ("forward-factor-late", "forward-late-alternate"),
              "late_independent_basis_vs_early": ("forward-basis-late", "forward-early")}
    for c in tsv(literal["positiveCausalGroups.tsv"]):
        group = groups[c["comparison"]]
        first, last = int(c["cutFrom"]) - 1, int(c["cutTo"])
        assert c["strictlyEqualSemanticRows"] == "true" and c["absentOutputNeverReconstructed"] == "true"
        assert all(seen[k][first:last] == seen[group[0]][first:last] for k in group)
        if c["mustAssertSpecificContinuationDifference"] == "true":
            if last == 4:
                assert [seen[k][last]["comparableReturn"] for k in group] == ["1/50", "-47/200"]
                assert all(seen[k][last-1]["usedAction"] is None for k in group)
            else:
                assert [seen[k][last]["state"] for k in group] == ["currentBasisNotYetObserved", "linkedBasis"]
                assert seen[group[0]][last]["currentBasis"] is None

    negatives = {}
    for row in tsv(literal["negative.tsv"]):
        key = row["name"], row["profile"], row["role"]
        assert key not in negatives
        negatives[key] = (int(row["bytes"]), row["sha256"])
    for idx, line in enumerate(literal["negative-splices.jsonl"].splitlines(), 1):
        change = json.loads(line)
        name, profile = change["name"], change["profile"]
        plan_role = "plans/" + profile
        originals = bind(profile, records[plan_role][1].read_bytes(), records)
        replacements = {}
        for sp in change["changed"]:
            role = sp["role"]
            raw = records[role][1].read_bytes()
            off, end = sp["prefixBytes"], sp["prefixBytes"] + sp["removeBytes"]
            assert sha(raw[off:end]) == sp["removeSha256"]
            new = raw[:off] + sp["insertAscii"].encode("ascii") + raw[end:]
            n, digest = negatives.pop((name, profile, role))
            assert len(new) == n and sha(new) == digest
            path = output / f"altered-{idx}-{role.replace('/', '-')}.wire"
            path.write_bytes(new)
            replacements[role] = (digest, path)
        assert plan_role in replacements and len(replacements) == 2
        args = raw_args(originals, replacements)
        bad_plan = json.loads(Path(args[-2]).read_bytes())
        assert [bad_plan[k] for k in ("contractSha256", "referenceRequestsSha256", "basisCaptureSha256",
               "factorCaptureSha256", "rawQuotesSha256")] == args[1:10:2]
        assert witness(tool, exe, args, f"reject-{idx}", output) == (2, b"", literal["refuse.stderr"])
        assert witness(tool, reflection, [exe, *args], f"semantic-{idx}", output) == (
            2, b"", b"physical or semantic preflight refused\n")
    assert idx == 10 and not negatives
    assert all(sha(p.read_bytes()) == digest for digest, p in records.values())
    summary = {"profiles": len(seen), "rows": len(expected), "rawNativeTapes": len(raw_whole), "causalGroups": len(groups),
               "enrollmentRefusals": idx, "physicalSemanticRefusals": idx, "oracleRoleSha256": ORACLE_PINS}
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    run()
