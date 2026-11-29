"""Drive real native paper and cost-basis modes; independently check exact FIFO economics."""
from copy import deepcopy
from fractions import Fraction
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_strategy_cost_sensitivity import digest, payload, pin, raw, run

ROOT = Path(__file__).resolve().parents[1]
FIXT = ROOT / "fixtures"
PLAN = FIXT / "synthetic-paper-cost-basis-plan-v1.json"
TAPE = FIXT / "synthetic-paper-cost-basis-quotes-v1.jsonl"
SCENARIO = FIXT / "synthetic-paper-cost-basis-scenario-v1.json"
MODE = "synthetic-paper-cost-basis"
OLD_TAPE = FIXT / "synthetic-quotes.jsonl"
OLD_FLAT = FIXT / "synthetic-paper-scenario.json"
OLD_OPEN = FIXT / "synthetic-paper-recap-open-scenario.json"
DAY = "2026-01-05"
OLD_FLAT_LEDGER_SHA = "6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b"
OLD_OPEN_LEDGER_SHA = "d5f8602fcb00c3cb769eddf13f8414d112b5f5012403f92a2c6e541be3eeb962"
OLD_FLAT_RECAP_SHA = "cc0ee65bda7bca5b07b1fcbf6795b1c15aaa67452966669cfef7a6563d9d08d7"
OLD_OPEN_RECAP_SHA = "d37624a64ef4f87f3d8bfc28c6d4f863ec585a9518d06e9617adcb20536c425e"
PLAN_SHA, TAPE_SHA, SCENARIO_SHA, LEDGER_SHA = "d038d92711426f7923e20e07088c84d559f739c034228719b0bb445d2a34efbe", "83a13f916bc99ecb021350923ceb295d37b11419c624f682efc679be9f154c53", "4764c41881dbeab5fb51285fcbd6b0e662ea63dade9ebd1192625bb80655e5fe", "eb03405a7689c349977b41886a6cc9cd1882cef0c52bdae308e1c6f7c8a29657"
REPORT_SHA = "fd4cf6f333c0b3c4fd7257097aef4272c5b6b31a7b02fbe45afcbbbc30fb4cf2"


def stamp(tick):
    return f"{DAY}T14:30:00.{tick:07}Z"


def quote(seq, tick, bid, ask=None, *, event=None, kind=None, market="open"):
    return dict(schemaVersion=1, source="synthetic", instrument="DEMO", sequence=seq,
                kind=kind or ("snapshot" if seq == 1 else "update"), eventAtUtc=stamp(tick if event is None else event),
                receivedAtUtc=stamp(tick), bid=str(bid), ask=str(ask if ask is not None else bid), marketStatus=market)


def tape(rows):
    # Keep exact authored decimal lexemes for numeric extremes, richer
    # native spellings and historical truncation/rounding probes.
    return "".join("{" + ",".join(json.dumps(k) + ":" + (v if k in ("bid", "ask") else json.dumps(v))
                                 for k, v in row.items()) + "}\n" for row in rows).encode()


def action(line, kind, ident, order, **extra):
    return dict(line=line, type=kind, id=ident, orderId=order, **extra)


def fixture(*, sale_units=3, sale_price="11", close=False):
    q = [quote(1, 10, "9", "10"), quote(2, 20, "11", "12"),
         quote(3, 30, "11", "12"), quote(3, 40, "11", "12", event=30),
         quote(4, 50, sale_price, "14"), quote(5, 60, "11", "13")]
    rows = [action(1, "submit", "buy-one", "B1", side="buy", units=2),
            action(1, "fill", "first-lot", "B1", units=2),
            action(2, "submit", "buy-two", "B2", side="buy", units=3),
            action(2, "fill", "second-lot", "B2", units=3),
            action(3, "submit", "sell-one", "S1", side="sell", units=5),
            action(3, "requestCancel", "cancel-sell", "S1"),
            action(4, "fill", "rejected-on-retry", "S1", units=1),
            action(5, "fill", "sell-cross-lots", "S1", units=sale_units),
            action(5, "fill", "sell-cross-lots", "S1", units=sale_units),
            action(5, "confirmCancel", "confirm-sell", "S1")]
    if close:
        rows += [action(6, "submit", "sell-two", "S2", side="sell", units=5-sale_units),
                 action(6, "fill", "sell-final", "S2", units=5-sale_units)]
    return q, rows


def scenario_for(q, actions):
    return dict(schemaVersion=1, quoteSha256=digest(q), actions=actions)


def plan_for(q, a, l, fee="0.5", **edits):
    result = dict(schemaVersion=1, kind="syntheticPaperCostBasisPlan", source="synthetic", instrument="DEMO",
                  fixtureDateUtc=DAY, accountingConvention="fifoFromFlatPerFilledUnitEachSide", maxQuoteAgeMs=250,
                  feePerUnitEachSide=fee, quoteSha256=digest(q), scenarioSha256=digest(a), ledgerSha256=digest(l))
    result.update(edits)
    return result


def native(dll, args, **kw):
    result = run(dll, args, **kw)
    assert result.returncode == 0 and not result.stderr and result.stdout, result
    return result.stdout


def native_ledger(dll, quote_path, scenario_path):
    return native(dll, ["paper", quote_path, "--scenario", scenario_path, "--max-quote-age-ms", "250"])


def call(dll, paths, pins=None, **kw):
    args = [entry for pair in zip(paths, pins or map(pin, paths), strict=True) for entry in pair]
    return run(dll, [MODE, *args], **kw)


def prepared(dll, root, rows, actions, *, fee="0.5", quote_bytes=None, ledger_bytes=None, plan_edits=None, plan_bytes=None):
    p, q, a, l = tuple(root / f"private cost input {name}" for name in ("plan.json", "quotes.jsonl", "scenario.json", "ledger.jsonl"))
    source = tape(rows) if quote_bytes is None else quote_bytes
    scen = raw(scenario_for(source, actions))
    q.write_bytes(source)
    a.write_bytes(scen)
    ledger = native_ledger(dll, q, a) if ledger_bytes is None else ledger_bytes
    l.write_bytes(ledger)
    p.write_bytes(raw(plan_for(source, scen, ledger, fee, **(plan_edits or {}))) if plan_bytes is None else plan_bytes)
    return p, q, a, l


def shape(result):
    r = payload(result)
    assert set(r) == {"schemaVersion", "kind", "source", "instrument", "fixtureDateUtc", "quoteWindow",
                      "accountingConvention", "units", "feePerUnitEachSide", "maxQuoteAgeMs", "provenance", "totals",
                      "ending", "fills", "openLots", "syntheticOnly", "exactReplayVerified", "marksCalculated",
                      "accountEquityCalculated", "returnsCalculated", "tradingAuthority"}
    assert (r["schemaVersion"], r["kind"], r["source"], r["instrument"]) == (1, "syntheticPaperFillCostBasis", "synthetic", "DEMO")
    assert (r["fixtureDateUtc"], r["quoteWindow"], r["units"],
            r["accountingConvention"]) == (DAY, "authoredUtcDateOnly", "fictionalQuoteUnits", "fifoFromFlatPerFilledUnitEachSide")
    assert r["syntheticOnly"] is r["exactReplayVerified"] is True
    assert not any(r[key] for key in ("marksCalculated", "accountEquityCalculated", "returnsCalculated", "tradingAuthority"))
    assert set(r["provenance"]) == {"planSha256", "quoteSha256", "scenarioSha256", "ledgerSha256", "quoteRecords", "actionRecords"}
    final = r["ending"]
    assert final["unresolvedExposure"] == (final["heldUnits"] != 0 or final["workingOrder"] is not None)
    assert final["fullSessionNet"] == (None if final["unresolvedExposure"] else r["totals"]["realizedNet"])
    return r


def exact_oracle(report, ledger):
    """Separate Python rational FIFO and independently decoded *native* accepted fills."""
    data = [json.loads(row, parse_float=Fraction) for row in ledger.splitlines()]
    native = [r for r in data[:-1] if r["outcome"] == "accepted" and r["fill"] is not None]
    assert len(native) == report["totals"]["fillCount"] == len(report["fills"])
    fee = Fraction(report["feePerUnitEachSide"])
    bought = sold = units = 0
    raw_buy = raw_sell = in_fees = out_fees = matched_raw = matched_buy_fees = realized_gross = realized_net = Fraction(0)
    lots = []
    for fill, row in zip(report["fills"], native, strict=True):
        real = row["fill"]
        side, n, price = real["side"], real["units"], real["price"]
        assert (fill["origin"]["fillId"], fill["origin"]["orderId"], fill["origin"]["actionIndex"],
                fill["origin"]["quoteLine"], fill["side"], fill["units"], Fraction(fill["unitPrice"])) == (
            real["id"], real["orderId"], row["index"], row["line"], side, n, price)
        assert Fraction(fill["gross"]) == n * price and Fraction(fill["feePaid"]) == n * fee
        gross = net = Fraction(0)
        if side == "buy":
            assert not fill["allocations"]
            lots.append([row["index"], real["id"], n, n, price])
            raw_buy += n * price
            in_fees += n * fee
            bought += n
            units += n
        else:
            raw_sell += n * price
            out_fees += n * fee
            sold += n
            units -= n
            remaining_to_sell = n
            for allocation in fill["allocations"]:
                index, fill_id, _initial, left, buy_price = lots[0]
                taken = min(remaining_to_sell, left)
                assert taken > 0
                expected_attr = dict(buyActionIndex=index, buyFillId=fill_id, units=taken)
                assert {k: allocation[k] for k in expected_attr} == expected_attr
                purchase, sale, each_fee = taken * buy_price, taken * price, taken * fee
                assert {k: Fraction(allocation[k]) for k in set(allocation)-set(expected_attr)} == dict(
                    buyGross=purchase, attributedBuyFee=each_fee, saleGross=sale, attributedSaleFee=each_fee,
                    grossGain=sale-purchase, netGain=sale-purchase-2*each_fee)
                gross += sale - purchase
                net += sale - purchase - 2 * each_fee
                matched_raw += purchase
                matched_buy_fees += each_fee
                remaining_to_sell -= taken
                lots[0][3] -= taken
                if lots[0][3] == 0:
                    lots.pop(0)
            assert remaining_to_sell == 0
        realized_gross += gross
        realized_net += net
        unmarked = sum(x[3] * (x[4]+fee) for x in lots)
        cash = raw_sell - raw_buy - in_fees - out_fees
        assert cash == realized_net - unmarked
        assert fill["heldUnits"] == units == row["position"]
        for key, value in dict(realizedGrossDelta=gross, realizedNetDelta=net, unmarkedInventoryBasis=unmarked,
                               cumulativeRealizedNet=realized_net, cumulativeNetCash=cash).items():
            assert Fraction(fill[key]) == value, (key, fill, value)
    assert len(report["openLots"]) == len(lots)
    for row, (index, fill_id, original, left, price) in zip(report["openLots"], lots, strict=True):
        assert (row["origin"]["actionIndex"], row["origin"]["fillId"], row["originalFilledUnits"], row["remainingUnits"]) == (
            index, fill_id, original, left)
        for key, value in dict(unitBuyPrice=price, originalBuyFeePerUnit=fee, remainingGrossCost=left*price,
                               remainingBuyFee=left*fee, unmarkedBasis=left*(price+fee)).items():
            assert Fraction(row[key]) == value
    summary = data[-1]
    assert summary["kind"] == "complete" and summary["position"] == units == report["ending"]["heldUnits"]
    current_working = next((o for o in summary["orders"] if o["orderId"] == summary["workingOrderId"]), None)
    assert report["ending"]["workingOrder"] == current_working
    totals = report["totals"]
    assert (totals["boughtUnits"], totals["soldUnits"]) == (bought, sold)
    for key, value in dict(grossPurchaseCost=raw_buy, grossSaleProceeds=raw_sell, buyFeesPaid=in_fees, saleFeesPaid=out_fees,
                           totalFeesPaid=in_fees+out_fees, matchedBuyGross=matched_raw, matchedBuyFees=matched_buy_fees,
                           realizedGross=realized_gross, realizedNet=realized_net, grossCashMovement=raw_sell-raw_buy,
                           netCashMovement=raw_sell-raw_buy-in_fees-out_fees, unmarkedBasis=sum(x[3]*(x[4]+fee) for x in lots)).items():
        assert Fraction(totals[key]) == value, (totals, key, value)


def reject(result, why=None, code=1):
    assert result.returncode == code and not result.stdout and result.stderr, result
    if why is not None:
        assert why in result.stderr, result
    assert b"private cost input" not in result.stderr and b"untrusted-tail" not in result.stderr, result


def baseline(dll, root, out):
    q, actions = fixture()
    assert tape(q) == TAPE.read_bytes() and json.loads(SCENARIO.read_bytes()) == scenario_for(tape(q), actions)
    ledger = root / "native-sample-ledger.jsonl"
    ledger.write_bytes(native_ledger(dll, TAPE, SCENARIO))
    paths = PLAN, TAPE, SCENARIO, ledger
    pins = PLAN_SHA, TAPE_SHA, SCENARIO_SHA, LEDGER_SHA
    assert tuple(map(pin, paths)) == pins
    exact = call(dll, paths, pins)
    r = shape(exact)
    assert digest(exact.stdout) == REPORT_SHA
    assert call(dll, paths, pins, zone="America/New_York", cwd=root).stdout == exact.stdout
    assert r["provenance"] == dict(zip(("planSha256", "quoteSha256", "scenarioSha256", "ledgerSha256"), pins),
                                   quoteRecords=6, actionRecords=10)
    exact_oracle(r, ledger.read_bytes())
    t = r["totals"]
    assert (t["grossPurchaseCost"], t["grossSaleProceeds"], t["matchedBuyGross"]) == ("56", "33", "32")
    assert (t["realizedGross"], t["realizedNet"], t["matchedBuyFees"], t["saleFeesPaid"]) == ("1", "-2", "1.5", "1.5")
    assert (t["unmarkedBasis"], t["netCashMovement"], t["totalFeesPaid"]) == ("25", "-27", "4")
    assert r["ending"] == dict(heldUnits=2, workingOrder=None, unresolvedExposure=True, fullSessionNet=None)
    assert [x["origin"]["actionIndex"] for x in r["fills"]] == [2, 4, 8]
    assert [x["units"] for x in r["fills"][-1]["allocations"]] == [2, 1]
    assert r["openLots"][0]["origin"]["fillId"] == "second-lot" and r["openLots"][0]["remainingUnits"] == 2
    ledger_records = [json.loads(x) for x in ledger.read_bytes().splitlines()]
    assert ledger_records[6]["outcome"] == "rejected" and ledger_records[8]["outcome"] == "duplicate"
    assert ledger_records[7]["order"]["cancelPending"] and ledger_records[9]["order"]["canceled"] == 2
    out.write_bytes(exact.stdout)

    modified_quotes = [*q, quote(6, 70, "70", "71")]
    next_ = prepared(dll, root, modified_quotes, actions)
    future = shape(call(dll, next_))
    exact_oracle(future, next_[-1].read_bytes())
    for key in ("totals", "ending", "fills", "openLots"):
        assert future[key] == r[key]
    assert future["provenance"]["quoteRecords"] == 7
    assert all(future["provenance"][key] != r["provenance"][key]
               for key in ("quoteSha256", "planSha256", "scenarioSha256", "ledgerSha256"))


def variation(dll, root):
    q, actions = fixture()
    paths = prepared(dll, root, q, actions[:-1])
    pending = shape(call(dll, paths))
    exact_oracle(pending, paths[-1].read_bytes())
    assert pending["ending"]["heldUnits"] == 2
    working = pending["ending"]["workingOrder"]
    assert working["side"] == "sell" and working["outstanding"] == 2 and working["cancelPending"]
    assert pending["ending"]["fullSessionNet"] is None and pending["totals"]["realizedNet"] == "-2"
    # Flat inventory with a live *synthetic* buy status has no resolved full-session scalar.
    for actions_ in ([], actions[:1], [actions[0], action(1, "requestCancel", "pending", "B1")],
                     [actions[0], action(1, "requestCancel", "pending", "B1"), action(1, "confirmCancel", "done", "B1")]):
        paths = prepared(dll, root, q, actions_)
        r = shape(call(dll, paths))
        exact_oracle(r, paths[-1].read_bytes())
        assert not r["fills"] and not r["openLots"] and r["totals"]["realizedNet"] == "0"
        if len(actions_) in (1, 2):
            assert r["ending"]["fullSessionNet"] is None and r["ending"]["workingOrder"]["outstanding"] == 2
        else:
            assert r["ending"]["fullSessionNet"] == "0"
    paths = prepared(dll, root, q, actions[:2])
    unrealized = shape(call(dll, paths))
    exact_oracle(unrealized, paths[-1].read_bytes())
    assert unrealized["totals"]["realizedNet"] == "0" and unrealized["ending"]["fullSessionNet"] is None

    for close in (False, True):
        q2, actions2 = fixture(sale_units=4, sale_price="13", close=close)
        paths = prepared(dll, root, q2, actions2, fee="0.1")
        r = shape(call(dll, paths))
        exact_oracle(r, paths[-1].read_bytes())
        if close:
            assert [x["realizedNetDelta"] for x in r["fills"] if x["side"] == "sell"] == ["7.2", "-1.2"]
            assert r["ending"]["fullSessionNet"] == r["totals"]["netCashMovement"] == "6"
        else:
            assert r["ending"]["fullSessionNet"] is None
            assert (r["totals"]["realizedNet"], r["totals"]["unmarkedBasis"], r["totals"]["netCashMovement"]) == (
                "7.2", "12.1", "-4.9")

    # Same native line and UTC tick can carry several accepted actions; chronology
    # of fills/consumption is not inferred from an order ID or a timestamp sort.
    ones = [quote(1, 10, "14", "15")]
    actions3 = []
    for i, (side, count) in enumerate((("buy", 2), ("buy", 3), ("sell", 4)), 1):
        actions3.extend((action(1, "submit", f"submit-{i}", f"O{i}", side=side, units=count),
                         action(1, "fill", f"fill-{i}", f"O{i}", units=count)))
    paths = prepared(dll, root, ones, actions3, fee="0")
    r = shape(call(dll, paths))
    exact_oracle(r, paths[-1].read_bytes())
    assert [row["origin"]["actionIndex"] for row in r["fills"]] == [2, 4, 6]
    assert [x["buyActionIndex"] for x in r["fills"][-1]["allocations"]] == [2, 4]

    # Native held units fit signed int at every event, while the cumulative
    # units and exact gross products over repeated cycles far exceed int/decimal.
    maximum_qty, maximum_price = 2**31-1, "79228162514264337593543950335"
    small_fee = "0.0000000000000000000000000001"
    sources = [quote(i, i, maximum_price) for i in range(1, 5)]
    actions4 = []
    for i, side in enumerate(("buy", "sell", "buy", "sell"), 1):
        actions4.extend((action(i, "submit", f"submit-{i}", f"O{i}", side=side, units=maximum_qty),
                         action(i, "fill", f"fill-{i}", f"O{i}", units=maximum_qty)))
    paths = prepared(dll, root, sources, actions4, fee=small_fee)
    r = shape(call(dll, paths))
    exact_oracle(r, paths[-1].read_bytes())
    assert r["totals"]["boughtUnits"] == r["totals"]["soldUnits"] == 2 * maximum_qty
    assert Fraction(r["totals"]["grossPurchaseCost"]) == int(maximum_price) * 2 * maximum_qty
    assert Fraction(r["ending"]["fullSessionNet"]) == -4 * maximum_qty * Fraction(small_fee)


def old_parity(dll, root):
    p = root / "zero-fee-plan.json"
    l = root / "retained-legacy-ledger.jsonl"
    for scenario, ledger_pin, recap_pin in ((OLD_FLAT, OLD_FLAT_LEDGER_SHA, OLD_FLAT_RECAP_SHA),
                                           (OLD_OPEN, OLD_OPEN_LEDGER_SHA, OLD_OPEN_RECAP_SHA)):
        first = native_ledger(dll, OLD_TAPE, scenario)
        l.write_bytes(first)
        assert pin(l) == ledger_pin
        p.write_bytes(raw(plan_for(OLD_TAPE.read_bytes(), scenario.read_bytes(), first, fee="0")))
        val = shape(call(dll, (p, OLD_TAPE, scenario, l)))
        exact_oracle(val, first)
        recap = native(dll, ["paper-recap", OLD_TAPE, "--scenario", scenario, "--ledger", l, "--max-quote-age-ms", "250"])
        assert digest(recap) == recap_pin
        cash = json.loads(native(dll, ["cash-report", l]))
        assert (val["totals"]["grossPurchaseCost"], val["totals"]["grossSaleProceeds"], val["totals"]["netCashMovement"]) == (
            cash["grossBuyCost"], cash["grossSellProceeds"], cash["netCashMovement"])
        assert native_ledger(dll, OLD_TAPE, scenario) == first
        if scenario == OLD_FLAT:
            assert val["totals"]["realizedNet"] == val["ending"]["fullSessionNet"] == "0.16"
        else:
            assert val["totals"]["realizedNet"] == "0" and val["totals"]["unmarkedBasis"] == "200.06"
            assert val["ending"]["fullSessionNet"] is None and val["ending"]["workingOrder"]["cancelPending"]


def adversaries(dll, root):
    q, actions = fixture()
    pristine = prepared(dll, root, q, actions)
    l0 = pristine[-1].read_bytes()
    for target in (l0.replace(b'"price":10', b'"price":11', 1), l0.replace(b'"position":2', b'"position":0', 1),
                   l0.rsplit(b"\n", 2)[0]+b"\n", l0 + b"{}\n", l0.replace(b'"index":2', b'"index":21', 1), l0[:-1]):
        assert target != l0
        reject(call(dll, prepared(dll, root, q, actions, ledger_bytes=target)), b"ledger mismatch")
    for fee in ("-0.1", "-0", "", "1.00", "0e0", "1e-28", ".5", "0.00000000000000000000000000001",
                "79228162514264337593543950336", "7922816251426433759354395033.51",
                "99999999999999999999999999999", "00.5"):
        reject(call(dll, prepared(dll, root, q, actions, ledger_bytes=l0, fee=fee)))
    for extra in (dict(fixtureDateUtc="2026-1-05"), dict(fixtureDateUtc="2026-01-06"), dict(instrument="demo"),
                  dict(source="other"), dict(accountingConvention="movingAverage"), dict(maxQuoteAgeMs=0),
                  dict(maxQuoteAgeMs=60_001), dict(quoteSha256="0"*64), dict(scenarioSha256="0"*64),
                  dict(ledgerSha256="0"*64), dict(unknown="untrusted-tail")):
        reject(call(dll, prepared(dll, root, q, actions, ledger_bytes=l0, plan_edits=extra)))
    for final in (
        dict(q[-1], source="untrusted-tail"), dict(q[-1], instrument="OTHER"),
        dict(q[-1], bid="1e0"), dict(q[-1], ask="0.10000000000000000000000000001"),
        dict(q[-1], bid="7922816251426433759354395033.51"),
        dict(q[-1], eventAtUtc="2026-01-06T14:30:00.0000060Z"),
        dict(q[-1], receivedAtUtc=stamp(60)[:-1]+"1Z"),
    ):
        paths = prepared(dll, root, q[:-1]+[final], actions, ledger_bytes=l0)
        reject(call(dll, paths))
    # The native lossless wire can still accept exact richer lexical or
    # scope inputs. Generate *genuine* matching native ledgers for these
    # so we isolate the stricter cost projection, not a stale ledger pin.
    for price in ("1e0", "11." + "0"*29):
        bad = prepared(dll, root, q[:-1] + [dict(q[-1], bid=price)], actions)
        reject(call(dll, bad), b"money")
    for foreign in (dict(source="untrusted-tail"), dict(instrument="OTHER")):
        bad = prepared(dll, root, [dict(row, **foreign) for row in q], actions)
        reject(call(dll, bad), b"outside the exact synthetic source or instrument")
    padded_clock = prepared(dll, root, q[:-1] + [dict(q[-1], receivedAtUtc=stamp(60)[:-1]+"0Z")], actions)
    reject(call(dll, padded_clock), b"exact authored UTC quote clocks")

    # Distinct from accepted native lexical variants: these quote-only
    # suffixes cannot now be made into a completed native ledger at all.
    # Keep the prior actual native action bytes as a hostile retained
    # evidence prefix, and coherently rebind its plausible terminal quote
    # digest. The cost parser must reject the raw token, not get a false
    # test pass from a stale plan/ledger/dataset hash.
    assert max(a["line"] for a in actions) < len(q)
    *valid_prefix, terminal = l0.splitlines(keepends=True)
    done = json.loads(terminal)
    assert done["kind"] == "complete" and done["quoteCount"] == len(q)
    prefix = b"".join(valid_prefix)
    for last, native_reason, cost_reason in (
        (dict(q[-1], bid="0.10000000000000000000000000001"), b"nativeQuotePricePrecisionV1", b"money"),
        (dict(q[-1], bid="7922816251426433759354395033.51"), b"nativeQuotePricePrecisionV1", b"money"),
        (dict(q[-1], receivedAtUtc=stamp(60)[:-1]+"1Z"), b"nativeQuoteTimestampPrecisionV1", b"exact authored UTC quote clocks"),
    ):
        rows = q[:-1] + [last]
        suspect = prefix + raw(done | dict(quoteSha256=digest(tape(rows))))
        paths = prepared(dll, root, rows, actions, ledger_bytes=suspect)
        _, quoted, scripted, _ = paths
        native_replay = run(dll, ["paper", quoted, "--scenario", scripted, "--max-quote-age-ms", "250"])
        assert native_replay.returncode == 1 and native_replay.stdout == prefix
        assert native_reason in native_replay.stderr and b"at line 6:" in native_replay.stderr
        reject(call(dll, paths), cost_reason)
    reject(call(dll, prepared(dll, root, q, actions, quote_bytes=tape(q) + b"{\"message\":\"untrusted-tail\"}\n", ledger_bytes=l0)))
    reject(call(dll, prepared(dll, root, q, actions, plan_bytes=b" "*8193, ledger_bytes=l0)), b"bounded")
    reject(call(dll, prepared(dll, root, q, actions, ledger_bytes=b" "*(8*1024*1024+1))), b"bounded")

    paths = prepared(dll, root, q, actions, ledger_bytes=l0)
    pins = tuple(map(pin, paths))
    for i in range(4):
        wrong = list(pins)
        wrong[i] = "0"*64
        reject(call(dll, paths, wrong))
        wrong[i] = pins[i].upper()
        reject(call(dll, paths, wrong))
    reject(call(dll, paths, (pins[0], pins[2], pins[1], pins[3])))
    reject(run(dll, [MODE]), b"Usage:", code=2)

    d = root / "special"
    d.mkdir()
    fifo, link, hard, directory = (d / x for x in ("fifo", "link", "hard", "dir"))
    os.mkfifo(fifo)
    link.symlink_to(paths[3])
    os.link(paths[3], hard)
    directory.symlink_to(paths[3].parent, target_is_directory=True)
    for f in (fifo, link, hard, directory / paths[3].name, d):
        reject(call(dll, (*paths[:3], f), pins))


def main():
    dll, out = map(Path, sys.argv[1:])
    with TemporaryDirectory(prefix="egm-cost-basis-") as temp:
        root = Path(temp)
        baseline(dll, root, out)
        variation(dll, root)
        old_parity(dll, root)
        adversaries(dll, root)
    print("PASS synthetic native paper FIFO cost basis: exact fill economics, unresolved terminal state and no forged ledger")


if __name__ == "__main__":
    main()
