"""Black-box quote decisions and malformed input for the original frozen replay."""

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

dll, evidence = map(Path, sys.argv[1:])
fixture = Path("fixtures/synthetic-quotes.jsonl")
input_bytes = fixture.read_bytes()
lines = input_bytes.decode().splitlines()

expected = [
    "snapshotRequired",      # 01: update before the initial snapshot
    "ready",                 # 02: valid initial snapshot
    "ready",                 # 03: valid next update
    "duplicate",             # 04: same sequence and quote, later receipt
    "sequenceConflict",      # 05: same sequence, changed bid
    "snapshotRequired",      # 06: update cannot repair the conflict
    "ready",                 # 07: newer valid snapshot repairs the conflict
    "sequenceGap",           # 08: missing sequence
    "outOfOrder",            # 09: delayed lower sequence
    "snapshotRequired",      # 10: update cannot repair the gap
    "marketHalted",          # 11: halted snapshot cannot repair the gap
    "snapshotRequired",      # 12: valid update still needs a snapshot
    "ready",                 # 13: valid snapshot repairs the gap
    "staleQuote",            # 14: received beyond the allowed age
    "invalidPrices",        # 15: bid is above ask
    "marketStatusUnknown",  # 16: status is unknown
    "staleQuote",            # 17: one millisecond above the age limit
    "ready",                 # 18: exactly at the age limit
    "ready",                 # 19: valid update at the same receive instant
    "sourceTimeRegression", # 20: source time moves backward within the age limit
    "futureQuote",           # 21: source time follows receive time
    "marketClosed",          # 22: session is closed
    "ready",                 # 23: valid update after market reopens
]

def check(condition, detail):
    if not condition:
        raise SystemExit(detail)

def quote_values(quote, line, label):
    check(isinstance(quote, dict), f"Line {line}: {label} quote must be an object")
    normalized = dict(quote)
    for key in ("eventAtUtc", "receivedAtUtc"):
        if key in normalized:
            try:
                normalized[key] = datetime.fromisoformat(normalized[key])
            except (ValueError, TypeError):
                raise SystemExit(f"Line {line}, {label} quote.{key}: invalid timestamp {quote[key]!r}")
    return normalized

def replay(path, age=250):
    return subprocess.run(
        ["dotnet", str(dll), str(path), "--max-quote-age-ms", str(age)], capture_output=True
    )

audit = (evidence / "utc.jsonl").read_bytes()
check(audit == (evidence / "new-york.jsonl").read_bytes(), "Audits differ between timezones")
audit_lines = audit.splitlines()
check(len(audit_lines) == len(lines) == len(expected), "Expected 23 fixture and audit rows")
for i, (output, source, result) in enumerate(zip(audit_lines, lines, expected), 1):
    try:
        row = json.loads(output)
    except (ValueError, UnicodeError) as error:
        raise SystemExit(f"Line {i}: invalid audit JSON: {error}")
    check(isinstance(row, dict), f"Line {i}: audit row must be an object")
    required = {"line", "schemaVersion", "maxQuoteAgeMs", "result", "entryDataReady", "quote"}
    missing = required - row.keys()
    check(not missing, f"Line {i}: missing audit fields: {', '.join(sorted(missing))}")
    check(row["line"] == i, f"Line {i}: unexpected audit line number {row['line']}")
    check(row["schemaVersion"] == 1 and row["maxQuoteAgeMs"] == 250, f"Line {i}: audit metadata differs")
    check(row["result"] == result, f"Line {i}: expected {result}, got {row['result']}")
    check(row["entryDataReady"] is (result == "ready"), f"Line {i}: readiness flag differs")
    actual_quote = quote_values(row["quote"], i, "echoed")
    expected_quote = quote_values(json.loads(source), i, "fixture")
    absent = object()
    for key in sorted(actual_quote.keys() | expected_quote.keys()):
        wanted = expected_quote.get(key, absent)
        observed = actual_quote.get(key, absent)
        wanted_text = "<absent>" if wanted is absent else repr(wanted)
        observed_text = "<absent>" if observed is absent else repr(observed)
        check(wanted == observed and isinstance(wanted, bool) == isinstance(observed, bool),
              f"Line {i}, quote.{key}: expected {wanted_text}, got {observed_text}")

# Each nonempty case uses fixture line 2 as its valid prefix and changes line 3.
valid, candidate = lines[1], json.loads(lines[2])
without_status = {k: v for k, v in candidate.items() if k != "marketStatus"}
cases = [
    ("empty", None, "Expected at least one quote"),
    ("missing-status", json.dumps(without_status), "marketStatus"),
    ("null-source", json.dumps(dict(candidate, source=None)), "doesn't allow null values"),
    ("unsupported-version", json.dumps(dict(candidate, schemaVersion=2)), "Expected schemaVersion 1"),
    ("numeric-status", json.dumps(dict(candidate, marketStatus=1)), "Path: $.marketStatus"),
    ("implicit-timezone", json.dumps(dict(candidate, eventAtUtc="2026-01-05T14:30:00")), "explicit UTC offset"),
    ("mixed-instrument", json.dumps(dict(candidate, instrument="OTHER")), "Use one source and instrument"),
    ("receive-regression", lines[0], "receivedAtUtc regressed"),
    ("duplicate-property", lines[2][:-1] + ',"bid":200}', "duplicate"),
]
prefix_file = evidence / "valid-prefix.jsonl"
prefix_file.write_text(valid + "\n", encoding="utf-8")
prefix = replay(prefix_file)
check(prefix.returncode == 0 and len(prefix.stdout.splitlines()) == 1, "Valid prefix failed")
for name, broken, diagnostic in cases:
    path = evidence / f"{name}.jsonl"
    path.write_text("" if broken is None else f"{valid}\n{broken}\n", encoding="utf-8")
    run = replay(path)
    error = run.stderr.decode()
    check(run.returncode == 1 and diagnostic.lower() in error.lower(), f"{name}: {error}")
    if broken is not None:
        check(error.startswith("Replay failed at line 2:"), f"{name}: wrong line: {error}")
    check(run.stdout == (b"" if broken is None else prefix.stdout), f"{name}: unexpected audit prefix")

bad_age = replay(fixture, age=0)
check(bad_age.returncode == 2 and not bad_age.stdout, "Zero quote age should exit 2 without audit rows")
short = evidence / "short-fixture.jsonl"
short.write_bytes(b"".join(input_bytes.splitlines(keepends=True)[:-1]))
short_run = replay(short)
check(short_run.returncode == 0 and short_run.stdout.splitlines() == audit_lines[:-1],
      "A valid short fixture should produce the expected 22-row prefix")
check(sha256(short.read_bytes()).digest() != sha256(input_bytes).digest(), "Short fixture digest did not change")
print("PASS: 23 matching rows, nine rejected inputs, invalid age rejected, valid truncation detected")
