"""Black-box execution-cost sensitivity: pinned synthetic input, actual native paths, matched denominators."""

from copy import deepcopy
from decimal import Decimal as D
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "fixtures" / "synthetic-cost-sensitivity-study.json"
PLAN = ROOT / "fixtures" / "synthetic-cost-sensitivity-plan.json"
STUDY_SHA = "37ced1429d668690857e8860eae6edba104c757155a92c98362e106ddef5fd55"
PLAN_SHA = "2a1dc25f1f5e63fca7bf5c0b1734ad29f759faf83433170639dcc74287c77a47"
REPORT_SHA = "9e34f1d30ff891d22d0c7a531a6bd67efa4ab6bc4269469402c9e36ca66c6b64"
LEGACY = ROOT / "fixtures" / "synthetic-strategy-study-v1.json"
LEGACY_SHA = "da7565ac97454054cb6534bdafbf0d1529364e5b8b0e20d3a3fb2c4eb068d67e"
SENSITIVE = (b"secret local file", b"secret-vendor", b"expiry", b"no-stress-mark")


def digest(bytes_):
    return sha256(bytes_).hexdigest()


def pin(path):
    return digest(path.read_bytes())


def raw(obj):
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode("ascii")


def run(dll, args, *, zone="UTC", cwd=ROOT):
    return subprocess.run(["dotnet", dll, *args], cwd=cwd, env=dict(os.environ, TZ=zone, LC_ALL="C"),
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=6)


def invoke(dll, study, plan, study_sha=None, plan_sha=None, **opts):
    return run(dll, ["strategy-cost-sensitivity", study, study_sha or pin(study), plan, plan_sha or pin(plan)], **opts)


def payload(result):
    assert result.returncode == 0 and not result.stderr, result
    assert result.stdout.count(b"\n") == 1 and result.stdout.endswith(b"\n"), result
    return json.loads(result.stdout, parse_float=D)


def fail(result, label=None, code=1):
    assert result.returncode == code and not result.stdout and result.stderr, result
    if label:
        assert label in result.stderr, result
    assert not any(token in result.stderr for token in SENSITIVE), result


def index(out):
    assert out["kind"] == "syntheticExecutionCostSensitivity" and out["syntheticOnly"] and out["descriptiveOnly"]
    assert out["units"] == "fictionalQuoteUnits" and not out["blindedHoldout"] and not out["rankingsComputed"]
    assert out["quoteAgeMs"] == 250
    return {s["id"]: {(c["id"], a["arm"]): a for c in s["cases"] for a in c["arms"]} for s in out["sessions"]}


def row(table, scenario, case, arm="fixedEntry"):
    return table[scenario][case, arm]


def line(fill):
    return fill["quote"]["line"] if fill else None


def stage(temp, *, plan=None, new_study=None):
    study = temp / "secret local file study.json"
    plan_path = temp / "secret local file plan.json"
    study.write_bytes(EXAMPLE.read_bytes() if new_study is None else new_study)
    doc = json.loads(PLAN.read_bytes()) if plan is None else deepcopy(plan)
    doc["studySha256"] = pin(study)
    plan_path.write_bytes(raw(doc))
    return study, plan_path


def compare_reference(dll, fixture, rows):
    legacy = payload(run(dll, ["strategy-study", fixture]))
    for s in legacy["sessions"]:
        for value in s["arms"]:
            newer = row(rows, s["id"], "reference", value["arm"])
            if value["intent"] is None:
                assert newer["intent"] is None
            else:
                assert newer["intent"]["line"] == value["intent"]["line"]
            for side in ("entry", "exit"):
                old, now = value[side], newer[side]
                if old is None:
                    assert now is None
                else:
                    assert (now["quote"]["line"], now["quotedPrice"], now["modeledPrice"], now["fee"]) == (
                        old["line"], old["quotedPrice"], old["price"], old["fee"])
            for k in ("exitTargetAtUtc", "fillCount", "remainingUnits", "cashMovement",
                      "feesPaid", "slippagePaid", "realizedNet", "resolvedNet"):
                assert newer[k] == value[k], (k, old, now)
            assert not any(newer[k] for k in ("entryAnchorChanged", "exitAnchorChanged", "intentAnchorChanged"))


def reference(dll, temp):
    assert pin(EXAMPLE) == STUDY_SHA and pin(PLAN) == PLAN_SHA
    result = invoke(dll, EXAMPLE, PLAN, STUDY_SHA, PLAN_SHA)
    out = payload(result)
    assert digest(result.stdout) == REPORT_SHA
    assert invoke(dll, EXAMPLE, PLAN, zone="America/New_York", cwd=temp).stdout == result.stdout
    assert out["studySha256"] == STUDY_SHA and out["planSha256"] == PLAN_SHA and out["referenceCaseId"] == "reference"
    assert [c["id"] for c in out["cases"]] == ["fee-only", "reference", "slipped", "zero-cost"]
    rows = index(out)
    compare_reference(dll, EXAMPLE, rows)
    unchanged = run(dll, ["strategy-study", LEGACY])
    assert not unchanged.stderr and digest(unchanged.stdout) == LEGACY_SHA
    # Each emitted anchor identifies the exact original quote string and its
    # containing raw array, independently of fee- or slip-derived fill fields.
    tapes = re.findall(rb'"quotes":(\[\n.*?\n\])', EXAMPLE.read_bytes(), flags=re.S)
    assert len(tapes) == len(out["sessions"])
    for s, tape in zip(out["sessions"], tapes, strict=True):
        assert s["quoteTapeSha256"] == digest(tape)
        for arm in rows[s["id"]].values():
            for anchor in (arm["intent"], arm["entry"]["quote"] if arm["entry"] else None,
                           arm["exit"]["quote"] if arm["exit"] else None,
                           arm["lastHypotheticalMark"]["quote"] if arm["lastHypotheticalMark"] else None):
                if anchor is not None:
                    quoted = tape.splitlines()[anchor["line"]].strip().removesuffix(b",")
                    assert anchor["rawQuoteSha256"] == digest(quoted)
                    assert anchor["sequence"] == json.loads(quoted)["sequence"]

    for arm in ("fixedEntry", "trailingBid"):
        base = row(rows, "fills-later", "reference", arm)
        fee = row(rows, "fills-later", "fee-only", arm)
        slip = row(rows, "fills-later", "slipped", arm)
        assert base["intent"]["line"] == 3 and line(base["entry"]) == 4 and line(base["exit"]) == 5
        assert base["feesPaid"] == base["slippagePaid"] == D(".02")
        assert base["resolvedNet"] == D("-.06") and base["resolvedNetDeltaFromReference"] == 0
        assert fee["entry"]["quote"] == base["entry"]["quote"] and fee["exit"]["quote"] == base["exit"]["quote"]
        assert fee["exit"]["fee"] == D(".02") and fee["exit"]["modeledPrice"] == D(".01")
        assert fee["resolvedNet"] == D("-.08") and fee["resolvedNetDeltaFromReference"] == D("-.02")
        assert not fee["entryAnchorChanged"] and not fee["exitAnchorChanged"] and fee["referenceExitInThisCase"] is None
        assert slip["entry"]["quote"] == base["entry"]["quote"] and line(slip["exit"]) == 6
        assert slip["entry"]["modeledPrice"] == D(".06") and slip["exit"]["modeledPrice"] == D(".01")
        assert slip["resolvedNet"] == D("-.07") and slip["resolvedNetDeltaFromReference"] == D("-.01")
        assert slip["exitAnchorChanged"] and not slip["entryAnchorChanged"]
        evidence = slip["referenceExitInThisCase"]
        assert evidence["quote"] == base["exit"]["quote"] and evidence["gateVerdict"] == "ready"
        assert evidence["decision"] == "nonpositiveSlippedBid" and not evidence["slippedBidPositive"]
        assert evidence["sourceAfterExitIntent"] and evidence["arrivedByExitDeadline"] and not evidence["marked"]

        late = row(rows, "expiry", "slipped", arm)
        assert late["terminalState"] == "unresolvedAtSessionEnd" and late["remainingUnits"] == 1
        assert late["exit"] is None and late["realizedNet"] == 0 and late["cashMovement"] == D("-.07")
        assert late["feesPaid"] == D(".01") and late["slippagePaid"] == D(".02") and late["fillCount"] == 1
        assert late["resolvedNet"] is late["resolvedNetDeltaFromReference"] is None
        mark = late["lastHypotheticalMark"]
        assert mark["quote"]["line"] == 6 and mark["hypotheticalNetLiquidation"] == D("-.07")
        assert mark["quote"]["receivedAtUtc"].endswith("55.0000001Z")
        assert row(rows, "no-stress-mark", "slipped", arm)["lastHypotheticalMark"] is None
        opened = row(rows, "reference-open", "reference", arm)
        assert opened["resolvedNet"] is opened["resolvedNetDeltaFromReference"] is None
        cheaper = row(rows, "reference-open", "zero-cost", arm)
        assert cheaper["resolvedNet"] == D("-.03") and cheaper["resolvedNetDeltaFromReference"] is None
        unfilled = row(rows, "unfilled", "slipped", arm)
        assert unfilled["terminalState"] == "intentUnfilled" and unfilled["intent"]["line"] == 3
        assert unfilled["resolvedNet"] == unfilled["resolvedNetDeltaFromReference"] == 0 and unfilled["entry"] is None

    for session in rows.values():
        for (_, arm), got in session.items():
            if arm == "noTrade":
                assert got["terminalState"] == "noIntent" and got["fillCount"] == got["remainingUnits"] == 0
                assert got["resolvedNet"] == got["resolvedNetDeltaFromReference"] == got["cashMovement"] == 0
                assert got["intent"] is got["entry"] is got["exit"] is got["lastHypotheticalMark"] is None

    pairs = {(q["caseId"], q["split"], q["arm"]): q for q in out["paired"]}
    expected = {
        ("slipped", "dev", "fixedEntry"): (3, 2, ["reference-open"], D("-.01"), None),
        ("slipped", "eval", "fixedEntry"): (2, 0, ["expiry", "no-stress-mark"], None, None),
        ("reference", "eval", "fixedEntry"): (2, 1, ["no-stress-mark"], 0, None),
        ("zero-cost", "dev", "fixedEntry"): (3, 2, ["reference-open"], D(".04"), None),
        ("slipped", "eval", "noTrade"): (2, 2, [], 0, 0),
    }
    for pair, exp in expected.items():
        assert tuple(pairs[pair][key] for key in ("sessionCount", "matchedResolvedSessions", "unmatchedSessionIds",
                                               "matchedResolvedDeltaSubtotal", "completePairedDelta")) == exp
    assert len(pairs) == 4 * 2 * 3
    return out, result.stdout


def edge_cases(dll, temp, original):
    capture = EXAMPLE.read_bytes()
    old_tick = b"2026-01-05T14:30:55.0000001Z"
    assert capture.count(old_tick) == 2
    study, plan = stage(temp, new_study=capture.replace(old_tick, b"2026-01-05T14:30:55.0000000Z"))
    exact = payload(invoke(dll, study, plan))
    cut = row(index(exact), "expiry", "slipped")
    assert line(cut["exit"]) == 6 and cut["resolvedNet"] == D("-.07") and cut["remainingUnits"] == 0
    assert cut["lastHypotheticalMark"]["quote"]["line"] < 6  # A fill isn't a hypothetical mark.
    assert exact["sessions"][3]["quoteTapeSha256"] != original["sessions"][3]["quoteTapeSha256"]
    assert all(exact["sessions"][i]["quoteTapeSha256"] == original["sessions"][i]["quoteTapeSha256"]
               for i in (0, 1, 2, 4))

    plan_doc = json.loads(PLAN.read_bytes())
    plan_doc["cases"] = plan_doc["cases"][::-1]
    study, plan = stage(temp, plan=plan_doc)
    reordered = payload(invoke(dll, study, plan))
    assert reordered["planSha256"] != original["planSha256"]
    assert {k: v for k, v in reordered.items() if k != "planSha256"} == {
        k: v for k, v in original.items() if k != "planSha256"}

    plan_doc["cases"] = plan_doc["cases"][:1] + [c for c in plan_doc["cases"] if c["id"] == "reference"]
    study, plan = stage(temp, plan=plan_doc)
    assert len(payload(invoke(dll, study, plan))["cases"]) == 2
    for i in range(6):
        amount = 10_000 if i == 5 else i + 100
        plan_doc["cases"].append(dict(id=f"stress-{i}", feePerFillCents=amount, slippagePerFillCents=amount))
    study, plan = stage(temp, plan=plan_doc)
    out = payload(invoke(dll, study, plan))
    assert len(out["cases"]) == 8
    max_case = row(index(out), "fills-later", "stress-5")
    assert max_case["remainingUnits"] == 1 and max_case["cashMovement"] == D("-200.04")

    # Exact size ceilings accept valid JSON with trailing whitespace, not a
    # smaller implicit budget or reading beyond the declared regular file bytes.
    study, plan = stage(temp, new_study=capture.ljust(1 << 20, b" "))
    plan.write_bytes(plan.read_bytes().ljust(16 << 10, b" "))
    assert payload(invoke(dll, study, plan))["studySha256"] == pin(study)
    plan.write_bytes(plan.read_bytes() + b" ")
    fail(invoke(dll, study, plan), b"bounded single-link regular plan")
    study, plan = stage(temp, new_study=capture.ljust((1 << 20) + 1, b" "))
    fail(invoke(dll, study, plan), b"bounded single-link regular study")


def refusal_cases(dll, temp):
    fail(invoke(dll, EXAMPLE, PLAN, PLAN_SHA, STUDY_SHA), b"plan digest mismatch")
    fail(invoke(dll, EXAMPLE, PLAN, "A" * 64, PLAN_SHA), b"lowercase SHA-256")
    fail(invoke(dll, EXAMPLE, PLAN, "f" * 64, PLAN_SHA), b"does not bind")
    fail(run(dll, ["strategy-cost-sensitivity", EXAMPLE, STUDY_SHA, PLAN]), b"Usage:", code=2)

    study, plan = stage(temp)
    study.write_bytes(study.read_bytes() + b" ")
    fail(invoke(dll, study, plan, STUDY_SHA), b"study digest mismatch")
    bad_data = json.loads(PLAN.read_bytes())
    mutations = [
        lambda d: d.pop("cases"),
        lambda d: d.update(referenceCaseId="fee-only"),
        lambda d: d.update(referenceCaseId="omitted"),
        lambda d: d.update(protocol="other-v1"),
        lambda d: d.update(schemaVersion=True),
        lambda d: d.update(extra="no"),
        lambda d: d["cases"][1].update(id="reference"),
        lambda d: d["cases"][1].update(id="UPPER"),
        lambda d: d["cases"][1].update(id="a" * 33),
        lambda d: d["cases"][1].update(feePerFillCents=1, slippagePerFillCents=1),
        lambda d: d["cases"][1].update(feePerFillCents=-1),
        lambda d: d["cases"][1].update(feePerFillCents=10_001),
        lambda d: d["cases"][1].update(feePerFillCents=2.0),
        lambda d: d["cases"][1].update(feePerFillCents="2"),
        lambda d: d["cases"][1].update(slippagePerFillCents=None),
        lambda d: d["cases"][1].pop("slippagePerFillCents"),
        lambda d: d["cases"][1].update(winner="reference"),
        lambda d: d.update(cases=d["cases"][:1]),
        lambda d: d.update(cases=[{"id": f"i-{i}", "feePerFillCents": i, "slippagePerFillCents": 1} for i in range(9)]),
    ]
    for mutate in mutations:
        bad = deepcopy(bad_data)
        mutate(bad)
        study, plan = stage(temp, plan=bad)
        fail(invoke(dll, study, plan))  # Both new raw digests are correct.
    for bad in (b"", b"[" * 90 + b"]" * 90,
                raw(bad_data).replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1'),
                raw(bad_data).replace(b'"feePerFillCents":2', b'"feePerFillCents":2e0'),
                raw(bad_data).replace(b'"feePerFillCents":0', b'"feePerFillCents":-0')):
        plan.write_bytes(bad)
        fail(invoke(dll, study, plan))

    late = json.loads(EXAMPLE.read_bytes())
    late["sessions"][-1]["quotes"][-1]["source"] = "secret-vendor"
    study, plan = stage(temp, new_study=raw(late))
    fail(invoke(dll, study, plan), b"invalid study input")
    late = json.loads(EXAMPLE.read_bytes())
    late["sessions"][-1]["quotes"][-1]["eventAtUtc"] = "2026-01-05T14:31:08.00000001Z"
    study, plan = stage(temp, new_study=raw(late))
    fail(invoke(dll, study, plan), b"invalid study input")
    late = json.loads(EXAMPLE.read_bytes())
    late["sessions"][-1]["quotes"] *= 28
    study, plan = stage(temp, new_study=raw(late))
    fail(invoke(dll, study, plan), b"invalid study input")

    study, plan = stage(temp)
    # Never wait on a FIFO or open a followed alias, even with otherwise legal pins.
    fifo = temp / "secret local file FIFO"
    os.mkfifo(fifo)
    fail(invoke(dll, fifo, plan, STUDY_SHA), b"bounded single-link regular study")
    fail(invoke(dll, study, fifo, plan_sha=pin(plan)), b"bounded single-link regular plan")
    fail(invoke(dll, temp, plan, STUDY_SHA), b"bounded single-link regular study")
    leaf = temp / "secret local file link"
    leaf.symlink_to(study)
    fail(invoke(dll, leaf, plan, STUDY_SHA), b"bounded single-link regular study")
    leaf.unlink()
    target_dir = temp / "genuine parent"
    target_dir.mkdir()
    real = target_dir / "study"
    real.write_bytes(study.read_bytes())
    leaf.symlink_to(target_dir, target_is_directory=True)
    fail(invoke(dll, leaf / "study", plan, STUDY_SHA), b"without following links")
    alias = temp / "hard alias"
    os.link(study, alias)
    fail(invoke(dll, study, plan, STUDY_SHA), b"bounded single-link regular study")


if __name__ == "__main__":
    dll = Path(sys.argv[1]).resolve()
    with TemporaryDirectory(prefix="egm-cost-sensitivity-") as d:
        temp = Path(d)
        frozen, report_bytes = reference(dll, temp)
        edge_cases(dll, temp, frozen)
        refusal_cases(dll, temp)
    if len(sys.argv) == 3:
        with Path(sys.argv[2]).open("xb") as evidence:
            evidence.write(report_bytes)
    print("PASS: real synthetic replay cost paths, same-anchor pairing, late/null semantics, and bounded pinned inputs")
