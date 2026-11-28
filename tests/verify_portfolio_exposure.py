"""Exercise native report-only two-to-eight instrument reconciliation and exact notional."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
DOCS = ("roster", "truth", "detail", "marks")
FIXTURE = [ROOT / f"fixtures/synthetic-portfolio-{name}-v1.json" for name in DOCS]
REFERENCE = [json.loads(f.read_bytes()) for f in FIXTURE]
CUT = 100


def tick(value):
    seconds, fraction = divmod(value, 10_000_000)
    t = datetime(2026, 2, 3, 12, tzinfo=timezone.utc) + timedelta(seconds=seconds)
    return t.strftime("%Y-%m-%dT%H:%M:%S") + f".{fraction:07}Z"


def clock(source, receipt):
    return dict(sourceAtUtc=tick(source), receivedAtUtc=tick(receipt))


def rows(d):
    return d[0]["instruments"], d[1]["instruments"], d[2]["instruments"], d[3]["marks"]


def enrich_row(i):
    symbol = f"DEMO_{i}"
    return (
        dict(instrument=symbol, markSource="MARK-fixture", markIdentity=f"mark_{i}", multiplier=1,
             scaleClock=clock(0, 50)),
        dict(instrument=symbol, heldUnits=0, working=[]),
        dict(instrument=symbol, attribution=[], orderVersions=[]),
    )


def sync_truth(d, i):
    _, truth, detail, _ = rows(d)
    truth[i]["working"] = [{k: version[k] for k in ("id", "side", "leaves")} for
                           version in detail[i]["orderVersions"] if version["leaves"]]


def assigned(d, i, held):
    _, truth, detail, _ = rows(d)
    truth[i]["heldUnits"] = held
    detail[i]["attribution"] = [dict(owner="manual", units=held)]
    detail[i]["orderVersions"] = []
    sync_truth(d, i)


def totals(o):
    p = o["portfolio"]
    return tuple(int(p[k]) for k in ("heldCents", "grossWorkingLeavesCents", "signedWorkingLeavesCents",
                                     "heldPlusGrossWorkingLeavesCents"))


def verify(dll, output=None):
    with TemporaryDirectory() as work:
        root = Path(work)
        def execute(documents=None, *, changes=None, bad=None, tz="UTC"):
            source = FIXTURE
            if documents is not None:
                source = [root/f"{n}.json" for n in DOCS]
                for p, doc in zip(source, documents, strict=True):
                    p.write_bytes(json.dumps(doc, separators=(",", ":")).encode()+b"\n")
            if changes:
                for index, raw in changes.items():
                    source[index].write_bytes(raw)
            pins = [sha256(f.read_bytes()).hexdigest() for f in source]
            if bad is not None:
                pins[bad] = "0"*64
            args = [v for pair in zip(source, pins, strict=True) for v in pair]
            return subprocess.run(["dotnet", dll, "portfolio-exposure-preflight", *args], capture_output=True,
                                  timeout=12, env=dict(os.environ, TZ=tz))

        def ok(d=None, **flags):
            p = execute(d, **flags)
            assert p.returncode == 0 and not p.stderr and p.stdout.count(b"\n") == 1, p
            data = json.loads(p.stdout)
            assert data["syntheticOnly"] and data["preAllocationOnly"] and not data["actualAccountVerified"]
            assert not data["entryAuthority"] and not data["ordersGenerated"]
            assert data["basis"] == "held plus gross working-leaves notional at the fixture marks"
            assert set(data["evidence"]) == {"rosterSha256", "accountTruthSha256", "detailSha256", "marksSha256"}
            return data

        def reject(d=None, **flags):
            p = execute(d, **flags)
            assert p.returncode != 0 and not p.stdout and b"Portfolio exposure preflight failed" in p.stderr, p

        def unknown(o, reason=None, row=1, slot="accountStatus"):
            assert o["status"] == "openingExposureUnknown" and o["portfolio"] is None
            assert o["unavailableInstruments"]
            if reason is not None:
                r = o["instruments"][row]
                got = r[slot] if slot != "mark" else r["mark"]["status"]
                assert got == reason, r

        base = ok()
        a, b = base["instruments"]
        assert a["units"] == dict(heldUnits=7, workingBuyLeaves=5, workingSellLeaves=4)
        assert b["units"] == dict(heldUnits=4, workingBuyLeaves=3, workingSellLeaves=3)
        assert b["multiplier"] == 2 and totals(base) == (975, 1425, 25, 2400)
        assert base["portfolio"]["grossWorkingBuyLeavesCents"] == "725"
        assert base["portfolio"]["grossWorkingSellLeavesCents"] == "700"
        raw_base = execute().stdout
        assert raw_base == execute(tz="Pacific/Honolulu").stdout

        reverse = deepcopy(REFERENCE)
        for section in rows(reverse):
            section.reverse()
        for row in reverse[1]["instruments"]:
            row["working"].reverse()
        for row in reverse[2]["instruments"]:
            row["attribution"].reverse()
            row["orderVersions"].reverse()
        ordered = ok(reverse)
        assert ordered["evidence"] != base["evidence"]
        assert {k: v for k, v in ordered.items() if k != "evidence"} == {k: v for k, v in base.items() if k != "evidence"}

        # Numerically independent counterexample: A unchanged; B holds 2, buys 1, sells 2 at 2 x 100.
        alt = deepcopy(REFERENCE)
        _, truth, detail, _ = rows(alt)
        truth[1]["heldUnits"] = 2
        detail[1]["attribution"] = [dict(owner="beta", units=0), dict(owner="manual", units=2)]
        detail[1]["orderVersions"][0].update(requested=1, leaves=1)
        detail[1]["orderVersions"][1].update(requested=3, filled=1, leaves=2)
        sync_truth(alt, 1)
        assert totals(ok(alt)) == (575, 825, -175, 1400)

        # Per-symbol preservation cannot be faked by aggregate offsets.
        over = deepcopy(alt)
        rows(over)[2][1]["orderVersions"][1].update(requested=4, leaves=3)
        sync_truth(over, 1)
        unknown(ok(over), "sellLeavesExceedHeld")
        mismatch = deepcopy(REFERENCE)
        rows(mismatch)[2][0]["attribution"][0]["units"] += 1
        rows(mismatch)[2][1]["attribution"][0]["units"] -= 1
        bad = ok(mismatch)
        unknown(bad, "attributionMismatch", row=0)
        unknown(bad, "attributionMismatch", row=1)
        for attr in ("id", "side", "leaves"):
            d = deepcopy(REFERENCE)
            o = rows(d)[1][1]["working"][0]
            o[attr] = dict(id="changed-version", side="sell", leaves=2)[attr]
            unknown(ok(d), "workingVersionTruthMismatch")
        for existing in ("A-terminal", "A-buy-new"):
            d = deepcopy(REFERENCE)
            rows(d)[2][1]["orderVersions"][-1]["id"] = existing
            unknown(ok(d), "duplicateAccountVersionId")
        d = deepcopy(REFERENCE)
        rows(d)[2][1]["orderVersions"][0]["replaces"] = "A-buy-old"
        unknown(ok(d), "replacementLineageMismatch")
        for key, val, reason in (("owner", "manual", "replacementLineageMismatch"),
                                 ("side", "sell", "replacementLineageMismatch"),
                                 ("leaves", 1, "orderQuantityOrStateMismatch")):
            d = deepcopy(REFERENCE)
            rows(d)[2][0]["orderVersions"][1][key] = val
            unknown(ok(d), reason, row=0)

        d = deepcopy(REFERENCE)
        versions = rows(d)[2][0]["orderVersions"]
        versions[0]["requested"] += 1  # Fault on A-buy-old (sorts second).
        versions[1]["owner"] = "not-attributed"  # Fault on A-buy-new (sorts first).
        first_fault = ok(d)
        unknown(first_fault, "unknownOrderOwner", row=0)
        versions.reverse()
        same_fault = ok(d)
        assert first_fault["instruments"] == same_fault["instruments"]
        assert first_fault["portfolio"] == same_fault["portfolio"] is None

        # Exact inventory: absent, duplicate, case-swapped or unexpected is not flat.
        for doc_index in (1, 2):
            for operation in ("omit", "duplicate", "case", "extra"):
                d = deepcopy(REFERENCE)
                r = rows(d)[doc_index]
                if operation == "omit":
                    r.pop()
                elif operation == "duplicate":
                    r[1] = deepcopy(r[0])
                elif operation == "case":
                    r[1]["instrument"] = "Demo_B"
                else:
                    r.append(enrich_row(3)[doc_index])
                unknown(ok(d), "accountInventoryMismatch")
        d = deepcopy(REFERENCE)
        rows(d)[0][1]["instrument"] = rows(d)[0][0]["instrument"]
        reject(d)
        d = deepcopy(REFERENCE)
        rows(d)[0].pop()
        reject(d)  # One is outside the explicit versioned contract.
        d = deepcopy(REFERENCE)
        for i in range(3, 9):
            for section, r in zip(rows(d)[:3], enrich_row(i), strict=True):
                section.append(r)
        wide_inventory = ok(d)
        assert len(wide_inventory["instruments"]) == 8 and totals(wide_inventory) == (975, 1425, 25, 2400)
        for section, r in zip(rows(d)[:3], enrich_row(9), strict=True):
            section.append(r)
        reject(d)

        # Immutable bucket identity cannot be replaced by a same-priced row from another instrument.
        d = deepcopy(REFERENCE)
        _, _, _, marks = rows(d)
        marks[0]["centsPerUnderlyingUnit"] = 100
        valid_equal_prices = ok(d)
        assert valid_equal_prices["portfolio"] is not None
        marks[0]["instrument"], marks[1]["instrument"] = marks[1]["instrument"], marks[0]["instrument"]
        unknown(ok(d), "markIdentityOrScopeMismatch", slot="mark")
        for key, value in (("currency", "USD"), ("account", "another"), ("epoch", "next"), ("cursor", 13),
                           ("cutAtUtc", tick(CUT+1)), ("clockDomain", "foreign-clock")):
            for doc_index in (1, 2):
                d = deepcopy(REFERENCE)
                d[doc_index]["scope"][key] = value
                unknown(ok(d), "accountScopeOrSourceMismatch")
            d = deepcopy(REFERENCE)
            rows(d)[3][1]["scope"][key] = value
            unknown(ok(d), "markIdentityOrScopeMismatch", slot="mark")
        for transform in (lambda name: name, str.lower):
            d = deepcopy(REFERENCE)
            alias = transform(d[0]["accountSource"])
            d[0]["detailSource"] = d[2]["source"] = alias
            reject(d)  # Two matching documents from one observer are not independent evidence.
        d = deepcopy(REFERENCE)
        d[3]["scope"]["account"] = "other"
        unknown(ok(d), "marksScopeMismatch", slot="mark")
        d = deepcopy(REFERENCE)
        rows(d)[3][1]["instrument"] = "demo_B"
        unknown(ok(d), "unexpectedMarkInstrument", slot="mark")
        d = deepcopy(REFERENCE)
        rows(d)[3].append(deepcopy(rows(d)[3][1]))
        unknown(ok(d), "markAmbiguous", slot="mark")

        # Independent source and local receipt ages: equality, one 100 ns over, future, reversed chronology.
        for kind, at, slot, prefix in (
            ("accountAge", lambda d: d[1]["clock"], "accountStatus", "accountTruth"),
            ("accountAge", lambda d: d[2]["clock"], "accountStatus", "accountDetail"),
            ("scaleAge", lambda d: rows(d)[0][1]["scaleClock"], "scaleStatus", "scale"),
            ("markAge", lambda d: rows(d)[3][1]["clock"], "mark", "mark"),
        ):
            d = deepcopy(REFERENCE)
            d[0][kind] = dict(maxSourceAgeTicks=100, maxReceiptAgeTicks=50)
            assert totals(ok(d)) == (975, 1425, 25, 2400)
            for source, receipt, reason in ((-1, 50, "SourceStale"), (0, 49, "ReceiptStale"),
                                            (0, CUT+1, "ReceiptAfterCut"), (51, 50, "SourceAfterReceipt")):
                x = deepcopy(d)
                at(x).update(clock(source, receipt))
                unknown(ok(x), prefix+reason, slot=slot)

        d = deepcopy(REFERENCE)
        rows(d)[3][1]["clock"]["receivedAtUtc"] = "2026-02-03T12:00:00.00001001Z"
        reject(d)  # This future sub-tick must not truncate to exact cut equality.
        d = deepcopy(REFERENCE)
        rows(d)[3].pop()
        unknown(ok(d), "markAbsent", slot="mark")
        rows(d)[3].append(deepcopy(rows(REFERENCE)[3][1]))
        rows(d)[3][1]["centsPerUnderlyingUnit"] = None
        unknown(ok(d), "markPriceMissing", slot="mark")
        del rows(d)[3][1]["centsPerUnderlyingUnit"]
        reject(d)
        for field in ("heldUnits", "working"):
            d = deepcopy(REFERENCE)
            rows(d)[1][1][field] = None
            unknown(ok(d), "missingHeldOrWorkingTruth")
            del rows(d)[1][1][field]
            reject(d)
        d = deepcopy(REFERENCE)
        for i in (0, 1):
            assigned(d, i, 0)
        d[3]["marks"] = []
        flat = ok(d)
        assert totals(flat) == (0, 0, 0, 0)
        assert all(r["notionalStatus"] == "verifiedFlatWithoutPrice" for r in flat["instruments"])
        d[1]["reconciled"] = False
        unknown(ok(d), "accountUnreconciled")
        d[1]["reconciled"] = True
        d[1]["clock"].update(clock(-101, 50))
        unknown(ok(d), "accountTruthSourceStale")
        d[1]["clock"].update(clock(0, 50))
        rows(d)[0][1]["multiplier"] = None
        x = ok(d)
        unknown(x, "scaleMissingMultiplier", slot="scaleStatus")
        assert x["instruments"][1]["notional"] is None

        # Values beyond Int64 must be exact, both at each instrument and at portfolio level.
        d = deepcopy(REFERENCE)
        q, m, p = 2_147_483_647, 2_147_483_647, 9_223_372_036_854_775_807
        for i in (0, 1):
            assigned(d, i, q)
            r, _, x, v = rows(d)
            r[i]["multiplier"] = m
            v[i]["centsPerUnderlyingUnit"] = p
            x[i]["orderVersions"] = [dict(id=f"S{i}", owner="manual", side="sell", state="cancelPending",
                                          replaces=None, requested=q, filled=0, canceled=0, leaves=q)]
            sync_truth(d, i)
        out = ok(d)
        assert totals(out) == (2*q*m*p, 2*q*m*p, -2*q*m*p, 4*q*m*p)
        assert all(int(r["notional"]["heldCents"]) == q*m*p for r in out["instruments"])

        for index in range(4):
            reject(deepcopy(REFERENCE), bad=index)
        reject(deepcopy(REFERENCE), changes={1: b'{"schemaVersion":1,"schemaVersion":1}'})
        reject(deepcopy(REFERENCE), changes={2: b" "*(256*1024+1)})
        rejects_proposals = deepcopy(REFERENCE)
        rejects_proposals[0]["proposals"] = []
        reject(rejects_proposals)
        # The legacy replay path remains usable when a file has the same name as the new verb.
        alias = root/"portfolio-exposure-preflight"
        alias.write_bytes((ROOT/"fixtures/synthetic-quotes.jsonl").read_bytes())
        p = subprocess.run(["dotnet", dll, "portfolio-exposure-preflight", "--max-quote-age-ms", "250"],
                           cwd=root, capture_output=True, timeout=12)
        assert p.returncode == 0 and len(p.stdout.splitlines()) == 23 and not p.stderr
    if output is not None:
        output.write_bytes(raw_base)
    print("PASS: independently pinned portfolio exposure, common cut and gross/signed/unknown distinction with checked widths")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
