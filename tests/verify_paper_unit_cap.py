"""Verify evaluator receipts, the original ledger and the managed GTK bar inputs independently."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_native_projection import PLAN_SHA, check

ROOT = Path(__file__).resolve().parents[1]
QUOTES = ROOT / "fixtures/synthetic-quotes.jsonl"
MAIN = ROOT / "fixtures/synthetic-risk"
COMPETING = ROOT / "fixtures/synthetic-paper-unit-cap-competing"
RISK_SHA = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
JEV_SHA = "a9ce4a866502c46590cfeea4371038464228b7fba5de7deab91c850cc03b11e6"
MAIN_SHA = "709bfe7a98649c0f1a170513a99685ed5a33c9bd703d99e1904306695e5dc2fb"
COMPETING_SHA = "936a2700ec1a290bbbc25804fae2bba863e973b5197948c72955ca28dcf83ec8"
PLAN_WITH_CAP_SHA = "a1972f16faa63484d1783d59a5e786ced95d29e435a90b9220d8b1203638dda2"


def digest(raw):
    return sha256(raw).hexdigest()


def compact(value):
    return (json.dumps(value, separators=(",", ":")) + "\n").encode()


def verify(replay, preview, trace, work):
    base = dict(os.environ, TZ="UTC", LC_ALL="C")
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        base.pop(key, None)
    eastern = dict(base, TZ="America/New_York")

    def run(dll, *args, env=base):
        return subprocess.run(["dotnet", dll, *map(str, args)], capture_output=True, env=env, timeout=10)

    def good(dll, *args, env=base):
        result = run(dll, *args, env=env)
        check(result.returncode == 0 and not result.stderr and result.stdout.endswith(b"\n"), result)
        return result.stdout

    def bad(dll, *args, marker=None, code=1):
        result = run(dll, *args)
        check(result.returncode == code and not result.stdout and result.stderr and
              (marker is None or marker in result.stderr), (args, result))

    def options(fixture, quotes=QUOTES, age=250):
        return (quotes, "--scenario", str(fixture) + "-scenario.json", "--policy",
                str(fixture) + "-policy.json", "--max-quote-age-ms", age)

    quotes = [json.loads(line) for line in QUOTES.read_bytes().splitlines()]

    def case(fixture, expected):
        args = options(fixture)
        receipt = good(replay, "paper-unit-cap-receipt", *args)
        legacy = good(replay, "risk-rehearsal", *args)
        check(digest(receipt) == expected and receipt == good(replay, "paper-unit-cap-receipt", *args, env=eastern),
              "Canonical receipt mismatch or time-zone leakage")
        data = json.loads(receipt)
        actions = json.loads(Path(args[2]).read_bytes())["actions"]
        ledger = [json.loads(line) for line in legacy.splitlines()]
        check(data["schemaVersion"] == 1 and data["kind"] == "paperUnitCapReceipt" and
              data["riskReportSha256"] == digest(legacy) and ledger[-1]["kind"] == "riskComplete" and
              data["quoteSha256"] == digest(QUOTES.read_bytes()) and
              data["scenarioSha256"] == digest(Path(args[2]).read_bytes()) and
              data["policySha256"] == digest(Path(args[4]).read_bytes()) and
              data["actionCount"] == ledger[-1]["actionCount"] == len(actions) and
              data["maxQuoteAgeMs"] == ledger[-1]["maxQuoteAgeMs"] == 250 and
              data["maxPotentialUnits"] == ledger[-1]["maxPotentialUnits"] == 4, "Receipt did not bind exact loaded inputs and completion")
        wanted = [i + 1 for i, action in enumerate(actions)
                  if action["type"] == "submit" and action["side"] == "buy"]
        check([row["index"] for row in data["buySubmits"]] == wanted, "A non-buy leaked in or a buy action was omitted")
        for row in data["buySubmits"]:
            i = row["index"] - 1
            action = actions[i]
            audit = ledger[i]
            check((row["quoteLine"], row["quoteSequence"], row["actionId"], row["orderId"], row["requestedUnits"]) ==
                  (action["line"], quotes[action["line"] - 1]["sequence"], action["id"], action["orderId"], action["units"]) and
                  (row["outcome"], row["reason"], row["heldAfter"], row["reservedBuyAfter"], row["filled"]) ==
                  (audit["outcome"], audit["reason"], audit["heldUnits"], audit["contingentBuyUnits"], False),
                  "Receipt diverged from the recorded source and unchanged action outcome")
            if row["evaluation"] is not None:
                state_before = (ledger[i-1]["heldUnits"], ledger[i-1]["contingentBuyUnits"]) if i else (0, 0)
                check((row["evaluation"]["heldBefore"], row["evaluation"]["reservedBuyBefore"]) == state_before,
                      "Cap was not evaluated against actual pre-action state")
        return receipt, data, legacy

    main, m, legacy = case(MAIN, MAIN_SHA)
    competing, c, _ = case(COMPETING, COMPETING_SHA)
    check(digest(legacy) == RISK_SHA, "Original risk golden changed")
    main_rows = {row["actionId"]: row for row in m["buySubmits"]}
    for identity, order, index, requested, passed, reason, reserved in (
        ("C3", "Y", 7, 2, False, "potentialUnitCap", 0),
        ("C4", "Z", 8, 1, True, None, 1),
    ):
        row = main_rows[identity]
        check(row == {"index": index, "quoteLine": 13, "quoteSequence": 11, "actionId": identity,
                      "orderId": order, "requestedUnits": requested, "outcome": "accepted" if passed else "rejected",
                      "reason": reason, "evaluation": {"heldBefore": 3, "reservedBuyBefore": 0, "cap": 4, "passed": passed},
                      "heldAfter": 3, "reservedBuyAfter": reserved, "filled": False}, row)
    admitted, earlier = c["buySubmits"]
    check(admitted["evaluation"]["passed"] and admitted["reservedBuyAfter"] == 4 and earlier ==
          {"index": 2, "quoteLine": 2, "quoteSequence": 2, "actionId": "X", "orderId": "other", "requestedUnits": 1,
           "outcome": "rejected", "reason": "workingOrderExists", "evaluation": None, "heldAfter": 0,
           "reservedBuyAfter": 4, "filled": False}, "Earlier gate inherited a prior observation")

    p = work / "primary.json"
    p.write_bytes(main)
    cpath = work / "competing.json"
    cpath.write_bytes(competing)
    jev_args = ("--native-jev-playback-plan", trace)
    flags = ("--rule-evidence", p, MAIN_SHA, "--rule-evidence", cpath, COMPETING_SHA)
    old = good(preview, *jev_args)
    ordinary = good(preview, "--native-plan", trace)
    check(digest(ordinary) == PLAN_SHA and digest(old) == JEV_SHA, "Existing unflagged preview changed")
    encoded_plan = good(preview, *jev_args, *flags)
    check(digest(encoded_plan) == PLAN_WITH_CAP_SHA and
          encoded_plan == good(preview, *jev_args, *flags, env=eastern), "Historical view bytes changed or leaked timezone")
    plan = json.loads(encoded_plan)
    legacy_plan = json.loads(old)
    pairs = [(plan["initialWindows"], legacy_plan["initialWindows"])] + [
        (new["windows"], old_update["windows"]) for new, old_update in zip(plan["updates"], legacy_plan["updates"], strict=True)
    ]
    section = plan["initialWindows"][-1]["jev"]["recordedPaperRule"]
    for replay_number, (source, expected, data) in enumerate(
        zip(section["sources"], (MAIN_SHA, COMPETING_SHA), (m, c), strict=True), start=1
    ):
        check(source["receiptSha256"] == expected and source["replay"] == replay_number and
              all(value == data[field] for field, value in source.items() if field not in ("receiptSha256", "replay")),
              "Missing historical provenance in UI")
    check("HISTORICAL" in section["heading"] and "Jev timeline and demo checks are separate" in section["context"] and
          "not probabilities or permission to trade" in section["context"] and "Nothing is executed" in section["context"],
          "Historical evidence claimed current authority or correlation")
    for new_windows, old_windows in pairs:
        check(len(new_windows) == 5 and new_windows[:4] == old_windows[:4], "Paper roles changed under evidence opt-in")
        new_jev = deepcopy(new_windows[-1]["jev"])
        check(new_jev.pop("recordedPaperRule") == section and new_jev == old_windows[-1]["jev"],
              "Historical cap data was joined to playback or changed Jev scoring or demo rules")
    for update in plan["updates"]:
        check(update["reopenedJev"] == update["windows"][-1], "Reopen didn't retain independent evidence")
    check("No demo decision or demo rule verdict" in plan["initialWindows"][-1]["body"] and
          "no current demo rule verdict" in plan["updates"][-1]["reopenedJev"]["body"], "Missing/stale wording leaks into historical evidence")
    rows = {r["id"]: r for r in section["rows"]}
    check(set(rows) == {"cap-1-1", "cap-1-2", "cap-1-7", "cap-1-8", "cap-2-1", "cap-2-2"}, rows)
    for key, result, percent, parts in (
        ("cap-1-7", "Block", 0, ("C3/Y", "quote line 13, seq 11", "Requested 2", "held 3 + reserved 0", "cap 4", "potentialUnitCap")),
        ("cap-1-8", "Pass", 100, ("C4/Z", "quote line 13, seq 11", "Requested 1", "held 3 + reserved 0", "cap 4",
                                 "reserved 1", "no fill")),
        ("cap-2-2", "Not evaluated", None, ("X/other", "workingOrderExists")),
    ):
        row = rows[key]
        check(row["result"] == result and row["percent"] == percent and
              row["barText"] == ("" if percent is None else f"{percent}%") and
              row["barFraction"] == (None if percent is None else percent / 100) and
              row["barVisible"] == (percent is not None) and all(part in row["text"] for part in parts), row)
    only = json.loads(good(preview, *jev_args, *flags[:3]))["initialWindows"][-1]["jev"]["recordedPaperRule"]
    check(len(only["sources"]) == 1 and len(only["rows"]) == 4, "One receipt is not independently usable")
    bad(preview, "--gtk", trace, "--synthetic-jev", *flags, marker=b"no GTK initialization", code=3)

    # Invalid receipt never emits a plan, even when a valid first receipt was available.
    f = work / "bad.json"
    def invalid(data, expected=None, marker=None):
        f.write_bytes(data)
        bad(preview, *jev_args, *flags[:3], "--rule-evidence", f, expected or digest(data), marker=marker)
    invalid(b"{", MAIN_SHA, b"SHA-256 mismatch")  # Check external pin before parsing.
    invalid(main, MAIN_SHA.upper(), b"lowercase")
    invalid(b"{")
    invalid(b"", marker=b"byte limit")
    invalid(b"x" * (512 * 1024 + 1), marker=b"byte limit")
    invalid(b" " + main, marker=b"canonical")
    invalid(main.replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1', 1))
    invalid(main.replace(b'"filled":false', b'"filled":null', 1))
    invalid(main.replace(b'"filled":false', b'"madeUp":false', 1))
    invalid(main.replace(b'"filled":false', b'"filled":true', 1), marker=b"recorded paper buy")
    invalid(main.replace(b'"heldBefore":3', b'"heldBefore":4', 1), marker=b"cap evaluation")
    invalid(competing.replace(b'"evaluation":null', b'"evaluation":{"heldBefore":0,"reservedBuyBefore":0,"cap":4,"passed":true}', 1),
            marker=b"cap evaluation")
    invalid(main.replace(b'"evaluation":{"heldBefore":3,"reservedBuyBefore":0,"cap":4,"passed":false}', b'"evaluation":null'),
            marker=b"earlier paper gate")
    invalid(main.replace(b'"index":8', b'"index":7', 1), marker=b"recorded paper buy")
    bad(preview, *jev_args, "--rule-evidence", work / "absent.json", MAIN_SHA)

    # Ensure digest comes from the actual policy bytes; canonical output is not tied to a hard-coded cap.
    varied = work / "varied"
    s = Path(str(varied) + "-scenario.json")
    pol = Path(str(varied) + "-policy.json")
    s.write_bytes(Path(str(MAIN) + "-scenario.json").read_bytes())
    raw_policy = Path(str(MAIN) + "-policy.json").read_bytes()
    pol.write_bytes(raw_policy + b" ")
    args = options(varied)
    v = json.loads(good(replay, "paper-unit-cap-receipt", *args))
    check(v == dict(m, policySha256=digest(raw_policy + b" ")), "Policy was reread or normalized for provenance")
    policy = json.loads(raw_policy)
    pol.write_bytes(compact(dict(policy, maxPotentialUnits=3)))
    changed = json.loads(good(replay, "paper-unit-cap-receipt", *args))
    changed_rows = {r["actionId"]: r for r in changed["buySubmits"]}
    check(changed["maxPotentialUnits"] == 3 and changed_rows["C3"]["evaluation"]["passed"] and
          changed_rows["C4"]["evaluation"] is None and changed_rows["C4"]["reason"] == "workingOrderExists",
          "Observation did not reflect the actual changed policy/earlier gate")
    changed_age = json.loads(good(replay, "paper-unit-cap-receipt", *options(varied, age=251)))
    check(changed_age["maxQuoteAgeMs"] == 251 and changed_age["riskReportSha256"] != changed["riskReportSha256"],
          "Age not bound through the actual replay")

    # Bind a deliberately malformed terminal quote to all pins: earlier valid actions must never publish a receipt.
    q = work / "trailing-invalid-quote.jsonl"
    q.write_bytes(QUOTES.read_bytes() + b"{\n")
    s.write_bytes(compact(dict(json.loads(s.read_bytes()), quoteSha256=digest(q.read_bytes()))))
    pol.write_bytes(compact(dict(policy, quoteSha256=digest(q.read_bytes()), scenarioSha256=digest(s.read_bytes()))))
    bad(replay, "paper-unit-cap-receipt", *options(varied, quotes=q), marker=b"receipt failed")

    s.write_bytes(compact(dict(quoteSha256=digest(QUOTES.read_bytes()), schemaVersion=1, actions=[])))
    pol.write_bytes(compact(dict(policy, scenarioSha256=digest(s.read_bytes()))))
    no_buys = good(replay, "paper-unit-cap-receipt", *args)
    check(json.loads(no_buys)["buySubmits"] == [], "Empty successful case invented a rule verdict")
    empty = work / "empty.json"
    empty.write_bytes(no_buys)
    viewed = json.loads(good(preview, *jev_args, "--rule-evidence", empty, digest(no_buys)))
    nothing = viewed["initialWindows"][-1]["jev"]["recordedPaperRule"]
    check(nothing["rows"] == [] and "No buy submits were recorded." in nothing["context"],
          "Empty case was hidden or presented as a pass")

    def with_actions(actions):
        s.write_bytes(compact(dict(quoteSha256=digest(QUOTES.read_bytes()), schemaVersion=1, actions=actions)))
        pol.write_bytes(compact(dict(policy, scenarioSha256=digest(s.read_bytes()))))
        return good(replay, "paper-unit-cap-receipt", *args)

    submit = dict(line=2, type="submit", id="start", orderId="B", side="buy", units=4)
    duplicated = json.loads(with_actions([submit, submit]))["buySubmits"]
    check(duplicated[0]["evaluation"]["passed"] and duplicated[1]["outcome"] == "duplicate" and
          duplicated[1]["reason"] == "duplicateId" and duplicated[1]["evaluation"] is None,
          "Duplicate buy re-used a previous outcome or ran a new evaluation")
    too_many = with_actions([dict(submit, id=f"B-{n}", orderId=f"B-{n}", units=5) for n in range(13)])
    check(len(json.loads(too_many)["buySubmits"]) == 13, "Receipt incorrectly inherited UI row bounds")
    long_path = work / "many.json"
    long_path.write_bytes(too_many)
    bad(preview, *jev_args, "--rule-evidence", long_path, digest(too_many), marker=b"at most 12")

    alias = work / "paper-unit-cap-receipt"
    alias.write_bytes(QUOTES.read_bytes())
    alias_result = subprocess.run(["dotnet", replay, alias.name, "--max-quote-age-ms", "250"], cwd=work,
                                  capture_output=True, env=base, timeout=10)
    check(alias_result.returncode == 0 and not alias_result.stderr and
          alias_result.stdout == good(replay, QUOTES, "--max-quote-age-ms", 250), "Legacy command-like quote filename broken")
    return main, competing, encoded_plan


if __name__ == "__main__":
    replay, preview, trace = (Path(p).resolve(strict=True) for p in sys.argv[1:4])
    with TemporaryDirectory() as temp:
        results = verify(replay, preview, trace, Path(temp))
    if len(sys.argv) > 4:
        for name, report in zip(("paper-unit-cap-main.json", "paper-unit-cap-competing.json", "paper-unit-cap-plan.json"),
                                results, strict=True):
            with (Path(sys.argv[4]) / name).open("xb") as output:
                output.write(report)
    print("PASS: original paper cap predicate, complete provenance, historical binary bars and early-gate no-bar;",
          "SHA-256", digest(results[-1]))
