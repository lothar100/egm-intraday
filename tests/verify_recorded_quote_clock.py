"""Offline integration test: real audit -> independently pinned files -> native window plan."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def digest(content):
    return sha256(content).hexdigest()


def call(exe, *args, tz="UTC", ok=True):
    result = subprocess.run(("dotnet", exe, *map(str, args)), capture_output=True, timeout=15,
                            env=dict(os.environ, TZ=tz))
    if ok:
        assert result.returncode == 0 and not result.stderr, result
    else:
        assert result.returncode != 0 and not result.stdout, result
    return result.stdout


replay, preview, trace = map(Path, sys.argv[1:4])
with TemporaryDirectory() as directory:
    root = Path(directory)
    tape, receipt, clock = (root / filename for filename in ("quotes", "receipt", "clock"))
    times = ("00.7500001", "01.7500000", "02.7499999", "04.0000001", "04.0000002", "04.0000000", "03.9999999", "04.0000000", "04.0000000", "04.0000001", "04.0000001")
    received = ("01", "02", "03", "04", "04", "04", "04", "04", "04", "04", "05")
    records = []
    for i, (event, arrival) in enumerate(zip(times, received, strict=True), 1):
        records.append(dict(schemaVersion=1, source="synthetic", instrument="DEMO", sequence={9: 8, 11: 10}.get(i, i),
                            kind="snapshot", eventAtUtc=f"2026-10-27T12:00:{event}Z",
                            receivedAtUtc=f"2026-10-27T12:00:{arrival}Z", bid=2, ask=3,
                            marketStatus="halted" if i == 5 else "open"))
    tape.write_text("".join(json.dumps(record) + "\n" for record in records))
    inputs = (tape, "--max-quote-age-ms", 250)
    receipt.write_bytes(call(replay, "recorded-quote-receipt", *inputs))
    clock_bytes = call(replay, "recorded-quote-clock", *inputs)
    assert clock_bytes == call(replay, "recorded-quote-clock", *inputs, tz="America/New_York")
    clock.write_bytes(clock_bytes)
    rp = receipt.read_bytes()
    verdicts = ["ready", "ready", "staleQuote", "futureQuote", "marketHalted", "ready", "sourceTimeRegression", "ready", "duplicate", "futureQuote", "duplicate"]
    assert [x["result"] for x in json.loads(rp)["rows"]] == verdicts
    parsed = json.loads(clock_bytes)
    assert parsed["receiptSha256"] == digest(rp)
    assert [x["signedAgeTicks"] for x in parsed["rows"]] == [2499999, 2500000, 2500001, -1, -2, 0, 1, 0, 0, -1, 9999999]
    assert [x["line"] for x in parsed["rows"]] == list(range(1, 12))
    assert all(set(r) == {"line", "sequence", "eventAtUtc", "receivedAtUtc", "signedAgeTicks"} for r in parsed["rows"])
    base = (trace, receipt, "--sha256", digest(rp))
    def inspect(command, pin, **kw):
        return call(preview, command, *base, "--clock", clock, "--clock-sha256", pin, **kw)
    plan_cmd = "--native-recorded-quotes-plan"
    plan = json.loads(inspect(plan_cmd, digest(clock_bytes)))
    window = next(w for w in plan["initialWindows"] if w["role"] == "recordedQuotes")
    plot = window["recordedQuotes"]
    assert plot["quoteClock"] == parsed and plot["horizontalAxis"] == "Physical quote record (not elapsed time)"
    assert "Separate provider timestamp not recorded" in window["body"] and "-1 ticks · futureQuote" in window["body"]
    assert window["scrollable"] and plot["rows"][3]["bid"] is None
    def event_at(p, index, seconds, age):
        p["rows"][index].update(eventAtUtc=f"2026-10-27T12:00:{seconds}+00:00", signedAgeTicks=age)

    for edit in (lambda p: event_at(p, 7, "03.9999999", 1),
                 lambda p: event_at(p, 8, "03.9999999", 1),
                 lambda p: event_at(p, 10, "04", 10000000),
                 lambda p: event_at(p, 6, "04.0000001", -1),
                 lambda p: event_at(p, 6, "03.7499999", 2500001),
                 lambda p: event_at(p, 6, "04", 0),
                 lambda p: event_at(p, 1, "01.7499999", 2500001),
                 lambda p: p.update(receiptSha256="0" * 64),
                 lambda p: p["rows"].pop(),
                 lambda p: p["rows"][3].update(signedAgeTicks=1),
                 lambda p: p["rows"].reverse()):
        invalid = json.loads(clock_bytes)
        edit(invalid)
        wire = json.dumps(invalid, separators=(",", ":")).encode() + b"\n"
        clock.write_bytes(wire)
        inspect(plan_cmd, digest(wire), ok=False)
        result = subprocess.run(("dotnet", preview, "--gtk-recorded-quotes", *map(str, base),
                                 "--clock", str(clock), "--clock-sha256", digest(wire)),
                                capture_output=True, timeout=15)
        assert result.returncode != 0 and b"quote clock" in result.stderr.lower(), result
        if invalid["receiptSha256"] == parsed["receiptSha256"] and len(invalid["rows"]) == len(parsed["rows"]):
            assert b"bind to this receipt" not in result.stderr, result  # semantic, not canonical-byte rejection
    print("PASS: exact replay ages, gate precedence, physical ties, and strict optional quote clock pairing")
