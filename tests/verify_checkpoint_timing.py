"""Actual CLI checkpoint/restore and independent uninterrupted frame/quantile verification."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

DLL = Path(sys.argv[1]).resolve()
FIX = Path(__file__).resolve().parent.parent / "fixtures"
Q = FIX / "synthetic-quotes.jsonl"
S = FIX / "synthetic-risk-scenario.json"
P = FIX / "synthetic-risk-policy.json"

def run(mode, *extra, code=0, scenario=S):
    p = subprocess.run(("dotnet", str(DLL), mode, str(Q), "--scenario", str(scenario), "--policy", str(P),
                        *map(str, extra), "--max-quote-age-ms", "250"), capture_output=True, timeout=30)
    assert p.returncode == code and (not p.stderr if not code else not p.stdout), p
    return p.stdout

names = (
    "receiptJsonEncodeAndMemoryWrite",
    "boundedReceiptFileRead",
    "parseFrozenInputsRebuildPrefixAndVerifyReceipt",
    "epochRebindAndDecodedObserverFrameVerification",
    "firstResumedActionAdvanceAndFrameDecode",
    "firstUninterruptedActionAdvanceAndFrameDecode",
)
with TemporaryDirectory() as d:
    receipt = Path(d) / "receipt"
    opts = ("--checkpoint", receipt, "--restart-epoch", "incremental-restored-epoch")
    all_actions = len(json.loads(S.read_bytes())["actions"])
    for cut in (4, all_actions):
        original = run("engine-checkpoint", "--after-actions", cut)
        if cut == 4:
            assert sha256(original).hexdigest() == "cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e"
        receipt.write_bytes(original)
        row = json.loads(run("synthetic-checkpoint-timing", *opts))
        assert row["frequencyHz"] > 0 and row["clock"] == "localMonotonicStopwatch"
        assert row["eventClock"] == "recordedFixtureUtcNotStopwatch" and not row["filesystemDurabilityMeasured"]
        assert row["checkpointReceiptSha256"] == sha256(original).hexdigest() and receipt.read_bytes() == original
        assert row["prefixFrameSha256"] == json.loads(original)["snapshotSha256"]
        assert row["afterActions"] == cut and row["trials"] == 3
        assert [s["stage"] for s in row["stages"]] == list(names)
        for i, stage in enumerate(row["stages"]):
            values = sorted(stage["samples"])
            n = len(values)
            assert stage["sampleCount"] == n == (0 if i >= 4 and cut == all_actions else 3)
            assert all(type(t) is int and t >= 0 for t in values)
            for key, p in (("min", 1), ("p50", 50), ("p95", 95), ("p99", 99), ("max", 100)):
                assert stage[key] == (values[(p*n+99)//100-1] if n else None)
        if cut < all_actions:
            resume = json.loads(run("engine-resume", *opts))
            first = json.loads(run("engine-checkpoint", "--after-actions", cut + 1))
            assert row["firstActionComparison"] == "equalAfterEpochNormalization"
            assert row["resumedFirstActionFrameSha256"] == resume["suffix"][0]["snapshotSha256"]
            assert row["uninterruptedFirstActionFrameSha256"] == first["snapshotSha256"]
        else:
            assert row["firstActionComparison"] == "noSuffixAction"
            assert row["resumedFirstActionFrameSha256"] is row["uninterruptedFirstActionFrameSha256"] is None

    receipt.write_bytes(original + b" ")
    run("synthetic-checkpoint-timing", *opts, code=1)
    receipt.unlink()
    run("synthetic-checkpoint-timing", *opts, code=1)
print("PASS: exact checkpoint timing stages, real first action comparison and terminal/invalid distinction")
