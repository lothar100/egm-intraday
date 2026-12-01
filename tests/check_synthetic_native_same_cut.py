#!/usr/bin/env python3
"""Separate synthetic focused acceptance; do not add to run_offline.sh."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


SRC = Path(__file__).resolve().parents[1]
ROOT = SRC / "fixtures" / "synthetic-native-same-cut-admission-v1"
EXPECT = SRC / "tests" / "native_same_cut_literal"
PIN = "85685bca1c43080966193154f000a514d50e7c0e739eb9c003846bc0b2ae149d"
ROLES = ["contract","roster","priority","quotes/A","quotes/B-fill","quotes/B-cancel","cuts/fill","cuts/cancel","cuts/permuted-fill","plans/fill","plans/cancel","plans/permuted-fill"]
ORACLE = {
    "route": "c5a1b98b3c2845021a5c227cde58f715890bf3f56ac8fa223e081e172b678efd",
    "decisions": "cb3d8b6bd08a4a3f818f586c3c5387829a97f8c52d1932b4dd454ee3b9ede395",
    "native": "faaba596b59a4ed2aa86708e6f9f7f9f54a8c36eb47099d24d599b0556bfffd1",
    "terminal": "759d9b77d7a917f59b69665febb31537a5c0a465e241a1b302218816200e935e",
    "solo": "bd37ab3b504e7fd7667d2231fc2fadca64f11c3268dc658e1e6d9505f0200c2b",
    "clocks": "aff52332ef4d2f94ec2f36ae42a55a35ccd75cb029c5244492b3e7d7d3c76ea8",
    "ordinaryPrefix": "8decd1b27560d70ad0c5704168e9ece76a9098c2b2a236a258586df74cf8bbe8"
}
PROFILES = ("fill", "cancel", "permuted-fill")
NEGATIVE = "bd2ccb4b8ce196ede775d31ead2e273f84c54677aef2c56051e337f7bb5f7af0"
SPLICES = "e28531440f05d29dffd11d089d9e8e19f60ee041972eb961bb5df8c9427d130d"
REFUSAL = b"Invalid sealed synthetic native same-cut admission evidence.\n"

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


def working_label(b):
    value = b["working"]
    if value is None:
        return "-"
    assert set(value) == {"id", "leaves", "cancelPending"} and type(value["cancelPending"]) is bool
    assert type(value["leaves"]) is int and value["leaves"] > 0
    return value["id"] + (":pending" if value["cancelPending"] else "")


def labels(profile):
    return ("contract", "roster", "priority", "quotes/A", "quotes/B-" + ("cancel" if profile == "cancel" else "fill"),
            "cuts/" + profile, "plans/" + profile)


def args(roles, profile):
    return [p for k in labels(profile) for p in roles[k][:2]]


def route(profile, payload, roles):
    r, d, summary, edges = [], [], [], []
    cuts = payload["cuts"]
    assert [c["cut"] for c in cuts] == list(range(1, 10))
    tape = [js(v) for v in roles["cuts/" + profile][2].splitlines()]
    names = labels(profile)
    for cut, observed in zip(cuts, tape, strict=True):
        idx = cut["cut"]
        assert cut["wholeBefore"] == (0 if idx == 1 else cuts[idx - 2]["wholeAfter"])
        assert cut["wholeAfter"] == sum(100 * (b["held"] + (b["working"] or {}).get("leaves", 0))
                                         for b in cut["booksAfter"])
        assert all(type(cut[k]) is int for k in ("wholeBefore", "wholeAfter"))
        for i, (letter, front, book) in enumerate(zip("AB", cut["frontiers"], cut["booksAfter"], strict=True)):
            scope = dict(account="fixture-shared-cut-account", venue="VENUE-SHARED-CUT", role=letter,
                         instrument="SYNTH-CUT-" + letter, source="synthetic-shared-cut-" + letter)
            raw = roles[names[3 + i]][2].splitlines(keepends=True)[idx - 1]
            assert front["scope"] == book["scope"] == scope and front["state"] == "ready"
            assert front["quoteRawLfSha256"] == sha(raw)
            assert front["receiptOffsetTicks"] == idx * 1000000 and front["receiptOffsetTicks"] - front["eventOffsetTicks"] == 100000
        r.append([profile, idx, cut["wholeBefore"], cut["wholeAfter"],
                  *(v for b in cut["booksAfter"] for v in (b["held"], (b["working"] or {}).get("leaves", 0), working_label(b))),
                  cut["observation"], get(cut, "nativeApply", "-")])
        if cut["nativeApply"] is not None:
            edges.append(cut["nativeApply"])
        assert cut["receivedContenderIds"] == [q["intentId"] for q in observed["observation"].get("contenders", [])]
        for decision in cut["decisions"]:
            family = decision["cohort"]
            origin = decision["originalDecisionCut"]
            assert origin in (2, 3)
            trusted = next(p for p in tape[origin - 1]["observation"]["contenders"] if p["intentId"] == decision["intentId"])
            assert trusted["scope"] == decision["scope"] and trusted["owner"] == decision["owner"]
            d.append([profile, idx, family, decision["scope"]["role"],
                      *cells(decision, "intentId rank currentWholeCents proposedWholeCents roomAfterProjected outcome actualNative originalDecisionCut")])
        if idx <= 3:
            effects = cut["decisions"]
            summary.append([idx, *(v for b in cut["booksAfter"] for v in (b["held"], (b["working"] or {}).get("leaves", 0))),
                            cut["wholeAfter"], get(cut, "nativeApply", "-"),
                            sum(d["outcome"] == "conflictNoEntry" for d in effects),
                            next((d["intentId"] for d in effects if d["outcome"] == "admittedBuy"), "-"),
                            next((d["intentId"] for d in effects if d["outcome"] == "wholeHardCap"), "-")])
    assert payload["terminalAccount"]["wholeCurrentCents"] == cuts[-1]["wholeAfter"]
    return r, d, summary, edges


def native(profile, payload, roles, evidence, edges):
    n, t, clocks, order = [], [], [], []
    for i, (letter, book) in enumerate(zip("AB", payload["books"], strict=True)):
        name = labels(profile)[3+i]
        assert book["scope"] == payload["cuts"][0]["frontiers"][i]["scope"]
        assert book["nativeWire"].endswith("\n")
        stream = [js(row) for row in book["nativeWire"].splitlines()]
        for e, raw in zip(book["ledger"], stream[:-1], strict=True):
            assert raw["schemaVersion"] == 1 and raw["quoteResult"] == "ready" and raw["kind"] == "action"
            assert raw["outcome"] == "accepted" and raw["reason"] is None and raw["originalIndex"] is None
            for a, b in (("index", "index"), ("physicalCut", "line"), ("operation", "type"),
                         ("actionId", "id"), ("orderId", "orderId"), ("commandUnits", "units"), ("heldAfter", "position")):
                assert (type(e[a]), e[a]) == (type(raw[b]), raw[b])
            o = raw["order"]
            assert o["side"] == "buy" and o["orderId"] == raw["orderId"]
            for a, b in (("orderOriginal", "original"), ("orderFilled", "filled"), ("orderCanceled", "canceled"),
                         ("orderLeaves", "outstanding"), ("lifecycle", "lifecycle"), ("cancelPending", "cancelPending")):
                assert (type(e[a]), e[a]) == (type(o[b]), o[b])
            assert e["workingAfter"] == (o["orderId"] if o["outstanding"] else None)
            if (f := raw["fill"]) is not None:
                q = js(roles[name][2].splitlines()[raw["line"] - 1])
                assert (f["id"], f["orderId"], f["side"], f["units"]) == (raw["id"], raw["orderId"], "buy", e["fillUnits"])
                assert f["price"] == q["ask"] == e["fillCents"] / 100
            else:
                assert e["fillUnits"] == 0 and e["fillCents"] is None
            n.append([profile, letter, *cells(e, "index physicalCut operation actionId orderId commandUnits fillUnits fillCents "
                                               "orderOriginal orderFilled orderCanceled orderLeaves lifecycle cancelPending heldAfter workingAfter")])
            for k in ("eventOffsetTicks", "receiptOffsetTicks"):
                assert e[k] == payload["cuts"][e["physicalCut"] - 1]["frontiers"][i][k]
            origin = e["acceptedSubmitReceiptOffsetTicks"]
            live = None if e["operation"] == "submit" else origin
            if live is not None:
                assert live == book["ledger"][0]["receiptOffsetTicks"]
            clocks.append([profile, e["operation"], e["physicalCut"], letter, e["eventOffsetTicks"], e["receiptOffsetTicks"],
                           "-" if live is None else live, "-" if live is None else e["eventOffsetTicks"] > live,
                           "-" if live is None else e["receiptOffsetTicks"] > live])
            order.append((e["physicalCut"], letter + ":" + e["actionId"]))
        complete, end = stream[-1], book["terminal"]
        assert complete["kind"] == "complete" and complete["maxQuoteAgeMs"] == 250 and complete["quoteSha256"] == roles[name][1]
        assert complete["orders"] == end["orders"]
        for a, b in (("quoteCount", "quoteCount"), ("nativeCompleteIndex", "index"), ("nativeApplyCount", "actionCount"),
                     ("actualFillCount", "fillCount"), ("held", "position"), ("working", "workingOrderId")):
            assert (type(end[a]), end[a]) == (type(complete[b]), complete[b])
        assert end["executableBuyLeaves"] == sum(o["outstanding"] for o in end["orders"] if o["orderId"] == end["working"])
        assert len(end["orders"]) <= 1
        old = end["orders"][0] if end["orders"] else {}
        t.append([profile, letter, *cells(end, "quoteCount nativeCompleteIndex nativeApplyCount actualFillCount held executableBuyLeaves working"),
                  old.get("orderId", "-"), old.get("lifecycle", "-"), payload["terminalAccount"]["wholeCurrentCents"]])
    assert [tag for _, tag in sorted(order)] == edges
    return n, t, clocks


def bound_causal_prefix(payloads, roles, evidence, summaries):
    projected = []
    for a, p in payloads.items():
        src = [row for row in roles["cuts/" + a][2].splitlines(keepends=True)[:3]]
        if a != "permuted-fill":
            assert sha(b"".join(src)) == "bb52aef2e169014176798e95097d815b884123eda3d17985070e66e34bd5dcf3"
        else:
            assert src[2] != roles["cuts/fill"][2].splitlines(keepends=True)[2]
        assert sha(b"".join(roles[labels(a)[3]][2].splitlines(keepends=True)[:3])) == "5c4e7d3052e80b25fad9f0ecbf04f1618e4e17cdbd01de9b7c713d42ed064e3f"
        assert sha(b"".join(roles[labels(a)[4]][2].splitlines(keepends=True)[:3])) == "7c7b0346a9336dad9b0d85ffdfdd93074c471b10f624e658e8babe1f232b8e61"
        canonical_cuts = [{k:v for k,v in r.items() if k != "receivedContenderIds"} for r in p["cuts"][:3]]
        real_native = [[edge for edge in b["ledger"] if edge["physicalCut"] <= 3] for b in p["books"]]
        real_native_raw = [[row for row in b["nativeWire"].splitlines(keepends=True)
                            if js(row)["kind"] == "action" and js(row)["line"] <= 3] for b in p["books"]]
        assert [len(x) for x in real_native_raw] == [0, 1]
        projected.append((canonical_cuts, real_native, real_native_raw))
    assert projected[0] == projected[1] == projected[2]
    assert payloads["fill"]["cuts"][3] != payloads["cancel"]["cuts"][3]
    assert summaries[0] == summaries[1] == summaries[2] and observe(evidence, "ordinaryPrefix", summaries[0]) == 3
    (evidence / "actual-compared-prefix.json").write_text(json.dumps(projected[0], separators=(",", ":")) + "\n", encoding="ascii")


def controls(witness, evidence, roles):
    d = []
    for name, cut, intent in (("conflictedLongOtherwiseViable", 2, "CONFLICT-LONG"), ("firstIndependentSolo", 3, "IB-FIRST"),
                               ("secondIndependentSolo", 3, "IA-SECOND")):
        out = js(call(witness, evidence, name, ["detached", str(cut), intent, *args(roles, "fill")]))
        r, f = [js(row) for row in out["wire"].splitlines()]
        assert out["cut"] == cut == r["line"] and r["type"] == "submit" and r["side"] == "buy"
        assert r["fill"] is None and f["kind"] == "complete" and f["actionCount"] == 1 and f["fillCount"] == 0
        assert f["orders"] == [r["order"]] and f["workingOrderId"] == r["orderId"]
        assert out["edges"] == [out["role"] + ":" + r["id"]] and f["orders"] == out["terminal"]["orders"]
        assert out["edge"]["actionId"] == r["id"] and out["edge"]["fillUnits"] == 0
        d.append([name, cut, out["role"], intent, r["outcome"], r["id"], r["orderId"], out["heldBefore"], r["position"],
                  r["order"]["outstanding"], out["quoteAsk"], f["index"], 0])
    assert observe(evidence, "solo", d) == 3


def faults(cli, witness, evidence, roles):
    expected = {}
    for l in pinned(EXPECT / "negative.tsv", NEGATIVE).decode("ascii").splitlines()[1:]:
        claim, profile, role, size, pin = l.split("\t")
        expected[(claim, profile, role)] = (int(size), pin)
    cases, actually = set(), set()
    for line in pinned(EXPECT / "negative-splices.jsonl", SPLICES).splitlines():
        group = js(line)
        claim, profile = group["name"], group["profile"]
        argv, used = args(roles, profile), labels(profile)
        cases.add(claim)
        parent = evidence / claim
        parent.mkdir()
        for splice in group["changed"]:
            role = splice["role"]
            raw = roles[role][2]
            start, count = splice["prefixBytes"], splice["removeBytes"]
            assert sha(raw[start:start+count]) == splice["removeSha256"]
            alt = raw[:start] + splice["insertAscii"].encode("ascii") + raw[start+count:]
            assert alt != raw and (len(alt), sha(alt)) == expected[(claim, profile, role)]
            actually.add((claim, profile, role))
            slot = used.index(role) * 2
            member = parent / (role.replace("/", "-") + ".wire")
            member.write_bytes(alt)
            argv[slot:slot+2] = [str(member), sha(alt)]
        if claim == "ready-but-source-event-equals-accepted-submit-receipt":
            assert call(witness, evidence, "independent-event-tie-native-ready",
                        ["frontier-ready", argv[8]]) == b"ready 3000000 4000000\n"
        if claim == "receiving-at-submit-receipt-does-not-pass-fresh-fill":
            assert call(witness, evidence, "independent-receipt-tie-physical-invalid",
                        ["frontier-invalid", argv[8]]) == b"invalid physical frontier\n"
        call(cli, evidence, "public-" + claim, ["rehearse", *argv], 1)
        assert call(witness, evidence, "semantic-" + claim, ["refuse", *argv]) == b"refused 0\n"
    assert len(cases) == 9 and actually == expected.keys()
    return len(cases)


def main():
    assert len(sys.argv) == 5
    host, dll, witness_dll, evidence = map(Path, sys.argv[1:])
    evidence.mkdir()
    cli, witness = [str(host), str(dll)], [str(host), str(witness_dll), str(dll)]
    roles = inventory()
    assert pinned(EXPECT / "refuse.stderr", "c69d536e9b9fb9b8e1aa4e18c2f85dace99a384a1b7a90c954ab654fbcc765d6") == REFUSAL
    all_routes, all_decisions, all_native, all_term, all_clocks = [], [], [], [], []
    prefix_rows, arms = [], {}
    for profile in PROFILES:
        argv = args(roles, profile)
        p = js(call(cli, evidence, profile, ["rehearse", *argv]))
        assert p["kind"] == "syntheticNativeSameCutAdmission" and p["profile"] == profile
        assert p["syntheticOnly"] is True and p["tradeOrAccountAuthority"] is False and p["atomicMultiApplyClaim"] is False
        assert [p["contractSha256"], p["closedRosterSha256"], p["preknownPrioritySha256"], *p["quotePins"],
                p["cutTapeSha256"], p["planSha256"]] == argv[1::2]
        r, d, q, edges = route(profile, p, roles)
        assert js(call(witness, evidence, profile + "-physical-applies", ["admit", *argv])) == edges
        n, t, k = native(profile, p, roles, evidence, edges)
        for out, data in ((all_routes, r), (all_decisions, d), (all_native, n), (all_term, t), (all_clocks, k)):
            out.extend(data)
        prefix_rows.append(q)
        arms[profile] = p
    for name, rows, count in (("route", all_routes, 27), ("decisions", all_decisions, 21), ("native", all_native, 7),
                              ("terminal", all_term, 6), ("clocks", all_clocks, 7)):
        assert observe(evidence, name, rows) == count
    bound_causal_prefix(arms, roles, evidence, prefix_rows)
    controls(witness, evidence, roles)
    for mode in ("probe", "detached", "admit", "refuse"):
        call(cli, evidence, "no-cli-" + mode, [mode, *args(roles, "fill")], 1)
    refusals = faults(cli, witness, evidence, roles)
    print(json.dumps(dict(focusedOnly=True, syntheticOnly=True, profiles=3, exactCuts=27, nativeQuoteFrontiers=54,
                          realNativeApply=7, actualFills=2, nativeCompletes=6, comparedFullCausalPrefixCuts=3,
                          realDisposableNative=3, coherentFaultZeroBeforeApply=refusals, closedOuterRefusals=refusals,
                          noPublicBypass=4, manifestSha256=PIN), separators=(",", ":")))


if __name__ == "__main__":
    main()
