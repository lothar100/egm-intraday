"""Exact synthetic fixture proof; detached oracles never enter the study."""
import csv
import hashlib
import io
import json
from decimal import Decimal
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
F = ROOT / "fixtures/synthetic-point-in-time-universe-v1"
O = ROOT / "tests/point_in_time_universe_literal"
PROFILE_ORDER = ("retired", "renewed", "receipt-equality-control")
ORACLE_PINS = {
    "route.tsv": "a99fb0f4a3d71b82efa9d0310ceaabd8c5dd6b00f26c7ae11abace8de8f6a137",
    "holding.tsv": "df1718ce5adff18484617c94a1bc5790080ab98b4ebbf52124c25593eeb1c88f",
    "native.tsv": "e64f1e15fef71fbd57156160a9f461c60dcdc32d6d6172ca0905ede74e080eee",
    "membership.tsv": "9018e374ca1312e7db1d18ff0aa9d18fafe76290fe255f4dced2d653de1d72b1",
    "distinctions.tsv": "1d981d9badbb0971700aa489fa89f0e65393b5936f38ee0fb567423faf6f6ab1",
    "terminals.tsv": "a0d9dca35e4bb5551606591588faaf6f43fde4cb398385483b516f662906dff8",
    "control.tsv": "2decb72cd8cf94b4a9d1c8bd7c4429bf14a22842c9327fcb3431ef4ada95b3d6",
    "clocks.tsv": "36a7a70be0094b727f991cc84549705b5ff29973e6dd98557b6b14ece253ab5b",
    "receipt-equality-control.tsv": "8e2e15cf7ecdd82ea792bc5d4a756a8763b28de88aff70111058570b5dda19a5",
    "receipt-equality-ledger.tsv": "25b6723a91da3cd094a8401a438fdb5303583945e1ce20e802128371194d2b66",
    "receipt-equality-native-suffix.tsv": "f83338426dbdbef3f62a366e92faef9967ea843f602872ca17d52e09738de8a5",
    "receipt-equality-mutation.tsv": "2ebd1c758cc0da1c3c21150947e38dd2c294a423107bd726fe01bb67699f0c9b",
    "receipt-equality-terminal.tsv": "cb456c8c6a1e0144686aeb803f0a27e5556d7cf44e1960a4989bd6527acc93c4",
    "receipt-equality-detached-viability.tsv": "76914e127ef26b993106f1461926d60d7dae38c2d76f4c0985cba174d635bd10",
    "negative.tsv": "80442fc45ee002a96fb9218f6e2f8fa2bc2da6b70ba61ef2653f6870d96cbf3e",
    "negative-splices.jsonl": "27036fff0cdb106647dddc8a9b83064062ffcf550b04205f746d8c040ae4394e",
    "refuse.stderr": "d7c39aef2806588bfa1f21ff0f8a3a745c18f85951782272028a17eae4415e53",
}
MANIFEST_PIN = "6e12a44d87a2218b06c4ba00bb1659e8c7cd309413dd5ad058e0deb48bc65bdc"
PRIMARY_PIN = "b6e96bd4e59523bd001824ab68d0d11f8ea10e79718d26ad7f6d3503c40a6175"


def sha(x):
    return hashlib.sha256(x).hexdigest()


def table(b):
    return list(csv.DictReader(io.StringIO(b.decode("ascii")), delimiter="\t"))


def num(v):
    return None if v == "-" else int(v)


def text(v):
    return None if v == "-" else v


def read_manifest(b):
    members = {}
    for line in b.decode("ascii").splitlines():
        role, chars, pin = line.split("\t")
        p = F / "roles" / (role + ".wire")
        assert role not in members and sha(p.read_bytes()) == pin and p.stat().st_size == int(chars)
        members[role] = (p, pin)
    return members


def check_position(got, held, slot, leaves, reserve, principal):
    side = None if slot is None else "sell" if reserve == 0 else "buy"
    assert got == {"held": held, "working": slot, "workingSide": side, "leaves": leaves,
                   "reservedBuyUnits": reserve, "diagnosticPrincipalCents": principal}
    assert all(type(got[k]) is int for k in ("held", "leaves", "reservedBuyUnits", "diagnosticPrincipalCents"))


def compare_edge(edge, oracle, *, extra=False):
    suffix = ("applyOrdinal", "cut", "actualNativeId", "orderId", "type", "result", "side",
              "fillUnits", "fillPriceSource", "fillPriceCents", "nativeQuoteReceipt", "nativeQuoteEvent", "acceptQuoteReceipt")
    primary = ("applyOrdinal", "physicalCut", "nativeId", "orderId", "type", "result", "side",
               "fillUnits", "fillFromOwnSide", "priceCents", "receiptTicks", "quoteSourceTicks", "priorSubmitReceiptTicks")
    vals = [oracle[k] for k in (suffix if extra else primary)]
    # The oracle names the trade disposition: a filled order has a native accepted action
    # with an actual fill and order.lifecycle=filled, not a native outcome token 'filled'.
    result = vals[5]
    assert result == ("filled" if vals[4] == "fill" else "accepted")
    vals[5] = "accepted";
    keys = ("index", "cut", "id", "order", "type", "nativeOutcome", "side", "fillUnits", "fillFrom", "fillCents",
            "receiptTicks", "quoteEventTicks", "priorSubmitReceiptTicks")
    assert {k: edge[k] for k in keys} == {k: (num(v) if i in {0, 1, 7, 9, 10, 11, 12} else text(v))
                                         for i, (k, v) in enumerate(zip(keys, vals, strict=True))}
    wire = edge["ledgerLine"]
    assert wire.endswith("\n") and wire.count("\n") == 1
    row = json.loads(wire, parse_float=Decimal)
    assert row["schemaVersion"] == 1 and row["kind"] == "action" and row["quoteResult"] == "ready"
    assert row["id"] == edge["id"] and row["line"] == edge["cut"] and row["index"] == edge["index"]
    assert row["type"] == edge["type"] and row["orderId"] == edge["order"]
    assert row["outcome"] == "accepted" and row["reason"] is None and row["originalIndex"] is None
    assert row["order"]["side"] == edge["side"] and row["order"]["orderId"] == edge["order"]
    assert row["order"]["outstanding"] == edge["position"]["leaves"]
    assert row["order"]["lifecycle"] == ("filled" if result == "filled" else "open")
    if edge["fillUnits"]:
        assert row["side"] is None and row["fill"]["side"] == edge["side"]
        assert row["fill"]["units"] == edge["fillUnits"] and row["fill"]["price"] * 100 == edge["fillCents"]
    else:
        assert row["side"] == edge["side"] and row["fill"] is None


def run():
    dotnet, binary, harness, out = sys.argv[1:]
    output = Path(out).resolve()
    output.mkdir()

    def invoked(exe, args, name):
        z = subprocess.run([dotnet, exe, *args], timeout=12, capture_output=True, check=False)
        (output / (name + ".stdout")).write_bytes(z.stdout)
        (output / (name + ".stderr")).write_bytes(z.stderr)
        (output / (name + ".status")).write_text(f"{z.returncode}\n", encoding="ascii")
        return z.returncode, z.stdout, z.stderr

    def good(exe, args, name):
        rc, out, err = invoked(exe, args, name)
        assert rc == 0 and not err and out.endswith(b"\n") and out.count(b"\n") == 1, (name, rc, err)
        return json.loads(out)

    data = {k: (O / k).read_bytes() for k in ORACLE_PINS}
    assert {k: sha(v) for k, v in data.items()} == ORACLE_PINS
    m = (F / "manifest.tsv").read_bytes()
    old = (F / "primary-manifest-v1.tsv").read_bytes()
    assert sha(m) == MANIFEST_PIN and sha(old) == PRIMARY_PIN and m.startswith(old)
    members = read_manifest(m)
    assert len(members) == 14 and len(read_manifest(old)) == 11
    assert set((F / "roles").rglob("*.wire")) == {p for p, _ in members.values()}

    def args(profile, overrides=None):
        key = "plans/" + profile
        p, _ = members[key]
        order = [e["role"] for e in json.loads(p.read_bytes())["roles"]]
        override = {} if overrides is None else overrides
        return [str(v) for k in [*order, key] for v in override.get(k, members[k])]

    tables = {k[:-4]: table(v) for k, v in data.items() if k.endswith(".tsv") and k != "negative.tsv"}
    pinned_clocks = {(o["book"], int(o["cut"])): o for o in tables["clocks"]}
    quote_rows = {}
    for role in ("A", "B"):
        for i, raw in enumerate(members["quotes/"+role][0].read_bytes().splitlines(keepends=True), 1):
            q, expected = json.loads(raw, parse_float=Decimal), pinned_clocks[(role, i)]
            assert sha(raw) == expected["nativeRawLfSha256"]
            assert q["sequence"] == i and q["receivedAtUtc"] != q["eventAtUtc"]
            quote_rows[role, i] = {"physicalLine": i, "rawLfSha256": sha(raw),
                                   "eventTicks": int(expected["sourceEventTicks"]), "receiptTicks": int(expected["quoteReceiptTicks"]),
                                   "bidCents": int(q["bid"] * 100), "askCents": int(q["ask"] * 100)}
    profiles = {}
    for profile in PROFILE_ORDER:
        measure = good(binary, args(profile), profile)
        cuts, terminals = measure["cuts"], measure["terminals"]
        expect_envelope = {"schemaVersion": 1, "domain": "egm-synthetic-point-in-time-universe-v1/result",
                           "syntheticOnly": True, "executionAuthority": False, "originAtUtc": "2032-04-12T15:00:00.0000000Z",
                           "principalPurpose": "fictionalPrincipalFromObservedNativeFillsNotBuyingPower"}
        assert {k: v for k, v in measure.items() if k not in {"cuts", "terminals"}} == expect_envelope
        assert measure["executionAuthority"] is False and measure["syntheticOnly"] is True
        assert len(cuts) == 13 and [m["book"] for m in terminals] == ["A", "B"]
        eq = profile == PROFILE_ORDER[2]
        scope = json.loads(members["opening"][0].read_bytes())["books"]
        roster = [json.loads(l) for l in members["roster/"+profile][0].read_bytes().splitlines()]
        proof = {m["revisionId"]: m for m in roster}
        by_role = {}
        for idx, row in enumerate(cuts, 1):
            assert row["cut"] == idx and row["quoteA"] == quote_rows["A", idx] and row["quoteB"] == quote_rows["B", idx]
            if not eq:
                position = next(o for o in tables["holding"] if o["profile"] in {"both", profile} and int(o["cut"]) == idx)
            for r, initial in zip(("A", "B"), scope, strict=True):
                if eq:
                    e = next(o for o in tables["receipt-equality-ledger"] if o["book"] == r and
                             int(o["fromCut"]) <= idx <= int(o["throughCut"]))
                    state = "unavailable" if e["proofRevision"] == "-" else "approved"
                    rev = e["proofRevision"]
                    check_position(row["book"+r], int(e["held"]), text(e["slot"]), int(e["outstanding"]),
                                   int(e["buyReserve"]), int(e["diagnosticPrincipal"]))
                else:
                    u = next(o for o in tables["membership"] if o["profile"] in {"both", profile} and o["book"] == r and
                             int(o["fromCut"]) <= idx <= int(o["throughCut"]))
                    state, rev = u["state"], u["revision"]
                    p = r.lower()
                    check_position(row["book"+r], int(position[p+"Held"]), text(position[p+"Slot"]), int(position[p+"Leaves"]),
                                   int(position[p+"ReservedBuyIncrement"]), int(position[p+"DiagnosticPrincipal"]))
                e = row["membership"+r]
                assert e["state"] == state and set(e) == {"state", "proof"}
                if rev == "-":
                    assert e["proof"] is None
                else:
                    s, p = proof[rev], e["proof"]
                    identity = initial["identity"]
                    assert s["identity"] == identity and p == {"book": r, "instrument": identity["instrument"],
                          "venue": identity["venue"], "observerSource": identity["rosterSource"],
                          "revision": rev, "receiptId": s["receiptId"], "sourcePublishedTicks": s["sourcePublishedTicks"],
                          "viewerReceiptTicks": s["observedReceiptTicks"], "effectiveFromEventTicks": s["effectiveFromEventTicks"],
                          "effectiveUntilExclusive": s["effectiveUntilEventTicksExclusive"]}
                    cut_clock = quote_rows[r, idx]
                    assert p["viewerReceiptTicks"] < cut_clock["receiptTicks"]
                    assert p["effectiveFromEventTicks"] <= cut_clock["eventTicks"] < p["effectiveUntilExclusive"]
                for decision in row["decisions"]:
                    if decision["book"] == r and decision["native"] is not None:
                        e = decision["native"]
                        assert (r, e["id"]) not in by_role
                        by_role[r, e["id"]] = e
            if eq and idx > 7:
                expected = {8: [("A", "FUTURE-08", "approved", "entrySubmitted", "AU8", None)],
                            9: [("A", "FUTURE-08", "approved", "nativeFill", "A8F", None)]}.get(idx, [])
            else:
                expected = [(e["book"], e["intent"], text(e["evidenceState"]), e["ruling"], text(e["nativeId"]), text(e["originalRuling"]))
                            for e in tables["route"] if e["profile"] in {"both", profile} and int(e["cut"]) == idx]
            got = [(e["book"], e["intent"], e["evidenceState"], e["ruling"],
                    e["native"]["id"] if e["native"] is not None else None, e["originalRuling"]) for e in row["decisions"]]
            assert got == expected, (profile, idx, got, expected)
            for e in row["decisions"]:
                assert e["originalCut"] == (6 if e["ruling"] == "exactReplayNoDispatch" else None)

        wanted = [e for e in tables["native"] if e["profile"] in {"both", profile}]
        extra = tables["receipt-equality-native-suffix"] if eq else []
        assert len(by_role) == len(wanted)+len(extra) == 6
        for e in wanted:
            compare_edge(by_role[e["book"], e["nativeId"]], e)
        for e in extra:
            compare_edge(by_role[e["book"], e["actualNativeId"]], e, extra=True)

        evidence = good(harness, ["measured", binary, *args(profile)], profile+"-measured-edges")
        assert evidence == [r+":"+e["id"] for (r, _), e in by_role.items()] == sorted(
            evidence, key=lambda v: (by_role[tuple(v.split(":"))]["cut"], v[0]))
        for t, b in zip(terminals, ("A", "B"), strict=True):
            oracle = next(o for o in tables["receipt-equality-terminal" if eq else "terminals"] if o["book"] == b and
                          (eq or o["profile"] == profile))
            assert t["cuts"] == int(oracle["cuts"])
            assert (t["applyCount"], t["submitCount"], t["fillCount"]) == tuple(int(oracle[k]) for k in ("nativeApplies", "submits", "fills"))
            check_position(t["position"], int(oracle["held"]), text(oracle["working"]), 0, 0, int(oracle["diagnosticPrincipal"]))
            close = t["finishLedgerLine"]
            assert close.endswith("\n") and close.count("\n") == int(oracle["complete"]) == 1
            c = json.loads(close)
            assert c["kind"] == "complete" and c["index"] == t["applyCount"]+1 and c["quoteCount"] == 13
            assert c["actionCount"] == t["applyCount"] and c["maxQuoteAgeMs"] == 250 and c["fillCount"] == t["fillCount"]
            assert c["quoteSha256"] == members["quotes/"+b][1] and c["orders"] == t["closedOrders"]
            assert c["position"] == t["position"]["held"] and c["workingOrderId"] is None
            history = t["historicalFills"]
            original = oracle["retainedOriginalHistoricalTrial" if eq else "originHistoricalTrial"]
            assert history[0]["origin"] == original and history[0]["fill"] == ("AF" if b == "A" else "BF")
            for fill in history:
                edge = by_role[b, fill["fill"]]
                assert (fill["order"], fill["side"], fill["units"], fill["priceCents"], fill["cut"]) == (
                    edge["order"], edge["side"], edge["fillUnits"], edge["fillCents"], edge["cut"])
        profiles[profile] = cuts

    retired, renewed, equality = [profiles[p] for p in PROFILE_ORDER]
    assert retired[:8] == renewed[:8]
    assert retired[:7] == renewed[:7] == equality[:7]
    assert retired[7]["membershipA"]["proof"] is None and renewed[7]["membershipA"]["proof"] is None
    assert equality[7]["membershipA"]["proof"]["revision"] == "RENEW-AEQ"
    assert all(row["membershipB"] == renewed[i]["membershipB"] == equality[i]["membershipB"] for i, row in enumerate(retired))

    old_v, new_v = tables["control"][0], tables["receipt-equality-detached-viability"][0]
    for mode, profile, native, cut, order in [
        ("otherwise-viable-c10", "retired", old_v["applyFresh"], 10, old_v["slotAfterFresh"]),
        ("otherwise-viable-c7", PROFILE_ORDER[2], new_v["offeredNativeId"], int(new_v["cut"]), new_v["afterWorking"]),
    ]:
        o = good(harness, [mode, binary, *args(profile)], mode)
        assert (o["cut"], o["beforeHeld"], o["beforeWorking"], o["id"], o["outcome"], o["held"], o["working"], o["principal"]) == (
            cut, 1, None, native, "accepted", 1, order, 899)
        assert o["actual"] == ["A:AE", "A:AF", "A:"+native] and json.loads(o["ledger"])["id"] == native
    for o in tables["receipt-equality-control"]:
        i = int(o["cut"])
        d = equality[i - 1]["decisions"][0]
        assert d["intent"] == o["attemptId"] and d["ruling"] == o["state"]
        assert (d["native"]["id"] if d["native"] is not None else "none") == o["expectedNativeApply"]
        clock = equality[i - 1]["quoteA"]
        assert (clock["receiptTicks"], clock["eventTicks"]) == (int(o["decisionReceiptTick"]), int(o["ownQuoteEventTick"]))
        assert int(o["revisionEffectiveFromTick"]) <= clock["eventTicks"]
        if o["onlyReceiptFenceStrictlyExcluded"] == "yes":
            future = equality[7]["membershipA"]["proof"]
            assert not int(o["observerReceiptTick"]) < clock["receiptTicks"]
            assert int(o["observerReceiptTick"]) <= clock["receiptTicks"] and future["viewerReceiptTicks"] == clock["receiptTicks"]
            assert future["effectiveFromEventTicks"] <= clock["eventTicks"] < future["effectiveUntilExclusive"]
    tripwire = tables["receipt-equality-mutation"][0]
    eq_cut = equality[int(tripwire["cut"])-1]
    assert [sum(e["native"] is not None for e in eq_cut["decisions"] if e["book"] == b) for b in ("A", "B")] == [
        int(tripwire["measuredAApply"]), int(tripwire["measuredBApply"])]
    assert [x["firstCut"] for x in tables["distinctions"]] == ["1", "6", "7", "8", "9", "10", "11", "10"]

    rebound = {(o["name"], o["profile"], o["role"]): (int(o["bytes"]), o["sha256"]) for o in table(data["negative.tsv"])}
    for i, spec in enumerate(data["negative-splices.jsonl"].splitlines(), 1):
        change = json.loads(spec)
        case, origin = change["name"], change["profile"]
        alternate = {}
        for splice in change["changes"]:
            role = splice["role"]
            old = members[role][0].read_bytes()
            lo, hi = splice["prefixBytes"], splice["prefixBytes"] + splice["removeBytes"]
            assert sha(old[lo:hi]) == splice["removeSha256"]
            new = old[:lo] + splice["insertAscii"].encode("ascii") + old[hi:]
            size, digest = rebound.pop((case, origin, role))
            assert len(new) == size and sha(new) == digest
            p = output / f"case-{i}-{role.replace('/', '-')}.wire"
            p.write_bytes(new)
            alternate[role] = (p, digest)
        assert len(alternate) == 2 and "plans/"+origin in alternate
        command = args(origin, alternate)
        for binding, p, digest in zip(json.loads(Path(command[-2]).read_bytes())["roles"], command[0:-2:2],
                                      command[1:-2:2], strict=True):
            contents = Path(p).read_bytes()
            assert sha(contents) == binding["sha256"] == digest and len(contents) == binding["bytes"]
        assert invoked(binary, command, "invalid-"+str(i)) == (2, b"", data["refuse.stderr"])
        assert invoked(harness, ["rebound", binary, *command], "semantic-"+str(i)) == (
            2, b"", b"semantic preflight refused; actual native apply count=0\n")
    assert i == 10 and not rebound
    assert all(sha(p.read_bytes()) == digest for p,digest in members.values())
    print(json.dumps({"syntheticOnly": True, "profiles": len(profiles), "physicalCuts": 39,
                      "nativeQuoteFrontiers": 78, "realNativeApply": 18, "actualFills": 9, "nativeCompletes": 6,
                      "samePrefixComparedUntil": {"twoPrimary": 8, "allThree": 7}, "realDisposable": 2,
                      "semanticZeroBeforeApply": 10, "closedOuterRefusals": 10, "manifestSha256": MANIFEST_PIN},
                     sort_keys=True))

if __name__ == "__main__":
    run()
