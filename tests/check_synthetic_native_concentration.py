#!/usr/bin/env python3
"""Separate synthetic focused acceptance; do not add to run_offline.sh."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


SRC = Path(__file__).resolve().parents[1]
ROOT = SRC / "fixtures" / "synthetic-native-concentration-v1"
EXPECT = SRC / "tests" / "native_concentration_literal"
PIN = "cb5c490cbec33325e31c64e5baf7d3c2284a3b8e6da35b0d4331fe72654c2306"
ORACLE = {
    "route": "520e3e9364f7d3ab6d305eba16db9854c6f1974616601f13aaaed9876138a846",
    "native": "927bb50b459cf109e5f3e3f0e10de2dd5e1093b37b7e16458aa72e84d736d3a9",
    "terminal": "5e623abe43c9ea3b36a99ece733f7e7abe03fe7fb78aa01446b2d2a8bac79cb7",
    "recovery": "93be2cb5287fb24accb75df9a7f74a55a5b6629d850b840dbdf905627d4df70e",
    "negative": "e7c4a13fc43fd0635dc7e8c8ae50691631652af055d04ab93066f2f49aea5378",
    "refusal": "5ae317ac6c065a30cc009ff6e481785b8c3d6bd765ce34266aeb5678416508c1",
}
SPLICES = "a70bdd0b2e09045742fa7609f9eb7df3d02cf84838cfee1321cf206bd1e62892"
ARMS = ("same", "separate", "unavailable")
REFUSAL = b"Invalid sealed synthetic concentration evidence.\n"
ROUTE = ("arm cut valuationQuoteA valuationQuoteB actualHeldAAfter actualWorkingAAfter actualHeldBAfter actualWorkingBAfter "
         "wholeBefore wholeRoomBefore wholeProposed wholeSlackAfterProposal categoryBefore categoryRoomBefore categoryProposed "
         "categorySlackAfterProposal disposition actualNativeId wholeAfter actualReleasedCents").split()
NATIVE = ("arm role index physicalCut operation actionId orderId boundOwner orderSide commandUnits fillUnits fillCents orderOriginal "
          "orderFilled orderCanceled orderLeaves lifecycle cancelPending heldAfter workingAfter").split()
TERM = ("arm role quoteCount nativeCompleteIndex nativeApplyCount actualFillCount held working terminalOrder terminalStatus "
        "terminalOrderCanceled wholeCurrentCents groupRedCurrentCents groupBlueCurrentCents BMembership").split()
RECOVERY = ("cut AEventOffsetTicks AReceiptOffsetTicks BEventOffsetTicks BReceiptOffsetTicks priorActualTerminalCancelReceiptOffsetTicks "
            "AEventStrict ARxStrict BEventStrict BRxStrict typedMeaning").split()
MARKS = ("actualCancelTerminal", "originalAttemptReplayNeverRedispatch", "freshBProposalWithheldDespiteNativeReady",
         "freshBProposalEligibleForIndependentCaps", "genuineBoundFillUsesNativeAsk95WhereAccepted")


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
    assert len(result.stdout) < 65536 and len(result.stderr) < 4096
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
        f = ROOT / "roles" / (name + ".wire")
        raw = pinned(f, pin)
        assert len(raw) == int(size) and name not in roles
        roles[name] = (str(f), pin, raw)
    assert len(roles) == len(list((ROOT / "roles").rglob("*.wire"))) == 10
    return roles


def argv_mode(roles, arm):
    names = ("contract", "quotes/A", "quotes/B", "actions", "categories/" + arm, "plans/" + arm)
    return [p for k in names for p in roles[k][:2]]


def cuts(arm, payload, routes, recoveries):
    for row in payload["cuts"]:
        cells = []
        for k in ROUTE[1:]:
            if k in ("actualWorkingAAfter", "actualWorkingBAfter"):
                v = work(row[k])
            elif k == "actualNativeId":
                v = get(row, k, "-")
            elif k.startswith("category") or (k in ("wholeProposed", "wholeSlackAfterProposal")):
                v = get(row, k, "~" if row["newProposal"] else "-")
            else:
                v = get(row, k, "~")
            cells.append(v)
        routes.append([arm, *cells])
    assert [q["cut"] for q in payload["cuts"]] == list(range(1, 18))
    c = payload["cuts"]
    assert c[11]["actualNativeId"] == "CAN2" and c[11]["actualReleasedCents"] == 100
    assert not c[12]["newProposal"] and c[12]["wholeProposed"] is None and c[12]["actualNativeId"] is None
    assert c[13]["newProposal"] is True and c[13]["actualNativeId"] is None
    assert c[13]["valuationQuoteA"] == c[13]["valuationQuoteB"] == "ready"
    assert [q["actualNativeId"] for q in c[7:11]] == [None] * 4
    clocks = []
    for q, meaning in zip(c[11:16], MARKS, strict=True):
        names = ("aEventOffsetTicks", "aReceiptOffsetTicks", "bEventOffsetTicks", "bReceiptOffsetTicks",
                 "priorActualTerminalCancelReceiptOffsetTicks")
        values = [q[n] for n in names]
        assert all(type(v) is int for v in values)
        clocks.append([q["cut"], *values, *(v > values[-1] for v in values[:-1]), meaning])
    recoveries.append(clocks)


def native(arm, payload, argv, ledger, terminal):
    global_actions = []
    acct = payload["terminalAccount"]
    for role, pin in (("A", argv[3]), ("B", argv[5])):
        b = payload[role.lower()]
        wire = b["nativeWire"]
        assert wire.endswith("\n")
        decoded = [js(row) for row in wire.splitlines()]
        t = b["terminal"]
        for edge, raw in zip(b["ledger"], decoded[:-1], strict=True):
            assert raw["kind"] == "action" and raw["quoteResult"] == "ready" and raw["outcome"] == "accepted"
            assert raw["reason"] is None and raw["originalIndex"] is None and edge["boundOwner"] == "fixture-owner-abc"
            for a, k in (("index", "index"), ("physicalCut", "line"), ("actionId", "id"), ("operation", "type"),
                         ("orderId", "orderId"), ("commandUnits", "units"), ("heldAfter", "position")):
                assert edge[a] == raw[k], k
            for a, k in (("orderOriginal", "original"), ("orderFilled", "filled"), ("orderCanceled", "canceled"),
                         ("orderLeaves", "outstanding"), ("lifecycle", "lifecycle"), ("cancelPending", "cancelPending"),
                         ("orderSide", "side")):
                assert edge[a] == raw["order"][k], k
            if (fill := raw["fill"]) is None:
                assert edge["fillUnits"] == 0 and edge["fillCents"] is None
            else:
                assert (fill["id"], fill["orderId"], fill["side"], fill["units"], round(fill["price"] * 100)) == (
                    edge["actionId"], edge["orderId"], "buy", edge["fillUnits"], edge["fillCents"])
            global_actions.append((edge["physicalCut"], role + ":" + raw["id"]))
            ledger.append([arm, role, *(get(edge, k, "~" if k in ("commandUnits", "fillCents") else "-") for k in NATIVE[2:])])
        last = decoded[-1]
        assert last["kind"] == "complete" and last["quoteSha256"] == pin and last["maxQuoteAgeMs"] == 250
        assert t["orders"] == last["orders"] and len(t["orders"]) <= 1
        for a, k in (("quoteCount", "quoteCount"), ("nativeCompleteIndex", "index"), ("nativeApplyCount", "actionCount"),
                     ("actualFillCount", "fillCount"), ("held", "position"), ("working", "workingOrderId")):
            assert t[a] == last[k]
        end = t["orders"][0] if t["orders"] else {}
        terminal.append([arm, role, *(get(t, k, "-") for k in TERM[2:8]),
                         *(end.get(k, "-") for k in ("orderId", "lifecycle", "canceled")),
                         *(get(acct, k, "-") for k in TERM[11:-1]), acct["bMembership"]])
    order = [name for _, name in sorted(global_actions)]
    assert order == {
        "same": ["A:SA0", "A:FA0", "A:CAN1", "A:CAN2", "B:SB7", "B:FB7"],
        "separate": ["A:SA0", "A:FA0", "B:SB1", "B:FB1", "A:CAN1", "A:CAN2"],
        "unavailable": ["A:SA0", "A:FA0", "A:CAN1", "A:CAN2"],
    }[arm]
    return order


def negatives(cli, witness, roles, evidence):
    expected = {}
    lines = pinned(EXPECT / "negative.tsv", ORACLE["negative"]).decode("ascii").splitlines()
    for row in lines[1:]:
        name, arm, role, size, pin = row.split("\t")
        expected[(name, role)] = (int(size), pin, arm)
    splices = [js(row) for row in pinned(EXPECT / "negative-splices.jsonl", SPLICES).splitlines()]
    actual, files = set(), set()
    for entry in splices:
        name, arm = entry["name"], entry["arm"]
        actual.add(name)
        argv = argv_mode(roles, arm)
        labels = ("contract", "quotes/A", "quotes/B", "actions", "categories/" + arm, "plans/" + arm)
        parent = evidence / name
        parent.mkdir()
        for splice in entry["changed"]:
            role = splice["role"]
            raw = roles[role][2]
            if "copyRole" in splice:
                mutated = roles[splice["copyRole"]][2]
            else:
                p, count = splice["prefixBytes"], splice["removeBytes"]
                assert sha(raw[p:p + count]) == splice["removeSha256"]
                mutated = raw[:p] + splice["insertAscii"].encode("ascii") + raw[p + count:]
            assert mutated != raw and expected[(name, role)] == (len(mutated), sha(mutated), arm)
            files.add((name, role))
            slot = labels.index(role) * 2
            member = parent / (role.replace("/", "-") + ".wire")
            member.write_bytes(mutated)
            argv[slot:slot + 2] = [str(member), sha(mutated)]
        call(cli, evidence, "outer-" + name, ["rehearse", *argv], 1)
        assert call(witness, evidence, "inner-" + name, ["refuse", *argv]) == b"refused 0\n"
    assert len(actual) == 9 and files == expected.keys()
    return len(actual)


def main():
    assert len(sys.argv) == 5
    host, evidence_dll, witness_dll, evidence = map(Path, sys.argv[1:])
    evidence.mkdir()
    cli = [str(host), str(evidence_dll)]
    witness = [str(host), str(witness_dll), str(evidence_dll)]
    roles = inventory()
    assert pinned(EXPECT / "refuse.stderr", ORACLE["refusal"]) == REFUSAL
    r, n, t, clocks = [], [], [], []
    for arm in ARMS:
        argv = argv_mode(roles, arm)
        out = js(call(cli, evidence, arm, ["rehearse", *argv]))
        assert out["kind"] == "syntheticNativeConcentration" and out["phase"] == arm
        assert out["tradeOrCorrelationClaim"] is False and out["syntheticOnly"] is True
        assert [out[k] for k in ("contractSha256", "quoteASha256", "quoteBSha256", "actionsSha256", "categoriesSha256",
                                  "planSha256")] == argv[1::2]
        cuts(arm, out, r, clocks)
        actual = native(arm, out, argv, n, t)
        assert js(call(witness, evidence, arm + "-actual-edge", ["admit", *argv])) == actual
    assert clocks[0] == clocks[1] == clocks[2]
    for name, heads, rows in (("route", ROUTE, r), ("native", NATIVE, n), ("terminal", TERM, t),
                              ("recovery", RECOVERY, clocks[0])):
        actual = table(heads, rows)
        (evidence / f"observed-{name}.tsv").write_bytes(actual)
        assert actual == pinned(EXPECT / (name + ".tsv"), ORACLE[name]), name
    faults = negatives(cli, witness, roles, evidence)
    print(json.dumps(dict(focusedOnly=True, syntheticOnly=True, exactCuts=51, realNativeApply=16,
                          actualFills=5, nativeCompletes=6, validLateNoDispatch=3,
                          coherentFaultZeroBeforeApply=faults, closedOuterRefusals=faults,
                          manifestSha256=PIN), separators=(",", ":")))


if __name__ == "__main__":
    main()
