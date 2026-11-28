#!/usr/bin/env python3
"""Actual CLI projections, internally audited effects, exact receipt and trust pin oracles."""
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

dll = sys.argv[1]
report = Path(sys.argv[2]) / "synthetic-command-evidence.json"
trust = Path("fixtures/synthetic-command-trust-v1.json")
requests = Path("fixtures/synthetic-command-requests-v1.json")
command = ["dotnet", dll, "synthetic-command-evidence-review"]

def run(trust_path=trust, request_path=requests, expected=0, env=None):
    result = subprocess.run([*command, str(trust_path), str(request_path)], capture_output=True, env=env, check=False)
    assert result.returncode == expected, (result.returncode, result.stderr.decode(errors="replace"))
    if expected:
        assert not result.stdout, result
        assert result.stderr == b"Synthetic command evidence review failed: invalid fixture or unavailable output.\n"
    else:
        assert not result.stderr and result.stdout.endswith(b"\n"), result
    return result.stdout

raw = run()
assert raw == run(env={**os.environ, "TZ": "America/New_York"})
evidence = json.loads(raw)
report.write_bytes(raw)
assert evidence["kind"] == "syntheticCommandEvidenceReview" and evidence["simulatedOnly"]
assert evidence["actualCommandsSent"] == 0 and evidence["trustedFixtureIsAuthoredNotAuthenticated"]
assert not any(evidence[k] for k in ("actualAuthenticationChecked", "externalEffectsMade",
                                     "durableReceiptStoreVerified", "operationalBridgeConfigured",
                                     "executionAndRiskAuthority"))

X = "requestUnavailable"
L = "acknowledgmentNotObserved"
R = "receiptObserved"
oracle = {
    "lost-ack-and-immutable-identity": ([X, X, L, X, R, X, X, X, X, X, R, R, R, X, X, X, X, X, X],
                                        (4, 9, "drainRequested", 2)),
    "untrusted-provenance-and-missing-grant": ([R, X, X, X, X, X, X, X, X, X, R], (4, 8, "pauseRequested", 1)),
    "grant-expiry": ([X, L, R, X, X], (4, 8, "pauseRequested", 1)),
    "confirmation-expiry": ([X, L, R, X, X], (4, 8, "pauseRequested", 1)),
    "grant-revocation": ([X, L, R, X, X], (4, 8, "pauseRequested", 1)),
    "confirmation-revocation": ([X, L, R, X, X], (4, 8, "pauseRequested", 1)),
    "epoch-rollover-no-rebind": ([L, R, X, X, R, R, X, X], (6, 9, "drainRequested", 2)),
    "stale-and-unknown-state-no-effect": ([X, X, X, X], (4, 7, "open", 0)),
    "sticky-requested-states": ([R, X, R, X], (4, 9, "drainRequested", 2)),
}
ordered_fields = ("commandId", "action", "target", "mode", "appliedEpoch", "appliedRevision", "stage")
seen = {}
for c in evidence["cases"]:
    assert set(c) == {"id", "clientProjections", "internalLabState"} and c["id"] not in seen
    ds = c["clientProjections"]
    actual = [x["outcome"] for x in ds]
    state = c["internalLabState"]
    observed = tuple(state[k] for k in ("epoch", "revision", "stage", "appliedCommandCount"))
    assert (actual, observed) == oracle[c["id"]]
    seen[c["id"]] = ds
    for idx, item in enumerate(ds, 1):
        assert set(item) == {"captureId", "outcome", "receipt"} and item["captureId"] == f"capture-{idx:02}"
        if item["outcome"] != R:
            assert item["receipt"] is None
            continue
        result = item["receipt"]["result"]
        assert set(item["receipt"]) == {"result", "receiptSha256"} and tuple(result) == ordered_fields
        assert result["target"] == "paper-lab-a" and result["mode"] == "syntheticPaper"
        material = json.dumps({"domain": "egm-synthetic-command-receipt-v1",
                               "body": {k: result[k] for k in ordered_fields}},
                              separators=(",", ":"), ensure_ascii=True).encode("ascii")
        assert item["receipt"]["receiptSha256"] == sha256(material).hexdigest()
assert set(seen) == set(oracle)

a = seen["lost-ack-and-immutable-identity"]
assert a[4]["receipt"] == a[11]["receipt"] == a[12]["receipt"]
assert a[4]["receipt"]["result"] == {"commandId": "pause-original", "action": "pause", "target": "paper-lab-a",
                                     "mode": "syntheticPaper", "appliedEpoch": 4, "appliedRevision": 8,
                                     "stage": "pauseRequested"}
assert a[10]["receipt"]["result"]["commandId"] == "valid-drain"
assert a[10]["receipt"]["result"]["appliedRevision"] == 9
assert seen["untrusted-provenance-and-missing-grant"][0]["receipt"] ==        seen["untrusted-provenance-and-missing-grant"][10]["receipt"]
rollover = seen["epoch-rollover-no-rebind"]
assert rollover[1]["receipt"]["result"]["appliedEpoch"] == 4
assert rollover[4]["receipt"] == rollover[5]["receipt"]
assert rollover[4]["receipt"]["result"]["appliedEpoch"] == 5

# The hard pin is independent of the request body. These identities of the *authored*
# authentic-provenance and role/grant/approval assertions are never reported as client facts.
expected_pin = "317b11a8e0e8a1340268e1be4ed44578f44f7cff9751f8b3a43535615a044b1a"
assert sha256(trust.read_bytes()).hexdigest() == expected_pin
for redacted in (b'alice', b'bob', b'reader', b'approval-', b'operator-confirm', b'fromTick', b'boundActor'):
    assert redacted not in raw
body = json.loads(requests.read_bytes())

with tempfile.TemporaryDirectory() as temp:
    req = Path(temp) / "requests.json"
    alt_trust = Path(temp) / "trust.json"

    def evaluate(edit, expected=0):
        modified = copy.deepcopy(body)
        edit(modified)
        req.write_text(json.dumps(modified), encoding="utf-8")
        return run(request_path=req, expected=expected)

    # Generic denial is byte-identical if a current unauthorized caller guesses a known
    # command ID or an absent ID. A claim about the caller's origin never changes trust.
    assert evaluate(lambda d: d["cases"][1]["attempts"][2]["intent"].update(commandId="never-seen-id")) == raw
    assert evaluate(lambda d: d["cases"][1]["attempts"][5].update(claimedProvenance="verified-operator-claim")) == raw
    assert evaluate(lambda d: d["cases"][0]["attempts"][12].update(claimedProvenance="not-operator")) == raw

    # Same reason text or ID doesn't imply the exact approved request. Move one approved
    # field at a time on the only eligible initial attempt; no subsequent stale/replayed
    # row can be mistaken for that original application.
    initial = seen["lost-ack-and-immutable-identity"][2]
    assert initial["receipt"] is None and initial["outcome"] == L
    for key, value in (("actor", "bob"), ("capability", "stateRead"), ("mode", "unknown"),
                       ("target", "other"), ("expectedEpoch", 5), ("expectedRevision", 6),
                       ("action", "drain"), ("reasonCode", "scheduledMaintenance")):
        r = json.loads(evaluate(lambda d: d["cases"][0]["attempts"][2]["intent"].update({key: value})))
        assert r["cases"][0]["clientProjections"][2]["outcome"] == X
        assert r["cases"][0]["clientProjections"][2]["receipt"] is None
    assert evaluate(lambda d: d["cases"][2]["attempts"][-1]["intent"].update(commandId="arbitrary-missing")) == raw

    # Missing/reordered capture membership and malformed or extra request fields are fatal,
    # including a malformed last row after all otherwise valid simulated transitions.
    evaluate(lambda d: d["cases"][0]["attempts"].pop(1), 1)
    evaluate(lambda d: d["cases"].reverse(), 1)
    evaluate(lambda d: d["cases"][0]["attempts"].reverse(), 1)
    evaluate(lambda d: d["cases"][-1]["attempts"][-1]["intent"].update(secret_like_field="do-not-echo"), 1)
    evaluate(lambda d: d["cases"][-1]["attempts"][-1]["intent"].update(expectedRevision=-1), 1)
    evaluate(lambda d: d["cases"][-1]["attempts"][-1]["intent"].update(action={"type": "pause"}), 1)
    evaluate(lambda d: d["cases"][-1]["attempts"][-1].update(trusted=True), 1)
    req.write_bytes(requests.read_bytes().replace(b'"captureId": "capture-01"',
                                                  b'"captureId": "capture-01", "captureId": "capture-01"', 1))
    run(request_path=req, expected=1)

    # Untouched exact bytes work under a different filename. In contrast a structural
    # equivalent repack, or changed independently trusted role/source, bypasses nothing.
    alt_trust.write_bytes(trust.read_bytes())
    assert run(trust_path=alt_trust) == raw
    alt_trust.write_bytes(trust.read_bytes() + b"\n")
    run(trust_path=alt_trust, expected=1)
    trusted = json.loads(trust.read_bytes())
    trusted["cases"][1]["captures"][1].update(provenance="boundPrincipal", boundActor="alice")
    alt_trust.write_text(json.dumps(trusted), encoding="utf-8")
    run(trust_path=alt_trust, expected=1)
    run(trust_path=requests, expected=1)

usage = subprocess.run(command, capture_output=True, check=False)
assert usage.returncode == 2 and b"Usage:" in usage.stderr and not usage.stdout
print(f"PASS: synthetic command evidence {len(seen)} cases, {sum(map(len, seen.values()))} "
      "client projections, exact digest/no disclosure/replay/epoch/expiry/revocation, not real authentication.")
