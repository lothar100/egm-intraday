#!/usr/bin/env python3
"""Separate synthetic focused acceptance; do not add to run_offline.sh."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


SRC = Path(__file__).resolve().parents[1]
ROOT = SRC / "fixtures" / "synthetic-native-strategy-allocation-v1"
EXPECT = SRC / "tests" / "native_strategy_allocation_literal"
PIN = "0cf0bd915645d88f10a3626c8742ab60917705eb4eedf5b0ad1518374504d1c9"
ROLES = ["contract","roster","owner-witness","quotes/A","quotes/B","actions","plan"]
ORACLE = {
    "route": "e03464997797e4e6632bbe13e907c69860e8e0935c53f8582de6a7db3670e469",
    "native": "8603ce7584cc2adf6c11ede87a6f68861415534b37925943477abbdf87f14552",
    "close": "3cf8ced29f37c4ed6b9f0ac1d3c34f4748a32fa0eef9c13bff1f054b42973d25",
    "attribution": "0e3808fbc91a881b05a9635677cdb96a1fd777448d6aec7faa1e9ce5ef913392",
    "probes": "709d3f07c9f8f94e38bebc413a419925a30e8695fe50b3abef6c057acc8fbd40",
    "closes": "e8c6889db68ea8af0ff038c4e35f2b9c1a77f47b7af478316ec1da924dbb9ce4",
    "fences": "5f349667db6249263b80264902b7cc68d15c7022db5799d6b7bc41638ce40761"
}
NEGATIVE = "1ce5b77d8df6f8ae1b23e6f46777a0f7efdb29588144a7a6f0152ad2bbb6ec3d"
SPLICES = "d2f7c5e69eaadb98672cd22bb44a72063a95c2f687df1e5468542d39086e5ab9"
REFUSAL = b"Invalid sealed synthetic native strategy allocation evidence.\n"
OWNERS = ("manual", "alpha", "beta")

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


def leaves(book):
    return (book["working"] or {}).get("leaves", 0)


def order(book):
    return (book["working"] or {}).get("id", "-")


def part_leaves(books, owner_index):
    return sum(b["partitions"][owner_index]["buyLeaves"] for b in books)


def verify_cuts(evidence, p, roles, bound):
    cuts = p["cuts"]
    assert [c["cut"] for c in cuts] == list(range(1, 20))
    routes, fences = [], []
    ar = {
        3: "partialManualHitsWholeOnly", 7: "alphaAcrossBooksWouldExceedOwnCap", 8: "betaAcceptedWholeEquality",
        9: "requestDoesNotRelease", 10: "partialFillMovesOnlyOneIntoHeld", 12: "acceptedScopedNativeAckOnly",
        13: "genuineBFillClearsPhysicalWorkingSlot", 14: "oldDeniedRetainsNoApply", 15: "freshAlphaAtBothExactCaps",
        17: "ownerSlackPositiveWholeDenied", 18: "otherBookSameWholeDenial",
    }
    for i, c in enumerate(cuts, 1):
        before, after = c["before"], c["after"]
        assert all(type(c[k]) is int for k in ("wholeBefore", "currentWholeRoom", "wholeAfter", "actualCanceledUnits"))
        assert (before == cuts[i - 2]["after"]) if i > 1 else all(b["held"] == 0 and b["working"] is None for b in before)
        assert c["wholeBefore"] == sum((q["held"] + leaves(q)) * 100 for q in before)
        assert c["currentWholeRoom"] == 700 - c["wholeBefore"]
        assert c["wholeAfter"] == sum((q["held"] + leaves(q)) * 100 for q in after)
        for role, front, a, b in zip("AB", c["frontiers"], before, after, strict=True):
            scope = dict(account="fixture-allocation-account", venue="VENUE-ALLOCATION", role=role,
                         instrument="SYNTH-ALLOC-" + role, source="synthetic-allocation-" + role)
            assert front["scope"] == a["scope"] == b["scope"] == scope and front["status"] == "ready"
            raw = roles["quotes/" + role][2].splitlines(keepends=True)[i - 1]
            assert front["quoteRawLfSha256"] == sha(raw)
            assert front["receiptOffsetTicks"] == i * 1000000
            assert front["receiptOffsetTicks"] - front["eventOffsetTicks"] == 100000
            for b in (a, b):
                assert [r["owner"]["id"] for r in b["partitions"]] == list(OWNERS)
                assert all(type(v) is int and v >= 0 for r in b["partitions"] for v in (r["held"], r["buyLeaves"]))
                assert sum(r["held"] for r in b["partitions"]) == b["held"]
                assert sum(r["buyLeaves"] for r in b["partitions"]) == leaves(b)
                if (work := b["working"]) is not None:
                    owner = bound[(role, work["id"])]["owner"]
                    assert [r["owner"] for r in b["partitions"] if r["buyLeaves"]] == [owner]
        assert [r["owner"]["id"] for r in c["ownersAfter"]] == list(OWNERS)
        for q, row in enumerate(c["ownersAfter"]):
            assert row["held"] == sum(b["partitions"][q]["held"] for b in after)
            assert row["buyLeaves"] == part_leaves(after, q)
            gross = (row["held"] + row["buyLeaves"]) * 100
            assert row["allocatedGrossCents"] == (gross if q else None)
            assert row["hardCapCents"] == (None, 300, 400)[q]
        routes.append([i, *(v for b in after for v in (b["held"], leaves(b))),
                       *(v for row in c["ownersAfter"] for v in (row["held"], row["buyLeaves"])),
                       *cells(c, "wholeBefore currentWholeRoom currentOwnerCents proposedOwnerCents postOwnerRoom "
                              "wholeProposed postWholeRoom outcome actualNative wholeAfter")])
        if i in ar:
            fences.append([i, c["frontiers"][0]["receiptOffsetTicks"], *(order(b) for b in before),
                           part_leaves(before, 1), part_leaves(after, 1), part_leaves(after, 2),
                           c["actualCanceledUnits"], ar[i]])
    assert observe(evidence, "route", routes) == 19 and observe(evidence, "fences", fences) == 11
    assert p["terminalAccount"] == dict(wholeCurrentCents=700, owners=cuts[-1]["ownersAfter"])
    return [c["actualNative"] for c in cuts if c["actualNative"]]


def verify_native(evidence, p, roles, bound, route):
    native, close, attrib, closes, trace = [], [], [], [], []
    for role, book in zip("AB", p["books"], strict=True):
        assert book["scope"] == p["cuts"][0]["frontiers"][ord(role) - ord("A")]["scope"]
        assert book["nativeWire"].endswith("\n")
        wire = [js(row) for row in book["nativeWire"].splitlines()]
        for edge, raw in zip(book["ledger"], wire[:-1], strict=True):
            assert raw["kind"] == "action" and raw["schemaVersion"] == 1 and raw["quoteResult"] == "ready"
            assert raw["outcome"] == "accepted" and raw["reason"] is None and raw["originalIndex"] is None
            for k, q in (("index", "index"), ("physicalCut", "line"), ("actionId", "id"),
                         ("operation", "type"), ("commandUnits", "units"), ("heldAfter", "position")):
                assert (type(edge[k]), edge[k]) == (type(raw[q]), raw[q])
            o = raw["order"]
            key = bound[(role, raw["orderId"])]
            assert edge["orderVersion"] == key["orderVersion"] and edge["owner"] == key["owner"]
            assert raw["orderId"] == o["orderId"] and edge["orderSide"] == o["side"] == "buy"
            for k, q in (("orderOriginal", "original"), ("orderFilled", "filled"), ("orderCanceled", "canceled"),
                         ("orderLeaves", "outstanding"), ("lifecycle", "lifecycle"), ("cancelPending", "cancelPending")):
                assert (type(edge[k]), edge[k]) == (type(o[q]), o[q])
            assert edge["workingAfter"] == (o["orderId"] if o["outstanding"] else None)
            if raw["fill"] is None:
                assert edge["fillUnits"] == 0 and edge["fillCents"] is None
            else:
                f = raw["fill"]
                q = js(roles["quotes/" + role][2].splitlines()[raw["line"] - 1])
                assert (f["id"], f["orderId"], f["side"], f["units"]) == (
                    raw["id"], raw["orderId"], "buy", edge["fillUnits"])
                assert f["price"] == q["ask"] == edge["fillCents"] / 100
            trace.append((raw["line"], role + ":" + raw["id"], role))
            native.append([role, *cells(edge, "index physicalCut operation actionId"), raw["orderId"], key["owner"]["id"],
                           *cells(edge, "commandUnits fillUnits fillCents orderOriginal orderFilled orderCanceled orderLeaves "
                                  "lifecycle cancelPending heldAfter workingAfter")])
        t, last = book["terminal"], wire[-1]
        assert last["kind"] == "complete" and last["maxQuoteAgeMs"] == 250
        assert last["quoteSha256"] == roles["quotes/" + role][1] and last["orders"] == t["orders"]
        for k, q in (("quoteCount", "quoteCount"), ("nativeCompleteIndex", "index"), ("nativeApplyCount", "actionCount"),
                     ("actualFillCount", "fillCount"), ("held", "position"), ("working", "workingOrderId")):
            assert (type(t[k]), t[k]) == (type(last[q]), last[q])
        assert t["executableBuyLeaves"] == sum(o["outstanding"] for o in last["orders"] if o["orderId"] == t["working"])
        close.append([role, *cells(t, "quoteCount nativeCompleteIndex nativeApplyCount actualFillCount held executableBuyLeaves working"),
                      p["terminalAccount"]["wholeCurrentCents"]])
        closing = book["closingPartitions"]
        assert closing == p["cuts"][-1]["after"][ord(role) - ord("A")]["partitions"]
        for i, n in enumerate(closing):
            attrib.append([role, n["owner"]["id"], n["owner"]["version"], n["held"], n["buyLeaves"],
                           get(p["terminalAccount"]["owners"][i], "allocatedGrossCents", "-")])
        for order_row in last["orders"]:
            closes.append([role, order_row["orderId"], bound[(role, order_row["orderId"])]["owner"]["id"],
                           *cells(order_row, "original filled canceled outstanding lifecycle")])
    assert [i for _, i, _ in sorted(trace)] == route and len({c for c, _, _ in trace}) == 13
    for name, rows, count in (("native", native, 13), ("close", close, 2), ("attribution", attrib, 6), ("closes", closes, 4)):
        assert observe(evidence, name, rows) == count
    return trace


def controls(witness, evidence, args, roles, p, trace):
    rows = []
    # These cut indices and scoped accepted native prefixes come independently from the literal oracle,
    # not an inferred native opening. Each witness reconstructs its own real book from the exact inputs.
    table_rows = pinned(EXPECT / "native.tsv", ORACLE["native"]).decode("ascii").splitlines()[1:]
    prefix_table = [line.split("\t") for line in table_rows]
    for c, role in ((7, "B"), (17, "B"), (18, "A")):
        ordinals = [int(row[2]) for row in prefix_table if row[0] == role and int(row[2]) < c]
        ids = [role + ":" + row[4] for row in prefix_table if row[0] == role and int(row[2]) < c]
        observed = [(cut, tag) for cut, tag, rr in trace if rr == role and cut < c]
        assert observed == list(zip(ordinals, ids, strict=True))
        q = js(call(witness, evidence, "disposable-" + str(c),
                    ["disposable", role, str(c), ",".join(map(str, ordinals)), *args]))
        native = [js(s) for s in q["wire"].splitlines()]
        edge, end = native[-2:]
        assert q["cut"] == c and edge["line"] == c and edge["outcome"] == "accepted" and edge["type"] == "submit"
        assert edge["side"] == "buy" and edge["fill"] is None and edge["position"] == q["heldBefore"]
        assert edge["id"] == q["edge"]["actionId"] and edge["orderId"] == q["edge"]["orderVersion"]["id"]
        assert q["edge"]["owner"] == q["owner"]
        assert end["kind"] == "complete" and end["quoteCount"] == 19 and end["actionCount"] == len(ordinals) + 1
        assert end["quoteSha256"] == roles["quotes/" + role][1] and end["workingOrderId"] == edge["orderId"]
        assert end["orders"] == q["end"]["orders"] and end["orders"] == sorted(end["orders"], key=lambda o: o["orderId"])
        assert [(r["line"], r["id"]) for r in native[:-2]] == list(zip(ordinals, [s[2:] for s in ids], strict=True))
        assert q["edges"] == ids + [role + ":" + edge["id"]] and p["cuts"][c - 1]["actualNative"] is None
        assert q["ask"] == round(js(roles["quotes/" + role][2].splitlines()[c - 1])["ask"] * 100)
        leaves_now = edge["order"]["outstanding"]
        rows.append([c, role, q["owner"]["id"], len(ordinals), edge["id"], edge["orderId"], edge["units"], q["ask"],
                     q["heldBefore"], edge["position"], leaves_now, edge["position"] + leaves_now, True, end["index"], 0])
    assert observe(evidence, "probes", rows) == 3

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
    assert len(cases) == 10 and files == expected.keys()
    return len(cases)


def main():
    assert len(sys.argv) == 5
    host, dll, witness_dll, evidence = map(Path, sys.argv[1:])
    evidence.mkdir()
    cli = [str(host), str(dll)]
    witness = [str(host), str(witness_dll), str(dll)]
    roles = inventory()
    assert pinned(EXPECT / "refuse.stderr", "4612df54fa54401b5e8a72150e6e5ce93324f174266d90e00c615a6cba4e176e") == REFUSAL
    argv = [item for name in ROLES for item in roles[name][:2]]
    p = js(call(cli, evidence, "strategy-allocation", ["rehearse", *argv]))
    assert p["kind"] == "syntheticNativeStrategyAllocation" and p["phase"] == "closed-per-strategy-native-allocation"
    assert p["syntheticOnly"] is True and p["tradeOrAccountAuthority"] is False
    assert [p["contractSha256"], p["rosterSha256"], p["independentOwnerWitnessSha256"], *p["quotePins"],
            p["actionsSha256"], p["planSha256"]] == argv[1::2]
    bind = {(r["scope"]["role"], r["orderVersion"]["id"]): r for r in js(roles["owner-witness"][2])["rows"]}
    measured = verify_cuts(evidence, p, roles, bind)
    trace = verify_native(evidence, p, roles, bind, measured)
    assert js(call(witness, evidence, "actual-apply", ["admit", *argv])) == measured
    controls(witness, evidence, argv, roles, p, trace)
    for token in ("probe", "disposable", "admit", "refuse"):
        call(cli, evidence, "no-cli-" + token, [token, *argv], 1)
    faults = negatives(cli, witness, roles, evidence, argv)
    print(json.dumps(dict(focusedOnly=True, syntheticOnly=True, exactCuts=19, nativeQuoteFrontiers=38,
                          realNativeApply=13, actualFills=7, nativeCompletes=2, validWithheldOrReplay=4,
                          actualDisposableProbes=3, coherentFaultZeroBeforeApply=faults, closedOuterRefusals=faults,
                          noPublicBypass=4, manifestSha256=PIN), separators=(",", ":")))


if __name__ == "__main__":
    main()
