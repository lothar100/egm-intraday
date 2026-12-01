#!/usr/bin/env python3
"""Separate synthetic focused acceptance; do not add to run_offline.sh."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


SRC = Path(__file__).resolve().parents[1]
ROOT = SRC / "fixtures" / "synthetic-native-position-slots-v1"
EXPECT = SRC / "tests" / "native_position_slots_literal"
PIN = "3972e4daeaa1a17ba0ddcc53f71864fa930d3797bbbfa164b4465d4c2933ce51"
ROLES = ["contract","roster","quotes/A","quotes/B","quotes/C","actions","plan"]
ORACLE = {
    "route": "f061df4c59770bfbfe409aba31b82fe38d189ae3bded7b063bb900e123511e69",
    "native": "f7ddea905efbe0bfc6a7fb85d05dd07c6e1165f332cb37777c99cda57e500cec",
    "terminal": "21f1ef7e997b92b61266e7796588190a8c9bb4ea00f5477883e5021807673559",
    "orders": "808813bd693390e2bdd3962257335f61c6bf76887d44aefc930c25a5bbd4d48d",
    "wrong": "b07b21babf31d5493c8fd2823e6697da4c7c6dca65053cc59bdc93a20a71897f",
    "probe": "5e5bf842577cd3b8ee0c89cd42013e996587aa581bb76f7f83d559815af7a1c5",
    "clock": "8048cfbc247fb6525fbd416f89bd766cd73e327f16cd58bbec2b501df03d7e49"
}
NEGATIVE = "82a9f24d97b2b477099146f4d786c17b83cc8fb5da0af3d6b5328618fccf17e4"
SPLICES = "780ccd8981a8818eb3181d5def899bb87e2d6c65ddd86f3ad3f5dbd836588ac2"
REFUSAL = b"Invalid sealed synthetic native position slot evidence.\n"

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


def work(d):
    if d is None:
        return "-"
    assert set(d) == {"id", "leaves", "cancelPending"} and type(d["cancelPending"]) is bool and type(d["leaves"]) is int
    return f'{d["id"]}:{d["leaves"]}' + (":pending" if d["cancelPending"] else "")


def call(cmd, evidence, name, argv, rc=0):
    result = subprocess.run([*cmd, *argv], stdin=subprocess.DEVNULL, capture_output=True, timeout=8)
    assert len(result.stdout) < 131072 and len(result.stderr) < 4096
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


def roles_cell(value):
    return ",".join(value) or "-"


def pull(row, fields, null="~"):
    return [get(row, k, null) for k in fields.split()]


def cuts(evidence, payload, roles):
    flows = payload["cuts"]
    assert [q["cut"] for q in flows] == list(range(1, 20))
    routes, clocks = [], []
    clock_purpose = {
        12: "matchingRealBTerminalReturnsSlot",
        13: "originalDeniedAttemptNoRedispatch",
        14: "CStaleCannotBorrowOtherCurrentQuote",
        15: "AStaleCannotBorrowCCurrentQuote",
        16: "freshCUsesReturnedSlot",
        18: "sameInstrumentAZeroSlotDelta",
    }
    for cut in flows:
        raw = cut["cut"]
        front, holders = cut["frontiers"], cut["holdingsAfter"]
        for role, q, h in zip("ABC", front, holders, strict=True):
            scope = dict(account="fixture-slot-account", owner="fixture-slot-owner", venue="VENUE-SLOT",
                         role=role, instrument="SYNTH-SLOT-" + role, source="synthetic-position-slot-" + role)
            quote_bytes = roles["quotes/" + role][2].splitlines(keepends=True)[raw - 1]
            assert h["scope"] == q["scope"] == scope and q["quoteRawLfSha256"] == sha(quote_bytes)
            assert type(h["held"]) is int and h["occupied"] is (h["held"] != 0 or h["working"] is not None)
        assert [h["scope"]["role"] for h in holders if h["occupied"]] == cut["symbolsAfter"]
        expected_before = [] if raw == 1 else flows[raw-2]["symbolsAfter"]
        assert expected_before == cut["symbolsBefore"]
        null_proposal = "~" if cut["disposition"] == "quoteFrontierUnavailable" else "-"
        c = cut["money"]
        routes.append([raw, *(q["valuation"] for q in front),
                       *(v for h in holders for v in (h["held"], work(h["working"]))),
                       roles_cell(cut["symbolsBefore"]), cut["slotsBefore"], cut["slotRoomBefore"],
                       *pull(cut, "deltaSlotsForProposal slotsProposed slotSlackAfterProposal", null_proposal),
                       *pull(c, "wholeBeforeCents wholeRoomBeforeCents"),
                       *pull(c, "wholeProposedCents wholeSlackAfterProposalCents", null_proposal), cut["disposition"],
                       get(cut, "actualRoleNativeId", "-"), roles_cell(cut["symbolsAfter"]), cut["slotsAfter"],
                       get(c, "wholeAfterCents", "~"), cut["releasedSlotCount"], cut["actualReleasedReserveCents"]])
        if raw in clock_purpose:
            clocks.append([raw, *(v for q in front for v in pull(q, "eventOffsetTicks receiptOffsetTicks")),
                           cut["lastActualSlotReleaseReceiptOffsetTicks"],
                           *(q["strictFreshAfterActualRelease"] for q in front), clock_purpose[raw]])
    assert observe(evidence, "route", routes) == 19
    assert observe(evidence, "clock", clocks) == 6
    assert flows[8]["lastActualSlotReleaseReceiptOffsetTicks"] is None
    w = payload["wrongTerminal"]
    row = [w["observationCut"], w["source"]["role"], *pull(w, "realSourcePhysicalCut realSourceNativeIndex "
           "realSourceActionId realSourceLocalOrderId realSourceCanceled realSourceHeld"),
           w["target"]["role"], *pull(w, "claimedTargetActionId claimedTargetLocalOrderId claimedCanceledUnits "
           "targetActuallyStillPendingLeaves actionAfterCheck slotDelta")]
    assert observe(evidence, "wrong", [row]) == 1
    assert w["source"] == flows[8]["frontiers"][0]["scope"] and w["target"] == flows[9]["frontiers"][1]["scope"]
    return [r["actualRoleNativeId"] for r in flows if r["actualRoleNativeId"] is not None]


def native(evidence, payload, roles, measured):
    ledger, terminals, orders, trace = [], [], [], []
    assert len(payload["books"]) == 3
    for role, b in zip("ABC", payload["books"], strict=True):
        assert b["scope"] == payload["cuts"][-1]["frontiers"][ord(role) - ord("A")]["scope"]
        w = b["nativeWire"]
        assert w.endswith("\n")
        rows = [js(r) for r in w.splitlines()]
        for edge, raw in zip(b["ledger"], rows[:-1], strict=True):
            assert raw["schemaVersion"] == 1 and raw["kind"] == "action" and raw["quoteResult"] == "ready"
            assert raw["outcome"] == "accepted" and raw["reason"] is None and raw["originalIndex"] is None
            assert edge["boundOwner"] == b["scope"]["owner"]
            for a, k in (("index", "index"), ("physicalCut", "line"), ("actionId", "id"), ("operation", "type"),
                         ("orderId", "orderId"), ("commandUnits", "units"), ("heldAfter", "position")):
                assert (type(edge[a]), edge[a]) == (type(raw[k]), raw[k])
            for a, k in (("orderOriginal", "original"), ("orderFilled", "filled"), ("orderCanceled", "canceled"),
                         ("orderLeaves", "outstanding"), ("lifecycle", "lifecycle"), ("cancelPending", "cancelPending"),
                         ("orderSide", "side")):
                assert (type(edge[a]), edge[a]) == (type(raw["order"][k]), raw["order"][k])
            assert edge["workingAfter"] == (raw["orderId"] if raw["order"]["outstanding"] else None)
            if (fill := raw["fill"]) is None:
                assert edge["fillUnits"] == 0 and edge["fillCents"] is None
            else:
                assert (fill["id"], fill["orderId"], fill["side"], fill["units"]) == (
                    edge["actionId"], edge["orderId"], "buy", edge["fillUnits"])
                src_quote = js(roles["quotes/" + role][2].splitlines()[raw["line"] - 1])
                assert fill["price"] == src_quote["ask"] == edge["fillCents"] / 100
            trace.append((raw["line"], role + ":" + raw["id"]))
            ledger.append([role, *pull(edge, "index physicalCut operation actionId orderId boundOwner orderSide "
                          "commandUnits fillUnits fillCents orderOriginal orderFilled orderCanceled orderLeaves lifecycle "
                          "cancelPending heldAfter"), get(edge, "workingAfter", "-")])
        last = rows[-1]
        term = b["terminal"]
        assert last["kind"] == "complete" and last["quoteSha256"] == roles["quotes/" + role][1]
        assert last["maxQuoteAgeMs"] == 250 and term["orders"] == last["orders"] and term["role"] == role
        for a, k in (("quoteCount", "quoteCount"), ("nativeCompleteIndex", "index"), ("nativeApplyCount", "actionCount"),
                     ("actualFillCount", "fillCount"), ("held", "position"), ("working", "workingOrderId")):
            assert (type(term[a]), term[a]) == (type(last[k]), last[k])
        leaves = [r["outstanding"] for r in last["orders"] if r["orderId"] == term["working"]]
        assert len(leaves) <= 1 and term["executableBuyLeaves"] == sum(leaves)
        assert term["occupied"] is (term["held"] > 0 or sum(leaves) > 0)
        terminals.append([role, *pull(term, "quoteCount nativeCompleteIndex nativeApplyCount actualFillCount held "
                                      "working executableBuyLeaves occupied", "-")])
        orders.extend([role, *pull(order, "orderId side original filled canceled outstanding lifecycle cancelPending")]
                      for order in last["orders"])
    assert len({p for p, _ in trace}) == 11
    actual = [dep for _, dep in sorted(trace)]
    assert actual == measured
    assert observe(evidence, "native", ledger) == 11
    assert observe(evidence, "terminal", terminals) == 3
    assert observe(evidence, "orders", orders) == 4
    assert payload["terminalAccount"] == {"occupiedRoles": ["A", "C"], "wholeCurrentCents": 500}


def negatives(cli, witness, roles, evidence, clean):
    expected = {}
    lines = pinned(EXPECT / "negative.tsv", NEGATIVE).decode("ascii").splitlines()
    for row in lines[1:]:
        name, role, size, pin = row.split("\t")
        assert (name, role) not in expected
        expected[(name, role)] = (int(size), pin)
    splices = [js(row) for row in pinned(EXPECT / "negative-splices.jsonl", SPLICES).splitlines()]
    cases, files = set(), set()
    for group in splices:
        name = group["name"]
        cases.add(name)
        argv = clean.copy()
        parent = evidence / name
        parent.mkdir()
        for splice in group["changed"]:
            role = splice["role"]
            raw = roles[role][2]
            if "copyRole" in splice:
                mutated = roles[splice["copyRole"]][2]
            else:
                p, count = splice["prefixBytes"], splice["removeBytes"]
                assert sha(raw[p:p + count]) == splice["removeSha256"]
                mutated = raw[:p] + splice["insertAscii"].encode("ascii") + raw[p + count:]
            assert mutated != raw and expected[(name, role)] == (len(mutated), sha(mutated))
            files.add((name, role))
            slot = ROLES.index(role) * 2
            member = parent / (role.replace("/", "-") + ".wire")
            member.write_bytes(mutated)
            argv[slot:slot + 2] = [str(member), sha(mutated)]
        call(cli, evidence, "outer-" + name, ["rehearse", *argv], 1)
        assert call(witness, evidence, "inner-" + name, ["refuse", *argv]) == b"refused 0\n"
    assert len(cases) == 9 and files == expected.keys()
    return len(cases)


def main():
    assert len(sys.argv) == 5
    host, dll, witness_dll, evidence = map(Path, sys.argv[1:])
    evidence.mkdir()
    cli = [str(host), str(dll)]
    witness = [str(host), str(witness_dll), str(dll)]
    r = inventory()
    assert pinned(EXPECT / "refuse.stderr", "5e9ebf7f7923fef7aab1e3d885f8d8e5d934a0140aec6a70ec144245594bae95") == REFUSAL
    args = [item for name in ROLES for item in r[name][:2]]
    payload = js(call(cli, evidence, "position-slots", ["rehearse", *args]))
    assert payload["kind"] == "syntheticNativePositionSlots" and payload["phase"] == "closed-potential-position-slots"
    assert payload["syntheticOnly"] is True and payload["tradeOrAccountAuthority"] is False
    assert [payload["contractSha256"], payload["rosterSha256"], *payload["quotePins"], payload["actionsSha256"],
            payload["planSha256"]] == args[1::2]
    actual = cuts(evidence, payload, r)
    native(evidence, payload, r, actual)
    assert js(call(witness, evidence, "actual-apply", ["admit", *args])) == actual
    q = js(call(witness, evidence, "disposable-C", ["probe", *args]))
    a, z = [js(row) for row in q["wire"].splitlines()]
    assert a["kind"] == "action" and a["line"] == q["cut"] and a["id"] == q["id"] and a["outcome"] == "accepted"
    assert a["orderId"] == a["order"]["orderId"] and a["type"] == "submit" and a["side"] == "buy" and a["fill"] is None
    assert z["kind"] == "complete" and z["quoteCount"] == 19 and z["actionCount"] == 1 and z["fillCount"] == 0
    assert z["workingOrderId"] == a["orderId"] and z["orders"] == [a["order"]] and z["position"] == a["position"]
    assert z["quoteSha256"] == r["quotes/C"][1] and q["edges"] == ["C:" + a["id"]] and q["edges"][0] not in actual
    five = payload["cuts"][q["cut"] - 1]
    assert five["actualRoleNativeId"] is None
    assert observe(evidence, "probe", [[q["cut"], "C", a["id"], a["orderId"], a["units"], q["ask"],
           a["outcome"], a["position"], a["order"]["outstanding"], five["money"]["wholeProposedCents"],
           five["money"]["wholeSlackAfterProposalCents"], 0]]) == 1
    for mode in ("probe", "admit", "refuse"):
        call(cli, evidence, "no-cli-" + mode, [mode, *args], 1)
    faults = negatives(cli, witness, r, evidence, args)
    print(json.dumps(dict(focusedOnly=True, syntheticOnly=True, exactCuts=19, nativeQuoteFrontiers=57,
                          realNativeApply=11, actualFills=3, nativeCompletes=3, validNoDispatch=6,
                          disposableNativeC=1, coherentFaultZeroBeforeApply=faults, closedOuterRefusals=faults,
                          noPublicBypass=3, manifestSha256=PIN), separators=(",", ":")))


if __name__ == "__main__":
    main()
