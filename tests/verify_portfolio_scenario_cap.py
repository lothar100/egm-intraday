"""Check actual native quote gates and one report-only synthetic portfolio cap comparison."""
import base64
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_portfolio_exposure import clock, tick, enrich_row

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT/"fixtures"
INPUTS = ("roster", "truth", "detail", "marks", "scenario", "scenario-tapes")
PATHS = [FIX/f"synthetic-portfolio-{name}-v1.json" for name in INPUTS]
BASE = [p.read_bytes() for p in PATHS]
ROLE = ("rosterSha256", "accountTruthSha256", "detailSha256", "marksSha256")


def wire(o):
    return (json.dumps(o, separators=(",", ":"))+"\n").encode()


def sha(raw):
    return sha256(raw).hexdigest()


def quote(symbol="DEMO_A", seq=1, receipt=50, source=0, *, kind="snapshot", bid=.28, ask=.29, status="open"):
    return dict(schemaVersion=1, source="QUOTE-fixture", instrument=symbol, sequence=seq, kind=kind,
                receivedAtUtc=tick(receipt), eventAtUtc=tick(source), bid=bid, ask=ask, marketStatus=status)


def leg(name="proposal-A", symbol="DEMO_A", units=1, limit=30):
    return dict(id=name, instrument=symbol, units=units, limitCents=str(limit))


def pack(tapes, *, cap=2510, buys=None, opening=None, ages=None, native_age=1):
    base = BASE[:4] if opening is None else opening
    scope = json.loads(base[0])["scope"]
    scenario, intake = map(json.loads, BASE[4:])
    scenario.update(scope=scope, accountCapCents=str(cap), nativeMaxQuoteAgeMs=native_age,
                    openingPins=dict(zip(ROLE, map(sha, base), strict=True)),
                    hypotheticalBuys=buys or [leg()], expectedTapes=[])
    intake.update(scope=scope, tapes=[])
    if ages is not None:
        scenario["quoteAge"] = dict(maxSourceAgeTicks=ages[0], maxReceiptAgeTicks=ages[1])
    for symbol, quotes in tapes.items():
        raw = quotes if isinstance(quotes, bytes) else b"".join(map(wire, quotes))
        physical = [json.loads(line) for line in raw.splitlines()]
        identity = dict(instrument=symbol, source="QUOTE-fixture", tapeIdentity="role-"+symbol, tapeSha256=sha(raw),
                        physicalRows=len(physical))
        scenario["expectedTapes"].append(dict(**identity, finalSequence=physical[-1]["sequence"],
                                             finalReceiptAtUtc=physical[-1]["receivedAtUtc"]))
        intake["tapes"].append(dict(**identity, scope=scope, completeThroughCut=True,
                                    nativeJsonlBase64=base64.b64encode(raw).decode()))
    encoded = wire(intake)
    scenario["quoteInventorySha256"] = sha(encoded)
    return [*base, wire(scenario), encoded]


def rewritten(inputs, edit):
    docs = list(map(json.loads, inputs))
    edit(docs)
    docs[4]["openingPins"] = dict(zip(ROLE, (sha(wire(x)) for x in docs[:4]), strict=True))
    docs[4]["quoteInventorySha256"] = sha(wire(docs[5]))
    return list(map(wire, docs))


def opening_edit(change):
    docs = list(map(json.loads, BASE[:4]))
    change(docs)
    return list(map(wire, docs))


def verify(dll, output=None):
    with TemporaryDirectory() as t:
        store = Path(t)
        def command(doc=None, *, pin=None, tz="UTC"):
            files = PATHS if doc is None else [store/f"{x}.json" for x in INPUTS]
            if doc is not None:
                for p, b in zip(files, doc, strict=True):
                    p.write_bytes(b)
            digest = [sha(f.read_bytes()) for f in files]
            if pin is not None:
                digest[pin] = "a"*64
            args = [v for row in zip(files, digest, strict=True) for v in row]
            return subprocess.run(["dotnet", dll, "portfolio-scenario-cap-review", *args], capture_output=True, timeout=14,
                                  env=dict(os.environ, TZ=tz))

        def ok(doc=None, **kw):
            p = command(doc, **kw)
            assert p.returncode == 0 and p.stdout.count(b"\n") == 1 and not p.stderr, p
            r = json.loads(p.stdout)
            assert r["syntheticOnly"] and not any(r[k] for k in ("actualAccountVerified","entryAuthority","ordersGenerated","buyingPowerVerified"))
            assert "leftover" not in p.stdout.decode().lower()
            return r

        def fatal(doc=None, **kw):
            p = command(doc, **kw)
            assert p.returncode != 0 and not p.stdout and b"Portfolio scenario cap review failed" in p.stderr, p

        def assert_value(result, opening, gross, cap_status):
            assert result["comparison"] == cap_status
            assert result["openingHeldPlusGrossWorkingLeavesCents"] == str(opening)
            assert result["hypotheticalHeldPlusGrossLeavesAndBuysCents"] == str(gross)
            assert result["counterfactualChangeCents"] == str(gross-opening)

        def blocked(result, reason, *, verdict=None, index=0):
            assert result["comparison"] == "comparisonUnavailable", result
            assert result["hypotheticalHeldPlusGrossLeavesAndBuysCents"] is None and result["counterfactualChangeCents"] is None
            assert all(row["commonBasisCents"] is None and row["hypotheticalGrossCents"] is None for row in result["proposedSymbols"])
            q = result["proposedSymbols"][index]["quote"]
            assert q["status"] == reason, q
            if verdict:
                assert q["nativeVerdict"] == verdict, q

        base = ok()
        assert_value(base, 2400, 2510, "withinFixtureCap")
        assert base["proposedSymbols"][0]["commonBasisCents"] == "30"
        assert base["proposedSymbols"][0]["hypotheticalGrossCents"] == "510"
        assert base["proposedSymbols"][0]["quote"]["askCents"] == 29
        first_raw = command().stdout
        assert first_raw == command(tz="America/New_York").stdout
        tapes = {"DEMO_A": [quote()]}
        assert_value(ok(pack(tapes, cap=2509)), 2400, 2510, "aboveFixtureCap")
        assert_value(ok(pack(tapes, buys=[leg(limit=29)])), 2400, 2493, "withinFixtureCap")
        below = ok(pack(tapes, buys=[leg(limit=28)]))
        blocked(below, "observedReadyFixtureQuote")
        assert below["proposedSymbols"][0]["status"] == "hypotheticalLimitBelowObservedAsk"
        for one in ("a","b"):
            assert_value(ok(pack(tapes, cap=2515, buys=[leg(one)])), 2400, 2510, "withinFixtureCap")
        whole = ok(pack(tapes, cap=2515, buys=[leg("a"), leg("b")]))
        assert_value(whole, 2400, 2540, "aboveFixtureCap")
        assert whole["proposedSymbols"][0]["hypotheticalBuyUnits"] == 2
        for bad_id in ("A-buy-old", "B-terminal"):
            fatal(pack(tapes, buys=[leg(bad_id)]))
        fatal(pack(tapes, buys=[leg("same"), leg("same")]))
        for bad_amount in ("00", "1e2", "-1", "0", "1"*41):
            fatal(pack(tapes, buys=[leg(limit=bad_amount)]))

        many = {"DEMO_A":[quote()], "DEMO_B":[quote("DEMO_B", bid=1.04, ask=1.05)]}
        legs = [leg("z","DEMO_B",1,106), leg("b","DEMO_A",2,31), leg("a")]
        both = ok(pack(many, cap=2921, buys=legs))
        assert_value(both, 2400, 2921, "withinFixtureCap")
        assert [r["commonBasisCents"] for r in both["proposedSymbols"]] == ["31","106"]
        permuted = ok(pack(dict(reversed(list(many.items()))), cap=2921, buys=list(reversed(legs))))
        assert {k:v for k,v in both.items() if k!="evidence"} == {k:v for k,v in permuted.items() if k!="evidence"}
        broke = {"DEMO_A":[quote()], "DEMO_B":[quote("DEMO_B",status="halted",bid=1.04,ask=1.05)]}
        blocked(ok(pack(broke, buys=legs)), "nativeQuoteNotReady", verdict="marketHalted", index=1)
        dominant = opening_edit(lambda d:d[3]["marks"][0].update(centsPerUnderlyingUnit=35))
        result = ok(pack(tapes, opening=dominant, cap=2595))
        assert_value(result, 2560, 2595, "withinFixtureCap")
        assert result["proposedSymbols"][0]["commonBasisCents"] == "35"
        huge = 10**39
        width = ok(pack(tapes, cap=2000+16*huge+2_147_483_647*huge,
                        buys=[leg(units=2_147_483_647,limit=huge)]))
        assert_value(width, 2400, 2000+(16+2_147_483_647)*huge, "withinFixtureCap")

        # Native receipt order and gate latches, not "latest row with a usable price".
        native = {"DEMO_A":[quote(seq=4),quote(seq=5,kind="update",ask=.32)]} # same receipt, last physical wins
        r = ok(pack(native,buys=[leg(limit=32)],cap=2544))
        assert_value(r,2400,2544,"withinFixtureCap")
        assert r["proposedSymbols"][0]["quote"]["physicalLine"] == 2
        native["DEMO_A"] += [quote(seq=5,kind="update",receipt=85,ask=.32),quote(seq=4,receipt=90)]
        r = ok(pack(native,buys=[leg(limit=32)],cap=2544))
        assert r["proposedSymbols"][0]["quote"]["physicalLine"] == 2
        blocked(ok(pack(native,ages=(100,49),buys=[leg(limit=32)])), "quoteReceiptStale")
        conflict = [quote(seq=1),quote(seq=1,receipt=51,ask=.31),
                    quote(seq=1,receipt=52),quote(seq=2,receipt=53,kind="update")]
        blocked(ok(pack({"DEMO_A":conflict})), "nativeQuoteNotReady", verdict="snapshotRequired")
        blocked(ok(pack({"DEMO_A":conflict[:-1]})), "nativeQuoteNotReady", verdict="sequenceConflict")
        assert_value(ok(pack({"DEMO_A":conflict+[quote(seq=3,receipt=54)]})),2400,2510,"withinFixtureCap")
        gap = [quote(seq=1),quote(seq=3,receipt=51,kind="update"),quote(seq=2,receipt=52),quote(seq=4,receipt=53,kind="update")]
        blocked(ok(pack({"DEMO_A":gap})), "nativeQuoteNotReady", verdict="snapshotRequired")
        assert_value(ok(pack({"DEMO_A":gap+[quote(seq=5,receipt=54)]})),2400,2510,"withinFixtureCap")
        halt = [quote(seq=1),quote(seq=2,receipt=51,status="halted",kind="update"),quote(seq=1,receipt=52)]
        blocked(ok(pack({"DEMO_A":halt})), "nativeQuoteNotReady", verdict="marketHalted")
        assert_value(ok(pack({"DEMO_A":halt+[quote(seq=3,receipt=53,kind="update")]})),2400,2510,"withinFixtureCap")
        failed_snapshot = [quote(status="unknown"),quote(seq=2,receipt=51,kind="update")]
        blocked(ok(pack({"DEMO_A":failed_snapshot})), "nativeQuoteNotReady", verdict="snapshotRequired")
        assert_value(ok(pack({"DEMO_A":failed_snapshot+[quote(seq=3,receipt=53)]})),2400,2510,"withinFixtureCap")
        for q in (quote(seq=1,receipt=101), quote(seq=1,receipt=101,kind="update"),quote(seq=2,receipt=101,kind="update")):
            blocked(ok(pack({"DEMO_A":[quote(seq=2 if q["sequence"]==1 and q["kind"]=="update" else 1),q]})),
                    "physicalReceiptAfterCut")
        assert_value(ok(pack({"DEMO_A":[quote(receipt=100,source=100)]},ages=(0,0))),2400,2510,"withinFixtureCap")
        blocked(ok(pack({"DEMO_A":[quote(receipt=50,source=-1)]},ages=(100,50))),"quoteSourceStale")
        blocked(ok(pack({"DEMO_A":[quote(receipt=49)]},ages=(100,50))),"quoteReceiptStale")
        blocked(ok(pack({"DEMO_A":[quote(receipt=50,source=-10001)]},ages=(50_000,50))),
                "nativeQuoteNotReady",verdict="staleQuote")
        blocked(ok(pack({"DEMO_A":[quote(receipt=50,source=51)]})),"nativeQuoteNotReady",verdict="futureQuote")
        for raw in (b"2.9e-1", b"0.290000000000000000000000000000001", b"99999999999999999.99"):
            malformed = wire(quote(seq=2))+wire(quote(seq=1,receipt=51)).replace(b'"ask":0.29',b'"ask":'+raw)
            fatal(pack({"DEMO_A":malformed}))
        fine_tick = wire(quote(seq=2))+wire(quote(seq=1,receipt=50)).replace(b".0000050Z",b".00000501Z")
        fatal(pack({"DEMO_A":fine_tick}))

        def flat_markless(doc):
            doc[1]["instruments"][1].update(heldUnits=0,working=[])
            doc[2]["instruments"][1].update(attribution=[],orderVersions=[])
            doc[3]["marks"].pop()
        flat = opening_edit(flat_markless)
        assert_value(ok(pack(tapes,opening=flat)),400,510,"withinFixtureCap")
        missing = ok(pack(many,opening=flat,buys=legs))
        blocked(missing,"observedReadyFixtureQuote",index=1)
        assert missing["proposedSymbols"][1]["status"] == "proposedSymbolMarkUnavailable"
        for op in (
            lambda d: d[3]["marks"].append(deepcopy(d[3]["marks"][0])),
            lambda d: d[3]["marks"][0].update(instrument="FOREIGN"),
            lambda d: d[3]["marks"][0].update(clock=clock(-101,50)),
            lambda d: d[1].update(reconciled=False),
        ):
            r = ok(pack(tapes,opening=opening_edit(op)))
            blocked(r,"observedReadyFixtureQuote")
            assert r["openingHeldPlusGrossWorkingLeavesCents"] is None

        # Byte vector + finality binds pairing, not just account/epoch labels or selected price.
        for i in range(6):
            fatal(pin=i)
        for i in range(4):
            d=BASE.copy(); d[i]=d[i]+b" "
            fatal(d)  # still valid JSON and its own new pin, wrong paired opening vector
        d=BASE.copy(); d[5]+=b" "; fatal(d)
        fatal(rewritten(BASE,lambda d:d[5]["tapes"][0].update(completeThroughCut=False)))
        fatal(rewritten(BASE,lambda d:d[4]["expectedTapes"][0].update(finalSequence=2)))
        fatal(rewritten(BASE,lambda d:d[4]["expectedTapes"][0].update(finalReceiptAtUtc=tick(51))))
        fatal(rewritten(BASE,lambda d:d[5].update(tapes=[])))
        fatal(rewritten(BASE,lambda d:d[5]["tapes"].append(deepcopy(d[5]["tapes"][0]))))
        fatal(rewritten(BASE,lambda d:d[5]["tapes"][0].update(source="foreign-capture")))
        fatal(pack({"DEMO_A":[quote(),dict(quote(seq=2,receipt=51),source="foreign-native")]}))
        fatal(pack({"DEMO_A":wire(quote()).rstrip(b"\n")}))
        fatal(pack({"DEMO_A":b" " * 1025 + wire(quote())}))
        fatal(pack({"DEMO_A":[quote(seq=i,receipt=50) for i in range(1,66)]}))
        # Keep digest link then append unexpected final native content relative to declared physical finality.
        def add_row(d):
            tape=d[5]["tapes"][0]
            new=base64.b64decode(tape["nativeJsonlBase64"])+wire(quote(seq=2,receipt=51))
            tape["nativeJsonlBase64"]=base64.b64encode(new).decode()
            tape["tapeSha256"]=d[4]["expectedTapes"][0]["tapeSha256"]=sha(new)
        fatal(rewritten(BASE,add_row))
        two=pack({"DEMO_A":[quote(),quote(seq=2,receipt=51,kind="update")]})
        def drop_last_row(d):
            tape=d[5]["tapes"][0]
            new=base64.b64decode(tape["nativeJsonlBase64"]).splitlines(keepends=True)[0]
            tape["nativeJsonlBase64"]=base64.b64encode(new).decode()
            tape["tapeSha256"]=d[4]["expectedTapes"][0]["tapeSha256"]=sha(new)
        fatal(rewritten(two,drop_last_row))  # even rehashed bytes cannot abbreviate the declared physical capture
        fatal(rewritten(BASE,lambda d:d[4]["expectedTapes"][0].update(source="mark-fixture")))
        for symbol in (0,1):
            for transform in (lambda x:x, str.lower):
                # A quote witness cannot use any mark's evidence ID, even on an unproposed symbol.
                def evidence_alias(d):
                    alias=transform(d[0]["instruments"][symbol]["markIdentity"])
                    d[4]["expectedTapes"][0]["tapeIdentity"] = d[5]["tapes"][0]["tapeIdentity"] = alias
                fatal(rewritten(BASE,evidence_alias))
                # The native A quote observer cannot be one of the other opening mark observers either.
                def observer_alias(d):
                    alias=transform(d[4]["expectedTapes"][0]["source"])
                    d[0]["instruments"][symbol]["markSource"] = d[3]["marks"][symbol]["source"] = alias
                fatal(rewritten(BASE,observer_alias))

        def folded_tape_id_alias(d):
            alias=d[4]["expectedTapes"][0]["tapeIdentity"].lower()
            d[4]["expectedTapes"][1]["tapeIdentity"] = d[5]["tapes"][1]["tapeIdentity"] = alias
        # A/B may share the quote observer (positive 2921 case), but not the receipt identity.
        fatal(rewritten(pack(many,buys=legs),folded_tape_id_alias))
        def padded(symbol, count, spaces):
            return b"".join(b" "*spaces+wire(quote(symbol,seq=i+1)) for i in range(count))
        too_large=command(pack({"DEMO_A":padded("DEMO_A",25,550)}))
        assert too_large.returncode == 1 and not too_large.stdout and b"quote fixture differs" in too_large.stderr
        small=padded("DEMO_A",20,550)
        assert 13_500 < len(small) < 16*1024
        def add_instruments(d):
            for i in range(3,6):
                for original,row in zip(d[:3],enrich_row(i),strict=True):
                    original["instruments"].append(row)
        symbols=["DEMO_A","DEMO_B","DEMO_3","DEMO_4","DEMO_5"]
        total_tapes={symbol:padded(symbol,20,550) for symbol in symbols}
        oversize=command(pack(total_tapes,opening=opening_edit(add_instruments),
                              buys=[leg(f"leg-{i}",sym) for i,sym in enumerate(symbols)]))
        assert oversize.returncode == 1 and not oversize.stdout and b"Combined native tape byte ceiling" in oversize.stderr
        alias=store/"portfolio-scenario-cap-review"
        alias.write_bytes((FIX/"synthetic-quotes.jsonl").read_bytes())
        prior=subprocess.run(["dotnet",dll,"portfolio-scenario-cap-review","--max-quote-age-ms","250"],cwd=store,
                             capture_output=True,timeout=14)
        assert prior.returncode == 0 and len(prior.stdout.splitlines()) == 23 and not prior.stderr
        if output is not None:
            output.write_bytes(first_raw)
    print("PASS: exact native tape caps, chronological gate/evidence, limb-free atomic common basis across portfolio, no authority")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]) if len(sys.argv)>2 else None)
