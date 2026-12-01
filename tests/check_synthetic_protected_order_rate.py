#!/usr/bin/env python3
"""Standalone protected-order-rate exact focus (not on the official suite roster)."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic-protected-order-rate-v1"
MANIFEST = "5311e42c2dbac47877f4c7e9f5768a25ccd23d9f254ecdc10578946aeedeb604"
ORACLE = {
    "route": "6c063b31f86d28541f035c774ac060a38f71ba1f1788326a2d0adea3dd72b34f",
    "nativeLedger": "66c7443bd86559188d218c32f3ed9ae57241cf99afc46bc19c7ab4648edf8c47",
    "terminal": "1631311a1f3027c261ff8e59294f1b741666922cfe07b51cda5b3179f9e17df4",
    "disposableBaseline": "0fa3e2c04044eb4aa20328f42353a27ab3c60c791774a20eb6c847c3046549f9",
}
RH = ("arm line window disposition outboundOrdinary outboundProtected inboundFill designatedReconcileRead disclosed "
      "ordinaryUsed reduceUsed readUsed").split()
LH = ("arm index line nativeOperation nativeId orderId boundOwner side units nativeDisposition actualFillUnits "
      "fillCents orderOriginal orderFilled orderCanceled orderLeaves heldAfter workingAfter").split()
TH = ("arm quotes nativeTerminalIndex outboundOrdinaryApply outboundProtectedApply inboundFillApply designatedActualReads "
      "nonemptyReadProjections actualFillCount held working openBuyLeaves openSellLeaves w0OrdinaryReduceRead "
      "w1OrdinaryReduceRead").split()
GH = ("case physicalProbeLine nativeSetupApply nativeProbeId nativeSide nativeUnits nativeOutcome nativeReason heldAfter "
      "workingAfter workingLeaves").split()
REFUSE = b"Invalid sealed protected rate evidence.\n"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def pack(o):
    return json.dumps(o, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"


def unique_object(pairs):
    out = dict(pairs)
    assert len(out) == len(pairs)
    return out


def js(b):
    return json.loads(b, object_pairs_hook=unique_object)


def pinned(f, pin):
    b = f.read_bytes()
    assert sha(b) == pin, f
    return b


def ledger_table(header, rows):
    return ("\n".join("\t".join(map(str, r)) for r in (header, *rows)) + "\n").encode("ascii")


def read_field(row, key, missing="-"):
    return missing if row[key] is None else row[key]


def read_fields(row, columns):
    return [read_field(row, k, "~" if k == "fillCents" else "-") for k in columns]


def capture(cmd, destination, name, params, expected=0):
    r = subprocess.run([*cmd, *params], stdin=subprocess.DEVNULL, capture_output=True, timeout=8)
    assert len(r.stdout) <= 65536 and len(r.stderr) <= 4096
    for suffix, content in (("stdout", r.stdout), ("stderr", r.stderr), ("status", (str(r.returncode) + "\n").encode())):
        (destination / f"{name}.{suffix}").write_bytes(content)
    if expected == 0:
        assert r.returncode == 0 and r.stderr == b"" and r.stdout.endswith(b"\n"), (name, r.returncode, r.stderr)
    else:
        assert (r.returncode, r.stdout, r.stderr) == (expected, b"", REFUSE), (name, r.returncode, r.stdout, r.stderr)
    return r.stdout


def inventory():
    roles = {}
    for line in pinned(ROOT / "manifest.tsv", MANIFEST).decode("ascii").splitlines():
        name, count, digest = line.split("\t")
        p = ROOT / "roles" / f"{name}.wire"
        assert len(pinned(p, digest)) == int(count) and name not in roles
        roles[name] = (str(p), digest)
    assert len(roles) == len(list((ROOT / "roles").rglob("*.wire"))) == 7
    return roles


def projection(entry):
    if entry is None:
        return "-"
    assert set(entry) == {"held", "working"} and type(entry["held"]) is int
    w = entry["working"]
    if w is None:
        return f'held{entry["held"]}/noWorking'
    assert set(w) == {"id", "side", "leaves"} and type(w["leaves"]) is int
    return f'held{entry["held"]}/{w["side"]}:{w["id"]}:{w["leaves"]}'


def verified_output(out, arm, argv, route, ledger, terminal):
    assert out["kind"] == "syntheticProtectedOrderRate" and out["phase"] == arm
    assert out["syntheticOnly"] is True and out["realTransportQualified"] is False
    assert [out[k] for k in ("policySha256", "scopeSha256", "quoteSha256", "operationSha256", "planSha256")] == argv[1::2]
    assert len(out["route"]) == 23
    for row in out["route"]:
        assert set(row) == set(RH[1:])
        route.append([arm, *read_fields(row, RH[1:8]), projection(row["disclosed"]), *read_fields(row, RH[9:])])
    cells = out["route"]
    assert cells[15]["disclosed"] is None and cells[15]["designatedReconcileRead"] is None
    assert cells[22]["disclosed"] is None and cells[22]["disposition"] == "conflictingAttemptNoDisclosure"
    assert cells[16]["ordinaryUsed"] == cells[16]["reduceUsed"] == cells[16]["readUsed"] == 0
    wire = out["nativeWire"]
    assert wire.endswith("\n") and len(wire.splitlines()) == 7
    raws = [js(row) for row in wire.splitlines()]
    for edge, native in zip(out["nativeLedger"], raws[:-1], strict=True):
        assert native["kind"] == "action" and native["quoteResult"] == "ready" and native["outcome"] == "accepted"
        assert native["reason"] is None and native["originalIndex"] is None
        for a, b in (("index", "index"), ("line", "line"), ("nativeId", "id"), ("orderId", "orderId"),
                     ("nativeOperation", "type"), ("units", "units"), ("heldAfter", "position")):
            assert edge[a] == native[b]
        order = native["order"]
        for a, b in (("orderOriginal", "original"), ("orderFilled", "filled"), ("orderCanceled", "canceled"),
                     ("orderLeaves", "outstanding"), ("side", "side")):
            assert edge[a] == order[b]
        assert not order["cancelPending"]
        if native["fill"] is not None:
            f = native["fill"]
            assert (f["id"], f["orderId"], f["side"], f["units"], round(f["price"] * 100)) == (
                edge["nativeId"], edge["orderId"], edge["side"], edge["actualFillUnits"], edge["fillCents"])
        else:
            assert edge["actualFillUnits"] == 0 and edge["fillCents"] is None and native["side"] == edge["side"]
        ledger.append([arm, *read_fields(edge, LH[1:])])
    t = out["terminal"]
    z = raws[-1]
    assert t["flat"] is False and z["kind"] == "complete" and z["quoteSha256"] == argv[5]
    assert z["position"] == t["held"] == 1 and z["workingOrderId"] is None and z["index"] == t["nativeTerminalIndex"] == 7
    assert z["actionCount"] == t["outboundOrdinaryApply"] + t["outboundProtectedApply"] + t["inboundFillApply"]
    assert z["fillCount"] == t["actualFillCount"] and z["quoteCount"] == t["quotes"]
    assert [(r["orderId"], r["original"], r["filled"], r["outstanding"], r["lifecycle"]) for r in z["orders"]] == [
        ("B1", 3, 3, 0, "filled"), ("S1", 1, 1, 0, "filled"), ("S3", 1, 1, 0, "filled")]
    use = t["capacityUsedByWindow"]
    assert len(use) == 2
    spending = [",".join(map(str, (w["ordinaryUsed"], w["reduceUsed"], w["readUsed"]))) for w in use]
    terminal.append([arm, *read_fields(t, TH[1:-2]), *spending])


def fault_runs(cli, witness, destination, argv):
    illegal = list(argv); illegal[-1] = "0" * 64
    assert capture(cli, destination, "unknown-plan-pin", ["rehearse", *illegal], 1) == b""
    illegal = list(argv); illegal[7] = "0" * 64
    assert capture(cli, destination, "wrong-role-pin", ["rehearse", *illegal], 1) == b""
    originals = [Path(arg).read_bytes() for arg in argv[::2]]
    faults = []
    def operation_change(name, fn):
        copy = originals.copy()
        ops = [js(line) for line in copy[3].splitlines()]
        fn(ops)
        copy[3] = b"".join(pack(o) for o in ops)
        faults.append((name, copy))
    def quote_eof(name, fn):
        copy = originals.copy()
        quotes = copy[2].splitlines(keepends=True)
        q = js(quotes[-1])
        fn(q)
        quotes[-1] = pack(q)
        copy[2] = b"".join(quotes)
        wire = copy[3].splitlines(keepends=True)
        tail = js(wire[-1])
        tail["rawQuoteSha256"] = sha(quotes[-1])
        wire[-1] = pack(tail)
        copy[3] = b"".join(wire)
        faults.append((name, copy))
    def reorder(items):
        items[16]["operation"], items[17]["operation"] = items[17]["operation"], items[16]["operation"]
    operation_change("late-operation-new-field", lambda op: op[-1]["operation"].update(epilogue=True))
    operation_change("tied-operation-reorder", reorder)
    operation_change("wrong-origin-quote", lambda op: op[16]["operation"].update(originRawQuoteSha256="0" * 64))
    operation_change("wrong-physical-quote", lambda op: op[-1].update(rawQuoteSha256="0" * 64))
    quote_eof("coherent-quote-eof-poison", lambda q: q.update(forbidden=True))
    quote_eof("coherent-future-quote", lambda q: q.update(eventAtUtc="2032-04-03T15:00:01.4000001Z"))
    quote_eof("coherent-sub-tick-literal", lambda q: q.update(eventAtUtc="2032-04-03T15:00:01.39999999Z"))
    role = originals.copy()
    role[1] = role[1].replace(b'"owner":"scope-owner"', b'"owner":"fake-other"')
    faults.append(("wrong-trusted-owner", role))
    role = originals.copy()
    bad_scope = js(role[1]); bad_scope["authorizedCandidateProposals"][5] = None
    role[1] = pack(bad_scope)
    faults.append(("typed-scope-null-slot", role))
    role = originals.copy(); role[3] = role[3][:-1]
    faults.append(("operation-missing-final-lf", role))
    for name, parts in faults:
        assert parts != originals
        plan = js(parts[-1])
        for key, raw in zip(("policySha256", "scopeSha256", "quoteSha256", "operationSha256"), parts[:4], strict=True):
            plan[key] = sha(raw)
        parts[-1] = pack(plan)
        directory = destination / name
        directory.mkdir()
        trial = []
        for i, raw in enumerate(parts):
            f = directory / f"part-{i}.wire"
            f.write_bytes(raw)
            trial.extend((str(f), sha(raw)))
        assert capture(witness, destination, name, ["refuse", *trial]) == b"refused 0 0\n"
    return len(faults)


def main():
    assert len(sys.argv) == 5
    host, app, probe, evidence = map(Path, sys.argv[1:])
    evidence.mkdir()
    cli = [str(host), str(app)]
    witness = [str(host), str(probe), str(app)]
    roles = inventory()
    attempts = {
        arm: [v for role in ("contract", "scope", "quotes", "operations/" + arm, "plan/" + arm) for v in roles[role]]
        for arm in ("early", "delayed")
    }
    route, ledger, terminal, guards = [], [], [], []
    for arm, args in attempts.items():
        out = js(capture(cli, evidence, arm, ["rehearse", *args]))
        verified_output(out, arm, args, route, ledger, terminal)
        assert capture(witness, evidence, arm + "-actual", ["admit", *args]) == b"admitted 6 2\n"
    for arm, key in (("early", "ordinaryWithoutThrottle"), ("early", "reduceWithoutThrottle"), ("delayed", "nativeWorkingVeto")):
        a = js(capture(witness, evidence, key, ["guard", key, *attempts[arm]]))
        d = a["report"]
        guards.append(read_fields(d, GH))
        assert a["applies"] == d["nativeSetupApply"] + 1 and a["reads"] == 0
        real = [js(l) for l in d["nativeWire"].splitlines()]
        assert real[-2]["id"] == d["nativeProbeId"] and real[-2]["line"] == d["physicalProbeLine"]
        assert real[-2]["reason"] == d["nativeReason"] and real[-2]["outcome"] == d["nativeOutcome"]
        assert real[-1]["kind"] == "complete" and real[-1]["position"] == d["heldAfter"]
    for key, head, rows in (("route", RH, route), ("nativeLedger", LH, ledger), ("terminal", TH, terminal),
                            ("disposableBaseline", GH, guards)):
        a = pinned(ROOT / "independent" / f"{key}.tsv", ORACLE[key])
        actual = ledger_table(head, rows)
        (evidence / f"actual-{key}.tsv").write_bytes(actual)
        assert a == actual, key
    failures = fault_runs(cli, witness, evidence, attempts["delayed"])
    summary = {"focusedOnly": True, "syntheticOnly": True, "physicalCuts": 46, "measuredBooks": 2, "actualOrdinaryApplies": 2,
               "actualProtectedApplies": 4, "actualInboundApplies": 6, "actualNativeFills": 6,
               "designatedActualReads": 4, "disposableBooks": 3, "coherentFaultsZeroApplyAndRead": failures,
               "outerRefusals": 2, "manifestSha256": MANIFEST}
    print(pack(summary).decode("ascii"), end="")


if __name__ == "__main__":
    main()
