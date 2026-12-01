#!/usr/bin/env python3
"""Focused proof for one read-only synthetic projection, separate from run_offline.sh."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "ops" / "inspect_synthetic_protection_incident.py"
OLD = ROOT / "fixtures" / "synthetic-protected-order-rate-v1" / "roles"
FIXTURE = ROOT / "fixtures" / "synthetic-protection-incident-v1"
ORACLE = ROOT / "tests" / "protection_incident_literal"
MANIFEST = "5ee8cb8b8ae41603e24cf329b616a6b7b092604013918c386cf9c808cf574fc3"
MUTATIONS = "30aab62848de5d1153668a316a5e1e1e4a2e079df42eda5b7648a9731e78a8cb"
SPLICES = "976cab604132bc03a0d6263e043acb95fd28997df8f3f8a9e751d4cebe79fe82"
REFUSAL = b"Invalid sealed synthetic protection incident evidence.\n"
PINNED = {
    "early.jsonl": "9659560349e9282854e9ce39bd0bc0e5234192a1b772dd421275dc99372d752e",
    "delayed.jsonl": "4e9e27656f86b9d28c2b11e01af8099da04175fef8879244f1b4122a7bff9187",
    "facts.tsv": "a726765ba922415c69549da495d9bda544e4e7b3428dd59fe139c15a122ff28d",
    "views.tsv": "b07bf25b0418cb11638600584cc61cdb34d5d3214ec2479353e10acddf7af391",
    "native.tsv": "7403bc9ac958474f2e655958f26f3fd272f2d750c23dfd0425d581a5070f2541",
    "equal.tsv": "13a959847f7434ed6522736f11142cc4c29aa8cfd1f378cd8f4c3a30c1171b61",
    "refuse.stderr": "8a975742d89e6a917896d894be542a361de08a1d0e9060d5972411d90d8a633b",
}
PHASES = ("early", "delayed")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path, pin):
    data = path.read_bytes()
    assert sha(data) == pin, path
    return data


def pack(obj):
    return (json.dumps(obj, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def lines(data):
    ls = data.splitlines(keepends=True)
    assert ls and all(l.endswith(b"\n") for l in ls)
    return ls


def tsv(rows):
    return "".join("\t".join(map(str, row)) + "\n" for row in rows).encode("ascii")


def load_roles():
    roles = {}
    for row in read(FIXTURE / "manifest.tsv", MANIFEST).decode("ascii").splitlines():
        name, size, digest = row.split("\t")
        local = name.removeprefix("protected/")
        if name.startswith("protected/"):
            local = local.replace("plans/", "plan/", 1)
            file = OLD / (("contract" if local == "policy" else local) + ".wire")
        else:
            file = FIXTURE / "roles" / (name + ".wire")
        raw = read(file, digest)
        assert len(raw) == int(size) and name not in roles
        roles[name] = (str(file), digest, raw)
    assert len(roles) == 12
    return roles


def phase_inputs(arm, roles):
    names = ("protected/policy", "protected/scope", "protected/quotes", f"protected/operations/{arm}",
             f"protected/plans/{arm}", f"captures/{arm}", "incident/obligation", f"incident/plans/{arm}")
    return [v for name in names for v in roles[name][:2]]


def observed(argv, expected_rc, dest, name):
    p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    for ext, buf in (("stdout", p.stdout), ("stderr", p.stderr), ("status", f"{p.returncode}\n".encode("ascii"))):
        assert len(buf) < 8192
        (dest / f"{name}.{ext}").write_bytes(buf)
    assert p.returncode == expected_rc, (name, p.returncode, p.stdout, p.stderr)
    assert p.stderr == (REFUSAL if expected_rc else b""), (name, p.stderr)
    if expected_rc:
        assert p.stdout == b"", name
    return p.stdout


def inner(args):
    # Test only: outer pins here genuinely bind the mutated raw members, so the
    # refusal must occur inside the same semantic verifier as the public CLI.
    spec = importlib.util.spec_from_file_location("_candidate_under_test", MODULE)
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    try:
        raw = [Path(file).read_bytes() for file in args[::2]]
        pins = tuple(args[1::2])
        assert [sha(x) for x in raw] == list(pins)
        output = reader.verify(raw, pins, 3)
    except reader.Refusal:
        sys.stderr.buffer.write(reader.REFUSAL)
        return 1
    sys.stdout.buffer.write(output)
    return 0


def expected_facts(arm, v):
    q, book = v["cut"], v["bookAtCut"]
    w = book["workingOrder"]
    formatted_book = "?" if book["state"] == "unknown" else f'{book["heldUnits"]}:' + (
        "-" if w is None else f'{w["id"]}/{w["side"]}/{w["leaves"]}')
    read_at, inc, alert = v["designatedReadAtCut"], v["incident"], v["attentionCandidate"]
    cover = "-" if inc is None else "~" if inc["eligibleWorkingUnits"] is None else inc["eligibleWorkingUnits"]
    remains = "-" if inc is None else "~" if inc["remainingObligationUnits"] is None else inc["remainingObligationUnits"]
    return [arm, q["physicalLine"], q["receiptOffsetTicks"], formatted_book,
            "-" if read_at is None else read_at["requestId"], "-" if inc is None else inc["state"], cover, remains,
            "yes" if alert is not None and alert["newAtThisCut"] else "no",
            "-" if inc is None or inc["closure"] is None else inc["closure"]["nativeFillId"]]


def positives(cli, roles, dst, old_expected):
    fingerprints, chronology = [], []
    traces = [["arm", "nativeIndex", "kind", "physicalLine", "id", "rawLfBytes", "rawLfSha256"]]
    actuals = {}
    for arm in PHASES:
        golden = lines(old_expected[arm + ".jsonl"])
        assert len(golden) == 23
        argv = phase_inputs(arm, roles)
        seen = []
        for n in range(1, 24):
            actual = observed([*cli, str(n), *argv], 0, dst, f"{arm}-{n:02d}")
            assert actual == golden[n - 1], (arm, n, actual, golden[n - 1])
            seen.append(actual)
            state = json.loads(actual)
            assert "phase" not in state and b"Sha256" not in actual
            assert b'"closure":{' not in actual if n < 20 else b'"nativeFillId":"FS3"' in actual
            fingerprints.append((arm, n, len(actual), sha(actual)))
            chronology.append(expected_facts(arm, state))
        actuals[arm] = seen
        document = json.loads(roles[f"captures/{arm}"][2])
        for raw in lines(document["nativeWire"].encode("ascii")):
            row = json.loads(raw)
            traces.append([arm, row["index"], row["kind"], row.get("line", "-"), row.get("id", "-"), len(raw), sha(raw)])

    assert tsv(fingerprints) == old_expected["views.tsv"]
    assert tsv([old_expected["facts.tsv"].splitlines()[0].decode("ascii").split("\t"), *chronology]) == old_expected["facts.tsv"]
    assert tsv(traces) == old_expected["native.tsv"]
    pairs = [["cut", "earlyDelayedExactEqual", "bytesWhenEqual", "sha256WhenEqual"]]
    for i, (a, b) in enumerate(zip(actuals["early"], actuals["delayed"], strict=True), 1):
        eq = a == b
        assert eq == (i <= 6)
        pairs.append((i, str(eq).lower(), len(a) if eq else "-", sha(a) if eq else "-"))
    assert tsv(pairs) == old_expected["equal.tsv"]


def negatives(cli, roles, dest):
    manifest = read(ORACLE / "negative.tsv", MUTATIONS).decode("ascii").splitlines()[1:]
    patch = [json.loads(row) for row in lines(read(ORACLE / "negative-splices.jsonl", SPLICES))]
    assert len(manifest) == len(patch) == 11
    malformed = [("before", "0"), ("beyond", "24"), ("padding", "01"), ("sign", "+10"), ("space", " 10"),
                 ("end-space", "10 "), ("fraction", "10.0"), ("linefeed", "10\n")]
    base_argv = phase_inputs("early", roles)
    for label, token in malformed:
        observed([*cli, token, *base_argv], 1, dest, "selector-" + label)
    for line, splice in zip(manifest, patch, strict=True):
        name, phase, role, size, digest, plan_size, plan_pin = line.split("\t")
        assert splice["name"] == name
        actual_role = roles[splice["baseRole"]][2]
        if "fullReplacementRole" in splice:
            mutated = roles[splice["fullReplacementRole"]][2]
        else:
            start, amount = splice["prefixBytes"], splice["removeBytes"]
            assert sha(actual_role[start:start + amount]) == splice["removeSha256"]
            mutated = actual_role[:start] + splice["insertAscii"].encode("ascii") + actual_role[start + amount:]
        plan = splice["exactPlan"].encode("ascii")
        assert (len(mutated), sha(mutated), len(plan), sha(plan)) == (int(size), digest, int(plan_size), plan_pin)
        assert mutated != actual_role
        bundle = dest / name
        bundle.mkdir()
        path, new_plan = bundle / "rebound-role.wire", bundle / "rebound-plan.wire"
        path.write_bytes(mutated)
        new_plan.write_bytes(plan)
        args = phase_inputs(phase, roles)
        arg = 10 if role == "capture" else 12
        args[arg:arg + 2] = (str(path), digest)
        args[-2:] = (str(new_plan), plan_pin)
        observed([*cli, "3", *args], 1, dest, "outer-" + name)
        observed([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--inner-witness", *args],
                 1, dest, "inner-" + name)

    path = dest / "copy-of-capture.wire"
    path.write_bytes(roles["captures/early"][2])
    good = base_argv.copy(); good[10] = str(path)
    copied = observed([*cli, "6", *good], 0, dest, "separate-regular-copy")
    assert copied == (dest / "early-06.stdout").read_bytes()
    symbolic, doubled, fifo = (dest / name for name in ("capture-symlink", "capture-hardlink", "capture-fifo"))
    symbolic.symlink_to(path)
    os.link(path, doubled)
    os.mkfifo(fifo, 0o600)
    for bad in (symbolic, doubled, fifo):
        argv = base_argv.copy(); argv[10] = str(bad)
        observed([*cli, "6", *argv], 1, dest, bad.name)
    return len(manifest), len(malformed)


def main():
    assert len(sys.argv) == 2
    out = Path(sys.argv[1]).resolve()
    out.mkdir()
    roles = load_roles()
    known = {n: read(ORACLE / n, pin) for n, pin in PINNED.items()}
    assert known["refuse.stderr"] == REFUSAL and len(REFUSAL) == 55
    cli = [sys.executable, "-I", "-B", str(MODULE)]
    positives(cli, roles, out, known)
    inner_count, selectors = negatives(cli, roles, out)
    summary = dict(focusedOnly=True, syntheticOnly=True, exactViews=46, sharedPrefixViews=6, historicalTraces=2,
        coherentInnerRefusals=inner_count, reboundOuterRefusals=inner_count, selectorRefusals=selectors,
        descriptorRefusals=3, detachedOracle=True, actuallySentAlerts=0, manifestSha256=MANIFEST)
    sys.stdout.buffer.write(pack(summary))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--inner-witness":
        sys.exit(inner(sys.argv[2:]))
    main()
