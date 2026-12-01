#!/usr/bin/env python3
"""Separate synthetic focused acceptance; do not add to run_offline.sh."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


SRC = Path(__file__).resolve().parents[1]
ROOT = SRC / "fixtures" / "synthetic-native-instrument-order-grid-v1"
EXPECT = SRC / "tests" / "native_order_grid_literal"
PIN = "6009fa2d1a5f72f65dd356d5b6b98dc37e9a3118c427db6906d23d53606e690e"
ROLES = ["contract","opening","quotes","actions","plan"]
ORACLE = {
    "path": "8b99b3248003534a4f5f05fbfddcbb115b26511df845a21f2d08c964eb4ea3e7",
    "boundaries": "1dd40dcbb302e2003bebf84a0ec8aad8f696d1ed80d94ccd9538d935be9a5ac3",
    "native": "cd0902dd885327250c946857a69faae541b0fa0f753008897c84c86b819fd3cd",
    "terminal": "8c3c10b837024833d948529ae9053af7e9a92a96c3293bc4a1c2e08a03af1dff",
    "clocks": "91ef410f2dfa722992cf1cf91a414a3b541ffffce8c059f2f64857f1e2d5853f",
    "probes": "c1d76adb90989e33d8a284c8359cc1c2821d326bfddd06f14621d9c4dc918239",
    "retry": "5fd7824bf8928e654eb724ab9a2de28365c2cff4d796b33e598379912a441871"
}
NEGATIVE = "01ca0788f66f25a66911dc8668789b839b734f0d58ff151f096979e850c353b0"
SPLICES = "4e5bfdd915d7a79fef06d8a38cd08a69a0ca0ff36b3f43df31aca7f964fa612e"
REFUSAL = b"Invalid sealed synthetic native instrument order-grid evidence.\n"

def sha(data):
    return hashlib.sha256(data).hexdigest()


def pinned(file, pin):
    raw = file.read_bytes()
    assert sha(raw) == pin, file
    return raw


def object_unique(pairs):
    value = dict(pairs)
    assert len(value) == len(pairs)
    return value


def js(data):
    return json.loads(data, object_pairs_hook=object_unique)


def cell(value):
    return str(value).lower() if type(value) is bool else str(value)


def table(header, rows):
    return ("\n".join("\t".join(map(cell, row)) for row in (header, *rows)) + "\n").encode("ascii")


def get(d, k, unless):
    return unless if d[k] is None else d[k]


def call(cmd, evidence, name, argv, rc=0):
    result = subprocess.run([*cmd, *argv], stdin=subprocess.DEVNULL, capture_output=True, timeout=8)
    assert len(result.stdout) < 196608 and len(result.stderr) < 4096
    for sfx, buf in (("stdout", result.stdout), ("stderr", result.stderr), ("exit", f"{result.returncode}\n".encode("ascii"))):
        (evidence / (name + "." + sfx)).write_bytes(buf)
    assert result.returncode == rc and result.stderr == (REFUSAL if rc else b""), (
        name, result.returncode, result.stderr, result.stdout[:250])
    assert result.stdout.endswith(b"\n") if rc == 0 else result.stdout == b""
    return result.stdout


def inventory():
    roles = {}
    for row in pinned(ROOT / "manifest.tsv", PIN).decode("ascii").splitlines():
        name, size, pin = row.split("\t")
        path = ROOT / "roles" / (name + ".wire")
        raw = pinned(path, pin)
        assert len(raw) == int(size) and name not in roles
        roles[name] = (str(path), pin, raw)
    assert list(roles) == ROLES and len(list((ROOT / "roles").rglob("*.wire"))) == len(ROLES)
    return roles


def observe(evidence, kind, rows):
    expected = pinned(EXPECT / (kind + ".tsv"), ORACLE[kind])
    header = expected.decode("ascii").splitlines()[0].split("\t")
    actual = table(header, rows)
    (evidence / ("observed-" + kind + ".tsv")).write_bytes(actual)
    assert actual == expected, (kind, actual.decode("ascii"))
    return len(rows)


def cells(d, names):
    return [get(d, x, "-") for x in names.split()]


def cuts(evidence, p, r):
    rows, caps, clocks, retries, calls = [], [], [], [], []
    values = p["cuts"]
    assert [v["cut"] for v in values] == list(range(1, 13))
    quotes = r["quotes"][2].splitlines(keepends=True)
    actions = [js(v) for v in r["actions"][2].splitlines()]
    assert p["scope"] == actions[1]["observation"]["scope"]
    for i, d in enumerate(values, 1):
        q = js(quotes[i-1])
        assert d["quoteRawLfSha256"] == sha(quotes[i-1]) and d["askCents"] == round(q["ask"] * 100)
        assert d["nativeQuote"] == "ready" and d["receiptOffsetTicks"] == i * 1000000
        assert d["eventOffsetTicks"] == d["receiptOffsetTicks"] - 100000
        assert d["observation"] == actions[i-1]["observation"]["type"]
        state = d["working"]
        leaves = 0 if state is None else state["leaves"]
        pending = False if state is None else state["cancelPending"]
        if state is not None:
            assert state["id"] == "OB" and type(leaves) is int and type(pending) is bool
        assert d["chargedLeavesCents"] == leaves * 105
        rows.append([i, *cells(d, "nativeQuote askCents observation decision actualNative heldAfter"), leaves, pending,
                     *cells(d, "acceptedLimitCents chargedLeavesCents releasedLeavesCents")])
        if d["actualNative"] is not None:
            calls.append("A:" + d["actualNative"])
        if d["boundary"] is not None:
            a = d["boundary"]
            caps.append([i, *cells(a, "intent validLimitTick validQuantityStep submittedQuantity requestedLimitCents "
                                  "exactSubmittedOrderValueCents minOk nativePotentialRoomBefore nativeCapOk cashCapCents "
                                  "cashCapOk askCents askValuedQuantityCents askBelowOrAtLimit")])
            assert a["intent"] == actions[i-1]["observation"]["intentId"]
            assert a["submittedQuantity"] == actions[i-1]["observation"]["quantity"]
            assert a["requestedLimitCents"] == actions[i-1]["observation"]["limitCents"]
            assert a["exactSubmittedOrderValueCents"] == a["submittedQuantity"] * a["requestedLimitCents"]
        if i in range(5, 11):
            at = d["actualAcceptingSubmitReceiptTicks"]
            if at is not None:
                assert at == values[4]["receiptOffsetTicks"]
            clocks.append([i, d["eventOffsetTicks"], d["receiptOffsetTicks"], "-" if at is None else at,
                           "-" if at is None else d["eventOffsetTicks"] > at, "-" if at is None else d["receiptOffsetTicks"] > at,
                           get(d, "actualNative", "-")])
        if (old := d["retry"]) is not None:
            retries.append([i, old["originalCut"], old["originalIntent"], old["priceChange"], d["decision"],
                            old["capReevaluated"], old["nativeApplied"]])
    for name, result, count in (("path", rows, 12), ("boundaries", caps, 4), ("clocks", clocks, 6), ("retry", retries, 1)):
        assert observe(evidence, name, result) == count
    return calls


def native(evidence, p, r, call_ids):
    assert p["nativeWire"].endswith("\n")
    w = [js(l) for l in p["nativeWire"].splitlines()]
    got = []
    for e, raw in zip(p["ledger"], w[:-1], strict=True):
        assert raw["schemaVersion"] == 1 and raw["kind"] == "action" and raw["quoteResult"] == "ready"
        assert raw["outcome"] == "accepted" and raw["reason"] is None and raw["originalIndex"] is None
        for a, b in (("index", "index"), ("physicalCut", "line"), ("operation", "type"), ("actionId", "id"),
                     ("orderId", "orderId"), ("commandUnits", "units"), ("heldAfter", "position")):
            assert (type(e[a]), e[a]) == (type(raw[b]), raw[b])
        o = raw["order"]
        assert o["orderId"] == raw["orderId"] and o["side"] == "buy"
        for a, b in (("orderOriginal", "original"), ("orderFilled", "filled"), ("orderCanceled", "canceled"),
                     ("orderLeaves", "outstanding"), ("cancelPending", "cancelPending"), ("lifecycle", "lifecycle")):
            assert (type(e[a]), e[a]) == (type(o[b]), o[b])
        if (f := raw["fill"]) is None:
            assert e["fillUnits"] == 0 and e["fillCents"] is None
        else:
            q = js(r["quotes"][2].splitlines()[e["physicalCut"] - 1])
            assert (f["id"], f["orderId"], f["side"], f["units"]) == (e["actionId"], e["orderId"], "buy", e["fillUnits"])
            assert f["price"] == q["ask"] == e["fillCents"] / 100
        at = p["cuts"][e["physicalCut"] - 1]
        assert e["eventOffsetTicks"] == at["eventOffsetTicks"] and e["receiptOffsetTicks"] == at["receiptOffsetTicks"]
        assert e["acceptedSubmitReceiptOffsetTicks"] == at["actualAcceptingSubmitReceiptTicks"]
        got.append(cells(e, "index physicalCut operation actionId orderId commandUnits fillUnits fillCents orderOriginal "
                            "orderFilled orderCanceled orderLeaves lifecycle cancelPending heldAfter"))
    assert observe(evidence, "native", got) == 5
    assert ["A:" + row["id"] for row in w[:-1]] == call_ids
    end, last = p["terminal"], w[-1]
    assert last["kind"] == "complete" and last["quoteSha256"] == r["quotes"][1] and last["maxQuoteAgeMs"] == 250
    assert end["orders"] == last["orders"] and len(last["orders"]) == 1
    for a, b in (("quoteCount", "quoteCount"), ("nativeCompleteIndex", "index"), ("nativeApplyCount", "actionCount"),
                 ("actualFillCount", "fillCount"), ("held", "position"), ("working", "workingOrderId")):
        assert (type(end[a]), end[a]) == (type(last[b]), last[b])
    o = end["orders"][0]
    assert observe(evidence, "terminal", [[*cells(end, "quoteCount nativeCompleteIndex nativeApplyCount actualFillCount held "
                          "working executableBuyLeaves"), *cells(o, "orderId original filled canceled lifecycle"),
                          p["nominalChargedLeavesCents"]]]) == 1


def probes(witness, evidence, argv, r, call_ids):
    results = []
    for name, cut in (("tickQuantityIsNativeViable", 2), ("stepQuantityIsNativeViable", 3), ("minQuantityIsNativeViable", 4),
                      ("nativePrimitiveHasNoEffectiveOrderLimit", 7)):
        v = js(call(witness, evidence, name, ["detached", str(cut), *argv]))
        wire = [js(row) for row in v["wire"].splitlines()]
        e, end = wire[-2:]
        assert v["cut"] == cut == e["line"] and e["kind"] == "action" and e["outcome"] == "accepted"
        assert end["quoteSha256"] == r["quotes"][1] and end["quoteCount"] == 12 and end["kind"] == "complete"
        assert v["edge"]["actionId"] == e["id"] and v["edge"]["heldAfter"] == e["position"]
        assert len(wire) == v["prior"] + 2 and len(v["edges"]) == v["prior"] + 1
        assert v["edges"] == ["A:" + row["id"] for row in wire[:-1]]
        if cut == 7:
            assert [(a["id"], a["line"]) for a in wire[:2]] == [("SB", 5), ("FB1", 6)]
            assert v["edges"][:2] == call_ids[:2]
            assert e["fill"]["price"] == 1.10 and e["fill"]["units"] == 3
        else:
            assert v["prior"] == 0 and e["fill"] is None
        assert "A:" + e["id"] not in call_ids
        assert end["workingOrderId"] == e["orderId"] and end["orders"] == [e["order"]]
        results.append([name, cut, v["prior"], e["id"], e["orderId"], e["type"], e["units"], v["ask"], e["position"],
                        e["order"]["outstanding"], get(v["edge"], "fillCents", "-"), end["index"], 0])
    assert observe(evidence, "probes", results) == 4


def faults(cli, witness, evidence, roles, original):
    expected = {}
    for l in pinned(EXPECT / "negative.tsv", NEGATIVE).decode("ascii").splitlines()[1:]:
        claim, role, size, pin = l.split("\t")
        expected[(claim, role)] = (int(size), pin)
    cases, actually = set(), set()
    for line in pinned(EXPECT / "negative-splices.jsonl", SPLICES).splitlines():
        group = js(line)
        claim = group["name"]
        argv = original.copy()
        cases.add(claim)
        parent = evidence / claim
        parent.mkdir()
        for splice in group["changed"]:
            role = splice["role"]
            raw = roles[role][2]
            start, count = splice["prefixBytes"], splice["removeBytes"]
            assert sha(raw[start:start+count]) == splice["removeSha256"]
            alt = raw[:start] + splice["insertAscii"].encode("ascii") + raw[start+count:]
            assert alt != raw and (len(alt), sha(alt)) == expected[(claim, role)]
            actually.add((claim, role))
            slot = ROLES.index(role) * 2
            member = parent / (role.replace("/", "-") + ".wire")
            member.write_bytes(alt)
            argv[slot:slot+2] = [str(member), sha(alt)]
        if claim == "native-Ready-event-at-acceptance-is-not-a-fill":
            assert call(witness, evidence, "independent-event-tie-ready",
                        ["frontier-ready", argv[4]]) == b"ready 5000000 6000000\n"
        if claim == "same-receipt-never-at-or-after-filling-order-current-cut":
            assert call(witness, evidence, "independent-compound-receipt-tie",
                        ["frontier-invalid", argv[4]]) == b"invalid physical frontier\n"
        call(cli, evidence, "public-" + claim, ["rehearse", *argv], 1)
        assert call(witness, evidence, "semantic-" + claim, ["refuse", *argv]) == b"refused 0\n"
    assert len(cases) == 10 and actually == expected.keys()
    return len(cases)


def main():
    assert len(sys.argv) == 5
    host, dll, witness_dll, evidence = map(Path, sys.argv[1:])
    evidence.mkdir()
    cli, witness = [str(host), str(dll)], [str(host), str(witness_dll), str(dll)]
    rollen = inventory()
    assert pinned(EXPECT / "refuse.stderr", "14e436081ccb4e6f3b63efe5ed60f7cd8a612bfbb6cf91510e324c9c528f8fb3") == REFUSAL
    argv = [v for k in ROLES for v in rollen[k][:2]]
    p = js(call(cli, evidence, "measured", ["rehearse", *argv]))
    assert p["kind"] == "syntheticNativeInstrumentOrderGrid" and p["phase"] == "closed-native-grid"
    assert p["syntheticOnly"] is True and p["tradeOrAccountAuthority"] is False and p["nativeLimitParameterExists"] is False
    assert [p[k] for k in ("contractSha256", "openingSha256", "quotesSha256", "actionsSha256", "planSha256")] == argv[1::2]
    ids = cuts(evidence, p, rollen)
    native(evidence, p, rollen, ids)
    assert js(call(witness, evidence, "physical-applies", ["admit", *argv])) == ids
    probes(witness, evidence, argv, rollen, ids)
    for key in ("probe", "detached", "admit", "refuse"):
        call(cli, evidence, "no-cli-" + key, [key, *argv], 1)
    negatives = faults(cli, witness, evidence, rollen, argv)
    print(json.dumps(dict(focusedOnly=True, syntheticOnly=True, exactCuts=12, nativeQuoteFrontiers=12,
                          realNativeApply=5, actualFills=2, nativeCompletes=1, realDisposableNative=4,
                          coherentFaultZeroBeforeApply=negatives, closedOuterRefusals=negatives, noPublicBypass=4,
                          manifestSha256=PIN), separators=(",", ":")))


if __name__ == "__main__":
    main()
