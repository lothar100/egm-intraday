#!/usr/bin/env python3
"""Bounded exact focal validation. The run_offline suite does not call this."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


SOURCE = Path(__file__).resolve().parent.parent
ROOT = SOURCE / "fixtures" / "causal-two-decision-v1"
ORACLE = ROOT / "independent"
ROLES = ROOT / "roles"
MANIFEST = "c5884eb27a1b107b9a362db1863ef654c6d3c9feffffd4301bd9e03cd666e2fb"
CASES = {
    "wait-complete": ("complete", "wait", "entryOffered"),
    "wait-halted": ("halted", "wait", "entryOffered"),
    "enter-complete": ("complete", "enterOne", "entryOffered"),
    "enter-halted": ("halted", "enterOne", "entryOffered"),
    "enter-unfilled": ("complete", "enterOne", "entryUnfilled"),
}
OBS = {
    "D1": "b95973f3231b84d5fc47d6d592545955d13a5fc4ab6acdf2a9c7946886c31c10",
    "D2wait": "4a4cc8efeb5ef18c27a8d64cd77544a97b07b40f0f39beb6ed65b6d7be283828",
    "D2filled": "1d83c93182aef465c4b8591c5f2ffa95cb30bad6a059a4d144ced88f124bc0b6",
    "D2unfilled": "aa755050680ed5536caa98e7703196f3ba1c700fef2c3c0d6439e5fdea713623",
}
ROSTER = {
    "decisions": "98c1dc8de1665f7444f33a4543f8a44fd877ec29c637a55ca2b17d18b29bb417",
    "ledger": "4702e5cae30f7a28c378662e4cd04e875f5f23c17d9a49e5d4584841f82279a9",
    "terminal": "6046e9dcf8d2ae7f619ed936d9b473c835f761edd308e07e6d6687c435157c02",
    "disposableGuard": "d8494eef4d7c4832342e6327075beec855940b85a51876126e4e70ef4434c46a",
}
DHEAD = "profile decision observation proposal disposition nativeApplyEdge".split()
LHEAD = ("profile index line type id orderId boundOwner side commandUnits outcome fillUnits fillCents orderOriginal "
         "orderFilled orderCanceled orderLeaves lifecycle heldAfter workingOrderAfter").split()
THEAD = ("profile quoteCount nativeCompleteIndex applies actualFillCount ownedHeld workingOrder buyLeaves sellLeaves "
         "bookedPrincipalMovementCents modeledPaidFeesCents completeResolvedNetCents").split()
GHEAD = ("disposableBook setupActualNativeApplies nativeProbeLine nativeProbeType nativeOutcome nativeReason "
         "heldAfter workingAfter").split()
REFUSAL = b"Invalid sealed causal study evidence.\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pack(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"


def checked(path, pin):
    raw = path.read_bytes()
    assert sha(raw) == pin, path
    return raw


def json_read(raw):
    def unique(pairs):
        result = dict(pairs)
        assert len(result) == len(pairs)
        return result
    return json.loads(raw, object_pairs_hook=unique)


def table(head, rows):
    return ("\n".join("\t".join(map(str, row)) for row in (head, *rows)) + "\n").encode("ascii")


def pick(row, keys, missing):
    return [row[k] if row[k] is not None else missing.get(k, "-") for k in keys]


def role_manifest():
    manifest = checked(ROOT / "manifest.tsv", MANIFEST)
    roles = {}
    for row in manifest.decode("ascii").splitlines():
        role, count, pin = row.split("\t")
        file = ROLES / (role + ".wire")
        assert len(checked(file, pin)) == int(count) and role not in roles
        roles[role] = (str(file), pin)
    assert len(roles) == 12 and len(tuple(ROLES.rglob("*.wire"))) == 12
    return roles


def capture(base, receipt, args, good=True, bad=b""):
    r = subprocess.run([*base, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=8)
    assert len(r.stdout) <= 65536 and len(r.stderr) <= 4096
    (receipt.with_suffix(".stdout")).write_bytes(r.stdout)
    (receipt.with_suffix(".stderr")).write_bytes(r.stderr)
    (receipt.with_suffix(".status")).write_text(str(r.returncode) + "\n", encoding="ascii")
    if good:
        assert r.returncode == 0 and r.stderr == b"" and r.stdout.endswith(b"\n"), (receipt.name, r.returncode, r.stderr)
    else:
        assert (r.returncode, r.stdout, r.stderr) == (1, b"", bad), (receipt.name, r.returncode, r.stdout, r.stderr)
    return r.stdout


def causal_reports(capture_at, witness, cli, roles):
    observations = {name: checked(ORACLE / (name + ".json"), digest) for name, digest in OBS.items()}
    obs_name = {value: key for key, value in observations.items()}
    decisions, ledger, terminals, paired = [], [], [], {}
    def args_for(name):
        quotes, proposal, offers = CASES[name]
        keys = (f"quotes/{quotes}", "contract", f"proposals/{proposal}", f"execution/{offers}", f"plan/{name}")
        return [value for key in keys for value in roles[key]]
    q0 = Path(roles["quotes/complete"][0]).read_bytes().splitlines(keepends=True)
    q1 = Path(roles["quotes/halted"][0]).read_bytes().splitlines(keepends=True)
    assert q0[:5] == q1[:5] and q0[6:] == q1[6:] and q0[5].replace(b'"open"}', b'"halted"}') == q1[5]
    for profile in CASES:
        args = args_for(profile)
        got = json_read(capture(cli, capture_at / profile, ["replay", *args]))
        assert got["kind"] == "causalSyntheticStudy" and got["syntheticOnly"] is True and got["performanceClaim"] is False
        assert got["run"] == profile and got["planSha256"] == args[-1] and got["quoteSha256"] == args[1]
        assert [got[k] for k in ("decisionContractSha256", "proposalSha256", "executionSha256")] == args[3:8:2]
        pair = []
        for d in got["decisions"]:
            payload = d["observation"].encode("ascii")
            assert d["observationSha256"] == sha(payload)
            obs = json_read(payload)
            assert len(obs["prefix"]) == {"D1": 2, "D2": 4}[d["decision"]]
            assert obs["prefix"][-1]["receiptOffsetTicks"] == obs["cutTicks"]
            decisions.append([profile, d["decision"], obs_name[payload], d["proposal"], d["disposition"],
                              d["nativeApplyEdge"] or "-"])
            pair.append(d)
        assert len(pair) == 2 and pair[0]["observation"].encode("ascii") == observations["D1"]
        wire = got["nativeWire"]
        assert wire.endswith("\n")
        raw_rows = [json_read(row) for row in wire.splitlines()]
        edges = got["nativeApplyEdges"]
        assert len(raw_rows) == len(edges) + 1
        for edge, actual in zip(edges, raw_rows[:-1], strict=True):
            assert actual["kind"] == "action" and actual["quoteResult"] == "ready"
            for key in ("index", "line", "type", "id", "orderId", "outcome"):
                assert edge[key] == actual[key], key
            assert actual["outcome"] == "accepted" and type(actual["units"]) is int and actual["units"] == 1
            assert actual["reason"] is None and actual["originalIndex"] is None and actual["position"] == edge["heldAfter"]
            real_fill = actual["fill"]
            if real_fill is not None:
                assert (real_fill["id"], real_fill["orderId"], real_fill["units"], real_fill["side"]) == (
                    edge["id"], edge["orderId"], edge["fillUnits"], edge["side"]
                )
                assert round(real_fill["price"] * 100) == edge["fillCents"]
            else:
                assert edge["fillCents"] is None and edge["fillUnits"] == 0
            ledger.append([profile, *pick(edge, LHEAD[1:], {"fillCents": "~"})])
        final = got["terminal"]
        assert raw_rows[-1]["kind"] == "complete" and raw_rows[-1]["quoteSha256"] == args[1]
        for key, final_key in (("actionCount", "applies"), ("fillCount", "actualFillCount"), ("position", "ownedHeld"),
                               ("workingOrderId", "workingOrder"), ("index", "nativeCompleteIndex"), ("quoteCount", "quoteCount")):
            assert raw_rows[-1][key] == final[final_key]
        assert all(type(final[k]) is int for k in THEAD[1:] if k not in ("workingOrder", "completeResolvedNetCents"))
        expected_book = {
            "wait-complete": [], "wait-halted": [], "enter-complete": [("B1", "buy", "filled", 0), ("S1", "sell", "filled", 0)],
            "enter-halted": [("B1", "buy", "filled", 0), ("S1", "sell", "open", 1)],
            "enter-unfilled": [("B1", "buy", "open", 1)],
        }
        assert [tuple(order[k] for k in ("orderId", "side", "lifecycle", "outstanding"))
                for order in raw_rows[-1]["orders"]] == expected_book[profile]
        terminals.append([profile, *pick(final, THEAD[1:], {"completeResolvedNetCents": "~"})])
        paired[profile] = (pair, [r for r in raw_rows[:-1] if r["line"] <= 4])
        assert capture(witness, capture_at / (profile + "-actual-edge"), ["admit", *args]) == (
            f"admitted {len(edges)}\n".encode("ascii"))
        offer_checks = {
            "wait-complete": [], "wait-halted": [], "enter-unfilled": [],
            "enter-complete": [(3, "B1", "filled"), (5, "S1", "notStrictlySubsequent"), (6, "S1", "filled")],
            "enter-halted": [(3, "B1", "filled"), (5, "S1", "notStrictlySubsequent"),
                             (6, "S1", "quoteNotReady"), (7, "S1", "afterDeadline")],
        }
        assert [tuple(r[k] for k in ("line", "orderId", "result")) for r in got["fillOffers"]] == offer_checks[profile]
    assert paired["wait-complete"] == paired["wait-halted"]
    assert paired["enter-complete"] == paired["enter-halted"]
    d2 = [json_read(paired[k][0][1]["observation"]) for k in CASES]
    assert all(x["prefix"] == d2[0]["prefix"] for x in d2) and d2[2]["legal"]["reduceOne"] is True
    assert all(d2[i]["legal"]["reduceOne"] is False for i in (0, 1, 4))
    for key, body in (("decisions", table(DHEAD, decisions)), ("ledger", table(LHEAD, ledger)),
                      ("terminal", table(THEAD, terminals))):
        assert body == checked(ORACLE / (key + ".tsv"), ROSTER[key]), key

    good = args_for("enter-complete")
    result = json_read(capture(cli, capture_at / "native-guard", ["native-guard", *good]))
    assert len(result["examples"]) == 3 and result["kind"] == "disposableCausalNativeGuards"
    guards = []
    for g in result["examples"]:
        guards.append(pick(g, GHEAD, {}))
        witness_rows = [json_read(row) for row in g["nativeWire"].splitlines()]
        assert witness_rows[-1]["kind"] == "complete"
        probe = witness_rows[-2]
        assert probe["id"] == "SS1" and probe["orderId"] == "S1" and probe["side"] == "sell"
        assert probe["outcome"] == g["nativeOutcome"] and probe["reason"] == g["nativeReason"]
        assert witness_rows[-1]["actionCount"] == g["setupActualNativeApplies"] + 1
    assert table(GHEAD, guards) == checked(ORACLE / "disposableGuard.tsv", ROSTER["disposableGuard"])
    return good


def fault_witness(capture_at, witness, cli, args):
    bad_pins = args.copy()
    bad_pins[1] = "0" * 64
    capture(cli, capture_at / "outer-quote-pin", ["replay", *bad_pins], good=False, bad=REFUSAL)
    capture(cli, capture_at / "outer-extra", ["replay", *args, *args[-2:]], good=False, bad=REFUSAL)
    parts = [Path(args[i]).read_bytes() for i in range(0, 10, 2)]
    keys = ["quoteSha256", "decisionContractSha256", "proposalSha256", "executionSha256"]

    def replace_late(raw, old, new):
        head, tail = raw.rsplit(b"\n", 2)[:2]
        assert old in tail
        return head + b"\n" + tail.replace(old, new) + b"\n"

    def changed_quote(row, key, value):
        lines = parts[0].splitlines(keepends=True)
        d = json_read(lines[row - 1])
        d[key] = value
        lines[row - 1] = pack(d)
        return b"".join(lines)

    faults = {
        "eof-poison": (0, replace_late(parts[0], b'"open"}', b'"open","epilogue":true}')),
        "missing-eof": (0, parts[0][:-1]),
        "eof-extra-empty-row": (0, parts[0] + b"\n"),
        "halt-alias": (0, changed_quote(6, "marketStatus", "OPEN")),
        "tie-clock-shift": (0, changed_quote(5, "receivedAtUtc", "2032-04-02T15:00:00.2200001Z")),
        "deadline-tick-collapse": (0, changed_quote(7, "receivedAtUtc", "2032-04-02T15:00:00.2700000Z")),
        "wrong-quote-scope": (0, parts[0].replace(b'"DEMO"', b'"FOREIGN"')),
        "foreign-book-owner": (1, parts[1].replace(b'"sellOwner":"study-owner"', b'"sellOwner":"foreign"')),
        "collision-native-order": (1, parts[1].replace(b'"sellOrderId":"S1"', b'"sellOrderId":"B1"')),
        "wrong-d2-proposal": (2, parts[2].replace(b'"reduceOne"', b'"wait"')),
        "aliased-offer": (3, parts[3].replace(b'[5,6,7]', b'[5,5,7]')),
    }
    for name, (idx, replacement) in faults.items():
        assert parts[idx] != replacement
        body = list(parts)
        body[idx] = replacement
        plan = json_read(parts[4])
        plan[keys[idx]] = sha(replacement)
        body[4] = pack(plan)
        directory = capture_at / name
        directory.mkdir()
        trial = []
        for i, data in enumerate(body):
            path = directory / f"part-{i}"
            path.write_bytes(data)
            trial.extend((str(path), sha(data)))
        # Independent test-only access to inner Run: pins here genuinely match
        # every mutated raw role and plan; the production CLI does not admit them.
        assert capture(witness, capture_at / name, ["refuse", *trial]) == b"refused 0\n"
    return len(faults)


def main():
    assert len(sys.argv) == 5
    dotnet, tool, witness_tool, paths = map(Path, sys.argv[1:])
    paths.mkdir()
    cli = [str(dotnet), str(tool)]
    witness = [str(dotnet), str(witness_tool), str(tool)]
    args = causal_reports(paths, witness, cli, role_manifest())
    faults = fault_witness(paths, witness, cli, args)
    print(pack({"focusedOnly": True, "syntheticOnly": True, "measuredBooks": 5, "measuredNativeApply": 8,
                "measuredNativeFills": 3, "freshNativeTerminal": 5, "boundObservations": 10,
                "resolvedBooks": 3, "unresolvedBooks": 2, "disposableBooks": 3,
                "innerZeroApply": faults, "outerRefusals": 2, "pinnedRoleRoster": MANIFEST}).decode("ascii"), end="")


if __name__ == "__main__":
    main()
