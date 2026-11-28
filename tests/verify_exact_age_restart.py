"""Integrated native replay oracle at a cancel-pending checkpoint and exact quote-clock edges."""
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

DLL = Path(sys.argv[1]).resolve()
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/synthetic-replay-timing-boundary-v1.jsonl"
TAPE_PIN = "34d407bc42ad8a95910c7fcd52ef967df1b14702d21853119c1ea2c5375c00eb"
CUT = 4
EPOCH = "exact-age-restart-epoch"

def encode(doc):
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=True).encode()

def sha(raw):
    return sha256(raw).hexdigest()

def action(line, kind, identity, order, **spec):
    return dict(line=line, type=kind, id=identity, orderId=order, **spec)

ACTIONS = [
    action(1, "submit", "buy", "B", side="buy", units=2),
    action(1, "fill", "partial", "B", units=1),
    action(2, "fill", "future-fill", "B", units=1),
    action(2, "requestCancel", "request", "B"),
    action(3, "confirmCancel", "confirm", "B"),
    action(4, "submit", "reduce", "S", side="sell", units=1),
    action(4, "fill", "reduction-fill", "S", units=1),
    action(5, "submit", "stale-buy", "STALE", side="buy", units=1),
    action(6, "submit", "stale-buy", "STALE", side="buy", units=1),
    action(7, "submit", "lower-buy", "LOWER", side="buy", units=1),
]
# Exact authored outputs; the fill avoids the submit path's working-order precedence.
# Tuple = [quote verdict, action status, rule reason, held units, reserved buy units, working order].
EXPECT = [
    ("ready", "accepted", None, 0, 2, "B"),
    ("ready", "accepted", None, 1, 1, "B"),
    ("futureQuote", "rejected", "quoteNotReady", 1, 1, "B"),
    ("futureQuote", "accepted", None, 1, 1, "B"),
    ("ready", "accepted", None, 1, 0, None),
    ("ready", "accepted", None, 1, 0, "S"),
    ("ready", "accepted", None, 0, 0, None),
    ("staleQuote", "rejected", "quoteNotReady", 0, 0, None),
    ("ready", "duplicate", "duplicateId", 0, 0, None),
    ("outOfOrder", "rejected", "quoteNotReady", 0, 0, None),
]
assert sha(FIXTURE.read_bytes()) == TAPE_PIN

def ticks(raw_utc):
    # The authored UTC fixture has exact 7-digit decimal fractions. Avoid datetime's microsecond truncation.
    assert len(raw_utc) == 28 and raw_utc[19] == "." and raw_utc[-1] == "Z"
    whole = datetime.fromisoformat(raw_utc[:19]) - datetime(1, 1, 1)
    return (whole.days * 86400 + whole.seconds) * 10_000_000 + int(raw_utc[20:27])

assert [ticks(q["receivedAtUtc"]) - ticks(q["eventAtUtc"])
        for q in map(json.loads, FIXTURE.read_bytes().splitlines())] == [0, -1, 2499999, 2500000, 2500001, 0, 1000000]

def run(*args, age=250, tz="UTC", code=0, error=None):
    p = subprocess.run(["dotnet", str(DLL), *map(str, args), "--max-quote-age-ms", str(age)],
                       env=dict(os.environ, TZ=tz), stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=20)
    assert p.returncode == code and (not p.stderr if not code else not p.stdout and error in p.stderr), p
    return p.stdout

def rows(raw):
    return [json.loads(line) for line in raw.splitlines()]

def inputs(folder, actions, prefix=""):
    scenario, policy = folder/f"{prefix}scenario", folder/f"{prefix}policy"
    scenario.write_bytes(encode(dict(schemaVersion=1, quoteSha256=TAPE_PIN, actions=actions)))
    policy.write_bytes(encode(dict(schemaVersion=1, quoteSha256=TAPE_PIN,
                                   scenarioSha256=sha(scenario.read_bytes()), maxPotentialUnits=4)))
    return (FIXTURE, "--scenario", scenario, "--policy", policy)

with TemporaryDirectory() as directory:
    d = Path(directory)
    opts = inputs(d, ACTIONS)
    plain_opts = opts[:-2]
    tape = rows(run(FIXTURE))
    assert [x["result"] for x in tape] == ["ready", "futureQuote", "ready", "ready", "staleQuote", "ready", "outOfOrder"]
    risk_rows = rows(run("risk-rehearsal", *opts))
    risks, terminal = risk_rows[:-1], risk_rows[-1]
    for act, got, want in zip(ACTIONS, risks, EXPECT, strict=True):
        assert (got["id"], got["line"], got["type"]) == (act["id"], act["line"], act["type"])
        assert (got["quoteResult"], got["outcome"], got["reason"], got["heldUnits"],
                got["contingentBuyUnits"], got["workingOrderId"]) == want, (got, want)
        assert got["potentialUnits"] == want[3] + want[4]
    assert terminal["heldUnits"] == terminal["contingentBuyUnits"] == 0
    paper = rows(run("paper", *plain_opts))
    pending = paper[CUT-1]["order"]
    assert pending["cancelPending"] and pending["outstanding"] == 1 and pending["filled"] == 1
    assert paper[CUT]["order"]["outstanding"] == 0 and not paper[CUT]["order"]["cancelPending"]
    assert paper[8]["originalIndex"] == 8 and paper[8]["fill"] is None and paper[-1]["fillCount"] == 2
    # Independently show the subsequent Ready quote is not what permits cancellation.
    bad_quote_confirm = [*ACTIONS[:CUT], dict(ACTIONS[CUT], line=2)]
    counterpaper = rows(run("paper", *inputs(d, bad_quote_confirm, "alternate-")[:-2]))
    assert counterpaper[CUT]["quoteResult"] == "futureQuote" and counterpaper[CUT]["outcome"] == "accepted"
    assert counterpaper[CUT]["order"]["outstanding"] == 0

    native_full = json.loads(run("engine-rehearsal", *opts))
    action_frames = native_full["snapshots"][1:len(ACTIONS) + 1]
    for capture, act, want in zip(action_frames, ACTIONS, EXPECT, strict=True):
        state = capture["frame"]["snapshot"]["state"]
        applied = state["lastAction"]
        assert (state["heldUnits"], state["contingentBuyUnits"], state["workingOrderId"]) == want[3:]
        assert (applied["id"], applied["line"], applied["outcome"], applied["reason"]) == (
            act["id"], act["line"], want[1], want[2])
    receipt = d / "observed-prefix"
    exact = run("engine-checkpoint", *opts, "--after-actions", CUT)
    receipt.write_bytes(exact)
    frozen = json.loads(exact)
    expected_prefix = native_full["snapshots"][CUT]["frame"]
    assert frozen["quoteLineRead"] == 2 and frozen["afterActions"] == CUT
    assert frozen["snapshotSha256"] == expected_prefix["snapshotSha256"]
    resume_opts = (*opts, "--checkpoint", receipt, "--restart-epoch", EPOCH)
    first = run("engine-resume", *resume_opts)
    assert run("engine-resume", *resume_opts, tz="America/New_York") == first
    resumed = json.loads(first)
    assert resumed["checkpoint"] == expected_prefix and resumed["runStatus"] == "completed"
    assert resumed["afterActions"] == CUT and resumed["quoteLineReadAtCheckpoint"] == 2
    assert not resumed["observerStale"] and resumed["fault"] is None
    restored = resumed["restored"]["snapshot"]["state"]
    assert (restored["heldUnits"], restored["contingentBuyUnits"], restored["workingOrderId"]) == (1, 1, "B")
    assert restored["lastAction"]["type"] == "requestCancel"
    assert resumed["finalRiskReportSha256"] == native_full["finalRiskReportSha256"] == sha(run("risk-rehearsal", *opts))
    for actual, expected in zip([resumed["restored"], *resumed["suffix"]], native_full["snapshots"][CUT:], strict=True):
        payload = actual["snapshot"]
        assert payload["epoch"] == EPOCH and actual["snapshotSha256"] == sha(encode(payload))
        assert dict(payload, epoch=frozen["verificationEpoch"]) == expected["frame"]["snapshot"]
    run("engine-resume", *resume_opts, age=249, code=1, error=b"engineCheckpointMismatch")
    run("engine-resume", *resume_opts, age=251, code=1, error=b"engineCheckpointMismatch")
    assert receipt.read_bytes() == exact

print("PASS: exact age edges through native exposure, future cancel-pending checkpoint, independent uninterrupted parity, changed age rejected")
