"""Exercise the static native plan for real, pinned paper archives without opening a display."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

FIX = Path(__file__).resolve().parents[1] / "fixtures"
PLAN_SHA = {
    "flat": "9fb5028fefed48e04b13257972fa8a3e41bed15aa6e4cc61c5c9d834ed225e28",
    "open": "ce8a67bd4816e5c6267cf3272fdf1fdafcd5dbde6f9645428db29791f5367c03",
}


def check(ok, msg):
    if not ok:
        raise AssertionError(msg)


def digest(raw):
    return sha256(raw).hexdigest()


def run(dll, *args, zone="UTC", wayland=""):
    return subprocess.run(["dotnet", dll, *args], capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
                          env=dict(os.environ, TZ=zone, LANG="C", DISPLAY="", WAYLAND_DISPLAY=wayland,
                                   WAYLAND_SOCKET="", XDG_RUNTIME_DIR="/tmp" if wayland else ""))


def render(preview, path, pin, zone="UTC"):
    p = run(preview, "--native-paper-recap-plan", path, "--sha256", pin, zone=zone)
    check(p.returncode == 0 and not p.stderr and p.stdout.count(b"\n") == 1 and p.stdout.endswith(b"\n"),
          (p.returncode, p.stderr))
    plan = json.loads(p.stdout)
    check(plan["schemaVersion"] == 1 and plan["kind"] == "omarchyArchivedPaperWindowPlan" and
          plan["recapSha256"] == pin and plan["status"] == "endedNotCurrent" and plan["readOnly"] and
          not plan["controlsAvailable"] and not plan["liveAvailable"] and
          all(k not in plan for k in ("selectedRunId", "cursor", "epoch", "revision")), "Native plan invented live state")
    terminals = plan["initialWindows"]
    check([w["role"] for w in terminals] == ["explorer", "paper", "detail", "liveDisabled"] and
          all("Replay ended; this is not current state." in w["body"] for w in terminals), "Archive labels lost")
    return p.stdout, {w["role"]: w["body"] for w in terminals}


def failed(p, status, reason):
    check(p.returncode == status and not p.stdout and reason.encode() in p.stderr, (p.returncode, p.stderr))


def generate(engine, work, actions, filename):
    q = FIX / "synthetic-quotes.jsonl"
    scenario, ledger, recap = [work / f"{filename}-{s}" for s in ("scenario.json", "ledger.jsonl", "recap.json")]
    scenario.write_text(json.dumps(dict(schemaVersion=1, quoteSha256=digest(q.read_bytes()), actions=actions))+"\n")
    flags = ["--scenario", scenario, "--max-quote-age-ms", "250"]
    p = run(engine, "paper", q, *flags)
    check(p.returncode == 0 and not p.stderr, p.stderr)
    ledger.write_bytes(p.stdout)
    p = run(engine, "paper-recap", q, "--scenario", scenario, "--ledger", ledger, "--max-quote-age-ms", "250")
    check(p.returncode == 0 and not p.stderr, p.stderr)
    recap.write_bytes(p.stdout)
    return recap, digest(p.stdout)


def verify(engine, preview, archives, keep):
    for case in ("flat", "open"):
        source = archives / f"paper-archive-{case}-recap.json"
        pin = digest(source.read_bytes())  # An authenticated fixture in this regression; not a provenance instruction.
        first, views = render(preview, source, pin)
        second, _ = render(preview, source, pin, "America/New_York")
        check(first == second and digest(first) == PLAN_SHA[case], "Deterministic archive window plan drifted")
        recap = json.loads(source.read_bytes())
        explorer, paper, detail = (views[n] for n in ("explorer", "paper", "detail"))
        check(recap["ledgerSha256"] in explorer and "does not rerun the ledger" in explorer and
              "23 recorded quotes" in explorer and "marketHalted: 1" in explorer and
              "staleQuote: 2" in explorer and "ready: 7" in explorer, "Missing recorded provenance/gates")
        check("Cash movement is not profit or loss." in paper and "No mark, starting balance or P&L" in paper and
              "Live view unavailable" in views["liveDisabled"], "The window asserted live/P&L")
        if case == "flat":
            check("Flat in the recorded replay." in paper and "No working order" in paper and
                  "Booked simulated cash movement: 0.16" in paper and "Simulated fills (3)" in detail and
                  "Rejected scripted actions (0)" in detail, "Flat archive presentation")
        else:
            check("Unresolved exposure at replay end." in paper and "Held units at replay end: 2" in paper and
                  "Working buy B: 3 outstanding, cancellation pending." in paper and
                  "Booked simulated cash movement: -200.06" in paper and
                  "Action 4, quote 4: fill; quoteNotReady; quote duplicate" in detail, "Open archive presentation")
        if keep:
            with (archives / f"paper-archive-{case}-native-plan.json").open("xb") as stream:
                stream.write(first)
    failed(run(preview, "--native-paper-recap-plan", source), 2, "Usage")
    failed(run(preview, "--native-paper-recap-plan", source, "--sha256", "0"*64), 1, "expected SHA-256")
    failed(run(preview, "--gtk-paper-recap", source, "--sha256", pin), 3, "no GTK initialization was attempted")
    failed(run(preview, "--gtk-paper-recap", source, "--sha256", "0"*64, wayland="archive-test-not-a-display"),
           1, "expected SHA-256")

    with TemporaryDirectory() as d:
        work = Path(d)
        altered = work / "partial-recap.json"
        truncated = source.read_bytes()[:-1]
        altered.write_bytes(truncated)
        failed(run(preview, "--native-paper-recap-plan", altered, "--sha256", digest(truncated)), 1, "canonical")

        ready = [dict(line=2, type="submit", id="B-start", orderId="B", side="buy", units=10)]
        ready += [dict(line=2, type="fill", id=f"F{i}", orderId="B", units=1) for i in range(10)]
        ready += [dict(line=2, type="fill", id=f"R{i}", orderId="unknown", units=1) for i in range(10)]
        long_path, long_pin = generate(engine, work, ready, "dense")
        _, long = render(preview, long_path, long_pin)
        check(long["detail"].count("Showing the first 6 rows; 4 more") == 2 and
              "Simulated fills (10)" in long["detail"] and "Rejected scripted actions (10)" in long["detail"] and
              long["detail"].count("order B, fill F") == 6 and long["detail"].count("unknownOrder; quote ready") == 6 and
              "fill F6" not in long["detail"] and len(json.loads(long_path.read_bytes())["fills"]) == 10,
              "Bounded display dropped or miscounted archived entries")
        empty_path, empty_pin = generate(engine, work, [], "empty")
        _, empty = render(preview, empty_path, empty_pin)
        check("Flat in the recorded replay." in empty["paper"] and "No working order" in empty["paper"] and
              empty["detail"].count("None recorded.") == 2, "Empty replay invented actions")
        actions = json.loads((FIX / "synthetic-paper-scenario.json").read_bytes())["actions"]
        actions[-1]["units"] = 1
        sell_path, sell_pin = generate(engine, work, actions, "partial-sell")
        _, sell = render(preview, sell_path, sell_pin)
        check("Held units at replay end: 2" in sell["paper"] and
              "Working sell S: 2 outstanding, cancellation not pending." in sell["paper"],
              "Remaining sell was shown closed or as a buy")
    print("PASS: static archive windows over verified paper recaps, exact text, bounded history, no display initialized")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), "--keep" in sys.argv[4:])
