"""Acceptance checks for reproducing a saved paper ledger from its source inputs."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import re
import subprocess
import sys


QUOTE_AUDIT = "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755"
PAPER_AUDIT = "6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b"
LEDGER_BYTE_LIMIT = 8 * 1024 * 1024


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def require_failure(result, name, *markers):
    check(result.returncode == 1 and not result.stdout and result.stderr,
          f"{name}: expected exit 1 with diagnostic and no stdout, got {result.returncode}: {result.stderr!r}")
    for marker in markers:
        check(marker in result.stderr.decode().lower(), f"{name}: missing diagnostic {marker!r}: {result.stderr!r}")


class Replay:
    def __init__(self, dll, directory):
        project = Path(__file__).resolve().parents[1]
        self.dll = dll
        self.directory = directory
        self.quotes = project / "fixtures/synthetic-quotes.jsonl"
        self.scenario = project / "fixtures/synthetic-paper-scenario.json"
        self.scenario_payload = json.loads(self.scenario.read_text(encoding="utf-8"))

    def run(self, *args, timezone="UTC", cwd=None):
        return subprocess.run(["dotnet", str(self.dll), *map(str, args)], capture_output=True,
                              env=dict(os.environ, TZ=timezone, LANG="C"), cwd=cwd)

    def paper(self, quotes=None, scenario=None, age=250):
        return self.run("paper", quotes or self.quotes, "--scenario", scenario or self.scenario,
                        "--max-quote-age-ms", age)

    def write(self, name, content):
        path = self.directory / name
        path.write_bytes(content)
        return path

    def verify_path(self, ledger, quotes=None, scenario=None, *, age=250, timezone="UTC"):
        return self.run("verify-ledger", quotes or self.quotes, "--scenario", scenario or self.scenario,
                        "--ledger", ledger, "--max-quote-age-ms", age, timezone=timezone)

    def verify(self, name, ledger, **kwargs):
        return self.verify_path(self.write(f"{name}.jsonl", ledger), **kwargs)

    def success(self, name, ledger, **kwargs):
        result = self.verify(name, ledger, **kwargs)
        expected = dict(schemaVersion=1, kind="ledgerVerified", ledgerSha256=digest(ledger), byteCount=len(ledger))
        canonical = json.dumps(expected, separators=(",", ":")).encode() + b"\n"
        check(result.returncode == 0 and not result.stderr and result.stdout == canonical,
              f"{name}: expected a single canonical receipt: {result.returncode}, {result.stdout!r}, {result.stderr!r}")
        return result.stdout

    def different(self, name, expected, actual, **kwargs):
        check(expected != actual, f"{name}: test did not mutate bytes")
        common = min(len(expected), len(actual))
        offset = next((i for i in range(common) if expected[i] != actual[i]), common)
        line = expected[:offset].count(b"\n") + 1
        result = self.verify(name, actual, **kwargs)
        require_failure(result, name, "ledgermismatch")
        diagnostic = result.stderr.decode().lower()
        check(re.search(rf"\bbyte {offset + 1}\b", diagnostic) and re.search(rf"\bline {line}\b", diagnostic),
              f"{name}: wrong first differing byte or line: {result.stderr!r}")


def normal_and_altered(replay):
    result = replay.paper()
    check(result.returncode == 0 and not result.stderr and digest(result.stdout) == PAPER_AUDIT,
          f"Published paper audit changed: {result.stderr!r}")
    original = result.stdout
    receipt = replay.success("verified-original", original)
    check(replay.success("verified-eastern", original, timezone="America/New_York") == receipt,
          "Verification receipt depends on timezone")
    original_rows = original.splitlines(keepends=True)
    first_row = json.loads(original_rows[0])
    reordered_fields = json.dumps(dict(reversed(list(first_row.items()))), separators=(",", ":")).encode() + b"\n"
    substituted = original.replace(b'"price":100.03', b'"price":100.04', 1)
    ledger_path = replay.write("substituted-but-consistent.jsonl", substituted)
    cash = replay.run("cash-report", ledger_path)
    check(cash.returncode == 0 and json.loads(cash.stdout)["grossBuyCost"] == "300.13",
          "The edited price did not produce an internally consistent cash report")

    for name, raw in (
        ("altered-positive-price", substituted),
        ("valid-but-reordered-rows", b"".join([original_rows[1], original_rows[0], *original_rows[2:]])),
        ("reordered-json-fields", reordered_fields + b"".join(original_rows[1:])),
        ("added-insignificant-space", original.replace(b'{"schemaVersion":1', b'{ "schemaVersion":1', 1)),
        ("crlf", original.replace(b"\n", b"\r\n")),
        ("utf8-bom", b"\xef\xbb\xbf" + original),
        ("missing-final-lf", original[:-1]),
        ("missing-completion", b"".join(original_rows[:-1])),
        ("trailing-blank-line", original + b"\n"),
        ("trailing-valid-row", original + original_rows[0]),
        ("trailing-invalid-byte", original + b"\xff"),
        ("empty", b""),
    ):
        replay.different(name, original, raw)
    print("PASS: stable byte receipt; exact mismatch locations for altered, missing and trailing bytes")
    return original, receipt


def different_sources_and_limits(replay, original):
    changed = dict(replay.scenario_payload)
    changed["actions"] = [dict(replay.scenario_payload["actions"][0], units=6)]
    scenario = replay.write("changed-scenario.json", json.dumps(changed).encode())
    alternative = replay.paper(scenario=scenario)
    check(alternative.returncode == 0 and alternative.stdout != original, "Altered scenario did not produce an alternative")
    replay.different("wrong-scenario", alternative.stdout, original, scenario=scenario)
    replay.success("right-alternative", alternative.stdout, scenario=scenario)

    different_age = replay.paper(age=1)
    check(different_age.returncode == 0 and different_age.stdout != original, "Altered age did not change the replay")
    replay.different("wrong-age", different_age.stdout, original, age=1)

    same_decisions = replay.paper(age=251)
    check(same_decisions.returncode == 0 and same_decisions.stdout != original and
          same_decisions.stdout.splitlines()[:-1] == original.splitlines()[:-1],
          "The near age change must affect only the completion row")
    replay.different("wrong-age-with-same-decisions", same_decisions.stdout, original, age=251)

    candidate = replay.write("other-quote-bytes.jsonl", replay.quotes.read_bytes() + b"\n")
    require_failure(replay.verify("digest-mismatch", original, quotes=candidate), "digest mismatch", "quotesha256")
    # Equivalent quote JSON is still a different source. Re-pin the scenario
    # without changing its actions so the verifier reaches comparison.
    reformatted_bytes = replay.quotes.read_bytes().replace(b"\n", b" \n", 1)
    reformatted = replay.write("equivalent-quotes.jsonl", reformatted_bytes)
    quote_pin = digest(reformatted_bytes)
    repinned = replay.write("equivalent-scenario.json", json.dumps(
        dict(replay.scenario_payload, quoteSha256=quote_pin)).encode())
    new_ledger = replay.paper(quotes=reformatted, scenario=repinned)
    check(new_ledger.returncode == 0 and not new_ledger.stderr, "Equivalent source did not replay")
    new_rows = new_ledger.stdout.splitlines()
    check(new_rows[:-1] == original.splitlines()[:-1] and
          json.loads(new_rows[-1]) == dict(json.loads(original.splitlines()[-1]), quoteSha256=quote_pin),
          "Only the completion row's quote pin should change")
    replay.different("wrong-quote-pin-with-same-actions", new_ledger.stdout, original,
                     quotes=reformatted, scenario=repinned)
    replay.success("right-quote-pin-with-same-actions", new_ledger.stdout,
                   quotes=reformatted, scenario=repinned)

    older = replay.write("unsupported-scenario.json", json.dumps(dict(changed, schemaVersion=2)).encode())
    require_failure(replay.verify("scenario-error", original, scenario=older), "scenario error", "schemaversion")
    surrogate = dict(changed, actions=[dict(changed["actions"][0], id="\ud800")])
    surrogate_path = replay.write("escaped-lone-surrogate.json", json.dumps(surrogate).encode())
    require_failure(replay.verify("invalid-scenario-unicode", original, scenario=surrogate_path),
                    "lone surrogate in scenario ID", "verification failed")
    require_failure(replay.verify_path(replay.directory / "absent.jsonl"), "missing ledger")
    padded = original + b" " * (LEDGER_BYTE_LIMIT + 1 - len(original))
    replay.different("at-limit-but-noncanonical", original, padded[:-1])
    require_failure(replay.verify("over-limit", padded), "ledger byte cap", "ledgerbytelimit")
    print("PASS: original quote digest, scenario and age are all required; ledger byte cap enforced")


def incomplete_reproduction(replay):
    first = replay.scenario_payload["actions"][0]
    conflicting = dict(replay.scenario_payload, actions=[first, dict(first, line=3, units=2)])
    scenario = replay.write("conflicted.json", json.dumps(conflicting).encode())
    failed = replay.paper(scenario=scenario)
    require_failure_no_receipt(failed, "paper must terminate on conflict", "conflictingid")
    require_failure(replay.verify("conflict-even-with-identical-prefix", failed.stdout, scenario=scenario),
                    "conflicting scenario", "conflictingid")

    quote_rows = replay.quotes.read_bytes().splitlines(keepends=True)
    quote_rows[3] = b"{\n"
    quote_bytes = b"".join(quote_rows)
    broken_quotes = replay.write("corrupted-quotes.jsonl", quote_bytes)
    broken = dict(replay.scenario_payload, quoteSha256=digest(quote_bytes), actions=[first])
    broken_scenario = replay.write("repinned-early-action.json", json.dumps(broken).encode())
    partial = replay.paper(quotes=broken_quotes, scenario=broken_scenario)
    require_failure_no_receipt(partial, "paper must terminate on malformed quote", "line 4")
    result = replay.verify("malformed-source-even-with-identical-prefix", partial.stdout,
                           quotes=broken_quotes, scenario=broken_scenario)
    require_failure(result, "invalid quote", "line 4")
    check(b"ledgerMismatch" not in result.stderr, "Expected the source error to take priority over comparison")
    print("PASS: even an exact prefix cannot verify if the original replay did not complete")


def require_failure_no_receipt(result, name, marker):
    check(result.returncode == 1 and result.stdout and marker in result.stderr.decode().lower(),
          f"{name}: expected a failed paper replay with an audit prefix: {result.stderr!r}")
    check(all(json.loads(line)["kind"] != "complete" for line in result.stdout.splitlines()),
          f"{name}: failure emitted a completion record")


def compatibility(replay):
    replay.write("verify-ledger", replay.quotes.read_bytes())
    legacy = replay.run("verify-ledger", "--max-quote-age-ms", 250, cwd=replay.directory)
    check(legacy.returncode == 0 and digest(legacy.stdout) == QUOTE_AUDIT,
          "A legacy quote file named verify-ledger was routed to the wrong mode")
    invalid = replay.run("verify-ledger", "no-quotes", "--scenario", "no-scenario")
    check(invalid.returncode == 2 and not invalid.stdout, "Invalid verify-ledger usage should exit 2")
    print("PASS: CLI routing preserves a legacy quote file named verify-ledger")


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 tests/verify_ledger.py <release-dll>")
    dll = Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory(prefix="egm-ledger-verify-") as temporary:
        replay = Replay(dll, Path(temporary))
        original, receipt = normal_and_altered(replay)
        different_sources_and_limits(replay, original)
        incomplete_reproduction(replay)
        compatibility(replay)
        print(f"Reference ledger verification receipt SHA-256: {digest(receipt)}")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        raise SystemExit(f"FAIL: {error}") from error
