"""Black-box checks for schema-v1 single-name quote fields and each consumer's output boundary."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def rows(data):
    return [json.loads(line) for line in data.splitlines()]


def encode(value):
    return json.dumps(value, separators=(",", ":")).encode()


def verify(dll, directory):
    project = Path(__file__).resolve().parents[1]
    sample = rows((project / "fixtures/synthetic-quotes.jsonl").read_bytes())[1:3]
    quotes, scenario, policy, ledger = [directory / n for n in ("quotes", "scenario", "policy", "ledger")]
    actions = [dict(line=1, type="submit", id="C", orderId="B", side="buy", units=1),
               dict(line=2, type="fill", id="F", orderId="B", units=1)]
    args = {"quotes": [quotes], "paper": ["paper", quotes, "--scenario", scenario],
            "risk": ["risk-rehearsal", quotes, "--scenario", scenario, "--policy", policy],
            "verify": ["verify-ledger", quotes, "--scenario", scenario, "--ledger", ledger]}

    def save(events, escaped_open=False):
        raw = b"".join(encode(q) + b"\n" for q in events)
        if escaped_open:
            raw = raw.replace(b'"open"', br'"op\u0065n"')
        quotes.write_bytes(raw)
        qhash = sha256(raw).hexdigest()
        sc = encode(dict(schemaVersion=1, quoteSha256=qhash, actions=actions))
        scenario.write_bytes(sc)
        policy.write_bytes(encode(dict(schemaVersion=1, quoteSha256=qhash,
                                       scenarioSha256=sha256(sc).hexdigest(), maxPotentialUnits=1)))

    def run(mode):
        return subprocess.run(["dotnet", dll, *args[mode], "--max-quote-age-ms", "250"], capture_output=True)

    def success(mode):
        p = run(mode)
        check(p.returncode == 0 and p.stderr == b"", (mode, p.stderr))
        return p.stdout

    save(sample)
    good_quote_rows = success("quotes").splitlines(keepends=True)
    good_ledger = success("paper")
    ledger.write_bytes(good_ledger)
    success("verify")
    good_risk = rows(success("risk"))
    check(good_risk[-1]["heldUnits"] == 1, "Control did not produce the expected simulated fill")

    # Canonical audit is the same; the ledger completion binds the supplied raw bytes instead.
    save([dict(sample[0], kind=" \tSnApShOt\r", marketStatus="OPEN"),
          dict(sample[1], kind="UPDATE", marketStatus="\n open ")])
    check(success("quotes") == b"".join(good_quote_rows), "Accepted spellings changed canonical audit")
    alias_ledger = success("paper")
    check(alias_ledger != good_ledger, "Paper completion did not pin raw quote bytes")
    ledger.write_bytes(alias_ledger)
    check(rows(success("verify"))[0]["ledgerSha256"] == sha256(alias_ledger).hexdigest(), "Wrong receipt")
    check(rows(success("risk"))[-1]["heldUnits"] == 1, "Valid case variants changed admission")
    save(sample, escaped_open=True)
    check(success("quotes") == b"".join(good_quote_rows) and
          rows(success("risk"))[-1]["heldUnits"] == 1, "Valid escaped ASCII name was not decoded")

    for field, values in {
            "kind": ["snapshot, snapshot", "update, snapshot", "", "notAKind", "0", 0, None,
                     "snap shot", "\u00a0snapshot", "\ud800"],
            "marketStatus": ["unknown, open", "open, halted", "open, open", "other", 1, "1",
                             "op en", None, "\u00a0open", "\udc00"]}.items():
        for value in values:
            save([dict(sample[0], **{field:value}), sample[1]])
            p = run("quotes")
            check(p.returncode == 1 and p.stdout == b"" and b"line 1" in p.stderr, (field, value, p))

    # A valid opaque state is not malformed: it produces an audit and blocks the pending submission.
    save([dict(sample[0], marketStatus="UNKNOWN"), sample[1]])
    check(rows(success("quotes"))[0]["result"] == "marketStatusUnknown", "Unknown status became ready")
    check(rows(success("risk"))[0]["reason"] == "quoteNotReady", "Unknown status admitted a buy")

    for field, token in [("marketStatus", "unknown, open"), ("kind", "snapshot, snapshot"),
                         ("marketStatus", "\ud800"), ("kind", "\udc00")]:
        for idx in (0, 1):
            events = list(sample)
            events[idx] = dict(events[idx], **{field:token})
            save(events)
            qprefix = b"" if idx == 0 else good_quote_rows[0]
            pprefix = b"" if idx == 0 else good_ledger.splitlines(keepends=True)[0]
            ledger.write_bytes(pprefix)
            for mode, prefix in [("quotes", qprefix), ("paper", pprefix), ("risk", b""), ("verify", b"")]:
                p = run(mode)
                check(p.returncode == 1 and p.stdout == prefix and f"line {idx+1}".encode() in p.stderr
                      and b"ledgerMismatch" not in p.stderr, (field, idx, mode, p))
    print("PASS: single quote tokens, canonical output, raw input pins and all four failure boundaries")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(directory))
