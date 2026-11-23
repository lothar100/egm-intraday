"""Recover a bounded synthetic risk report across distinct CLI processes; never infer missing state."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
FROZEN = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
KEYS = ("schemaVersion kind quoteSha256 scenarioSha256 maxQuoteAgeMs maxPotentialUnits actionCount "
        "retainedActionCount retainedByteCount retainedSha256 reportSha256").split()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def expect(condition, detail):
    if not condition:
        raise AssertionError(detail)


def verify(dll, root):
    q, s, p, prefix, receipt = [root / x for x in ("quotes", "scenario", "policy", "prefix", "receipt")]
    frozen_q = (FIXTURES / "synthetic-quotes.jsonl").read_bytes()
    frozen_s = (FIXTURES / "synthetic-risk-scenario.json").read_bytes()
    base_policy = json.loads((FIXTURES / "synthetic-risk-policy.json").read_bytes())
    q.write_bytes(frozen_q)
    s.write_bytes(frozen_s)

    def pin(cap=4):
        p.write_text(json.dumps(dict(base_policy, quoteSha256=sha(q.read_bytes()),
                                     scenarioSha256=sha(s.read_bytes()), maxPotentialUnits=cap)))

    def call(mode, age=250, zone="UTC"):
        args = ["dotnet", dll, mode, q, "--scenario", s, "--policy", p]
        if mode != "risk-rehearsal":
            args += ["--prefix", prefix]
        if mode == "risk-resume":
            args += ["--checkpoint", receipt]
        return subprocess.run([*args, "--max-quote-age-ms", str(age)], capture_output=True,
                              env=dict(os.environ, TZ=zone, LANG="C"))

    def passed(mode, **kwargs):
        result = call(mode, **kwargs)
        expect(result.returncode == 0 and result.stderr == b"", (mode, result))
        return result.stdout

    def failed(mode, reason, code=1, **kwargs):
        result = call(mode, **kwargs)
        expect(result.returncode == code and not result.stdout and reason.encode() in result.stderr, (mode, result))

    def cuts(canonical):
        lines = canonical.splitlines(keepends=True)
        for count in range(len(lines)):
            partial = b"".join(lines[:count])
            prefix.write_bytes(partial)
            checkpoint = passed("risk-checkpoint")
            expect(checkpoint.endswith(b"\n") and checkpoint.count(b"\n") == 1, "Receipt framing")
            actual = json.loads(checkpoint)
            expected = [1, "riskReplayCheckpoint", sha(q.read_bytes()), sha(s.read_bytes()), 250,
                        json.loads(p.read_bytes())["maxPotentialUnits"], len(lines)-1, count, len(partial),
                        sha(partial), sha(canonical)]
            expect(list(actual) == KEYS and list(actual.values()) == expected, ("Receipt fields", count))
            receipt.write_bytes(checkpoint)
            suffix = passed("risk-resume", zone="America/New_York")
            expect(prefix.read_bytes() == partial and receipt.read_bytes() == checkpoint and
                   partial + suffix == canonical, ("Cannot reconstruct frozen report", count))
        return lines

    pin()
    canonical = passed("risk-rehearsal")
    expect(sha(canonical) == FROZEN, "Frozen risk report changed")
    lines = cuts(canonical)  # Every pending-cancel, partial-fill and rejection boundary.
    prefix.write_bytes(lines[0])
    good_receipt = passed("risk-checkpoint")
    receipt.write_bytes(good_receipt)
    for bad in [lines[0][:-1], lines[0].replace(b"riskAction", b"RiskAction"), lines[1],
                lines[0] + b"\n", canonical, canonical + b"trailing"]:
        prefix.write_bytes(bad)
        for mode in ("risk-checkpoint", "risk-resume"):
            failed(mode, "riskPrefixMismatch")
    prefix.write_bytes(b"")
    failed("risk-resume", "riskCheckpointMismatch")
    # A valid alternative receipt for an actual different prefix cannot authorize this one.
    empty_receipt = passed("risk-checkpoint")
    receipt.write_bytes(empty_receipt)
    failed("risk-resume", "riskCheckpointMismatch", age=249)
    pin(5)
    failed("risk-resume", "riskCheckpointMismatch")
    s.write_bytes(frozen_s + b" ")
    pin()
    failed("risk-resume", "riskCheckpointMismatch")
    q.write_bytes(frozen_q.replace(b'"synthetic"', b'"synthetic2"'))
    def scenario(actions=None):
        value = json.loads(frozen_s)
        value["quoteSha256"] = sha(q.read_bytes())
        if actions is not None:
            value["actions"] = actions
        s.write_text(json.dumps(value))
        pin()
    scenario()
    failed("risk-resume", "riskCheckpointMismatch")
    q.write_bytes(frozen_q)
    s.write_bytes(frozen_s)
    pin()
    old = json.loads(empty_receipt)
    for bad in [b"", empty_receipt[:-1], empty_receipt + b"\n", empty_receipt.replace(b"Checkpoint", b"checkpoint"),
                json.dumps(dict(old, reportSha256="a"*64)).encode()+b"\n",
                json.dumps(dict(old, retainedActionCount=1)).encode()+b"\n", b"x"*4096]:
        receipt.write_bytes(bad)
        failed("risk-resume", "riskCheckpointMismatch")
    receipt.write_bytes(b"x"*4097)
    failed("risk-resume", "checkpointByteLimit")
    receipt.write_bytes(empty_receipt)
    for size, marker in [(8*1024*1024, "riskPrefixMismatch"), (8*1024*1024+1, "prefixByteLimit")]:
        prefix.write_bytes(b"x"*size)
        failed("risk-resume", marker)
    prefix.write_bytes(b"")
    receipt.write_bytes(empty_receipt)
    # Hashes can be valid yet the final quote may still be unreadable.
    q.write_bytes(frozen_q + b"{}\n")
    scenario()
    for mode in ("risk-checkpoint", "risk-resume"):
        failed(mode, "line 24")
    q.write_bytes(frozen_q)
    # Redelivery following an accepted submit leaves its reservation and ID history intact.
    a = json.loads(frozen_s)["actions"][1]
    scenario([a, dict(a, line=3)])
    duplicate_report = passed("risk-rehearsal")
    expect(json.loads(duplicate_report.splitlines()[1])["outcome"] == "duplicate", "Bad duplicate control")
    cuts(duplicate_report)
    scenario([])
    cuts(passed("risk-rehearsal"))
    for mode in ("risk-checkpoint", "risk-resume"):
        failed(mode, "Usage:", code=2, age=0)
        (root / mode).write_bytes(frozen_q)
        legacy = subprocess.run(["dotnet", dll, mode, "--max-quote-age-ms", "250"], cwd=root, capture_output=True)
        expect(legacy.returncode == 0 and sha(legacy.stdout) ==
               "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755", "Legacy filename routing")
    print("PASS: 12 reference cuts, duplicate and empty scenarios, freshness/policy/source provenance, "
          "complete prefix and receipt checks, ceilings, late failure, legacy routing")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(tmp))
