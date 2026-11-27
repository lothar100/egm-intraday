"""Open real previously committed paper transition bytes without another replay or display."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_persisted_transition import TOOL as INSPECTOR, verify as record_cases
from verify_snapshot_pipe import check, enc
from verify_native_projection import PLAN_SHA
from verify_paper_unit_cap import JEV_SHA
from verify_recorded_quote_chart import CHART_SHA, RECEIPT_SHA
from latest_snapshot import LATEST, PENDING
from persisted_epoch_transition import RECORD_LIMIT

ROOT = Path(__file__).resolve().parents[1]
OPEN = ROOT / "ops/open_saved_transition.py"
MODE = "--native-saved-transition-plan"
GTK = "--gtk-saved-transition"
EVIDENCE_SHA = "17443823daec2019a8535d29cdd23092dbab2b39d4e682ec3f256eb80ed27d7e"


def digest(raw):
    return sha256(raw).hexdigest()


def pins(frame, next_epoch):
    snapshot = frame["snapshot"]
    return snapshot["runId"], snapshot["epoch"], next_epoch, frame["snapshotSha256"]


def identity(frame):
    s = frame["snapshot"]
    return dict(epoch=s["epoch"], revision=s["revision"], snapshotSha256=frame["snapshotSha256"])


def rehash(frame, change):
    snapshot = deepcopy(frame["snapshot"])
    change(snapshot)
    return dict(snapshot=snapshot, snapshotSha256=digest(enc(snapshot)))


def verify(replay, preview, trace, reports, work):
    fixture_dir = work / "recordings"
    fixture_dir.mkdir(mode=0o700)
    fixture = record_cases(replay, preview, fixture_dir)
    previous = fixture["prior"]["frame"]
    latest = fixture["latest"]["frame"]
    fault = fixture["lateFault"]["frame"]
    normal_pins = pins(previous, latest["snapshot"]["epoch"])
    canonical_dir = fixture_dir / "canonical"
    canonical = (canonical_dir/LATEST).read_bytes()
    killed = fixture_dir / "killed"
    fault_dir = fixture_dir / "actual-fault"
    failure = (fault_dir/LATEST).read_bytes()
    fault_prior = json.loads(failure)["old"]
    fault_pins = pins(fault_prior, fault["snapshot"]["epoch"])
    check((killed/PENDING).is_file() and (killed/LATEST).read_bytes() == enc(previous),
          "Genuine killed publisher missing exact captured predecessor")

    base = dict(os.environ, TZ="UTC", LC_ALL="C", XDG_RUNTIME_DIR=str(work))
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        base.pop(key, None)

    def run(*args, raw=None, env=base):
        return subprocess.run([*map(str, args)], input=raw, env=env, capture_output=True, timeout=12)

    def result_json(process):
        check(process.returncode == 0 and not process.stderr and process.stdout.count(b"\n") == 1, process)
        return json.loads(process.stdout)

    def expect_failure(process, code=1, marker=None):
        check(process.returncode == code and not process.stdout and process.stderr and
              (marker is None or marker in process.stderr), process)

    def launch(directory, p=normal_pins, mode="plan", env=base):
        return run(sys.executable, OPEN, mode, directory, preview, *p, env=env)

    def managed(raw, p=normal_pins, mode=MODE, env=base):
        return run("dotnet", preview, mode, *p, raw=raw, env=env)

    def inspection(directory, p=normal_pins):
        return run(sys.executable, INSPECTOR, "inspect", directory, preview, *p)

    plans = {}
    for name, directory, p, raw, prior, displayed, expected_status, replay_input in (
        ("prior", killed, normal_pins, enc(previous), previous, previous, "priorOnly", "open"),
        ("fault", fault_dir, fault_pins, failure, fault_prior, fault, "historical", "open"),
        ("complete", canonical_dir, normal_pins, canonical, previous, latest, "historical", "complete"),
    ):
        opened = launch(directory, p)
        view = result_json(opened)
        plans[name] = view
        check(opened.stdout == managed(raw, p).stdout and
              result_json(inspection(directory, p)) == dict(status=expected_status, frame=displayed),
              "Managed validation/render diverged from original Python reader or exact bytes")
        check(view["schemaVersion"] == 1 and view["kind"] == "omarchySavedTransitionWindowPlan" and
              view["status"] == expected_status and view["selectedRunId"] == p[0] and view["requestedSuccessorEpoch"] == p[2] and
              view["replayInputStatus"] == replay_input and not view["authorityOutcomeObserved"] and not view["controlsAvailable"] and
              view["prior"] == identity(prior) and view["displayed"] == identity(displayed) and
              view["restored"] == (None if expected_status == "priorOnly" else identity(json.loads(raw)["restored"])),
              "Preview conflated status/identity, omitted a proof slot, or asserted authority outcome")
        windows = view["initialWindows"]
        check([w["role"] for w in windows] == ["explorer", "paper", "detail", "liveDisabled"] and
              len({w["title"] for w in windows}) == 4 and
              all(w["width"]>0 and w["height"]>0 and "SAVED" in w["title"] and "HISTORICAL ONLY" in w["body"] and
                  "Authority exit and current availability are not observed" in w["body"] and
                  ("Replay input at saved revision: COMPLETE" in w["body"]) == (replay_input == "complete")
                  for w in windows), "Incorrect role registry/read-only status at the common presentation seam")
        check("No orders or market data" in windows[-1]["body"], "Live role exposed controls")
        history = windows[0]["body"]
        check(("requested, not observed" in history) == (expected_status == "priorOnly") and
              ("is recorded" in history) == (expected_status == "historical"), history)
        if expected_status == "priorOnly":
            check(view["displayed"]["epoch"] == p[1] and view["requestedSuccessorEpoch"] == p[2] and
                  "Held units: 2" in windows[1]["body"] and "Reserved buy units: 2" in windows[1]["body"], windows[1])
        expect_failure(launch(directory, p, mode="gtk"), 3, b"no GTK initialization")

    state_open, state_complete = fault["snapshot"]["state"], latest["snapshot"]["state"]
    check(fault["snapshot"]["revision"] == 11 and latest["snapshot"]["revision"] == 12 and
          not state_open["complete"] and state_complete["complete"] and
          state_open["heldUnits"] == state_complete["heldUnits"] == 0 and
          state_open["contingentBuyUnits"] == state_complete["contingentBuyUnits"] == 0 and
          state_open["workingOrderId"] is None and state_complete["workingOrderId"] is None and
          state_open["lastAction"] == state_complete["lastAction"] and
          fixture["authority"]["exitCode"] == 0 and fixture["authority"]["riskSha256"] is not None and
          fixture["lateFaultAuthority"]["exitCode"] == 1 and fixture["lateFaultAuthority"]["riskSha256"] is None,
          "Need an actual indistinguishable-exposure case with different authority outcomes")
    for name in ("fault", "complete"):
        body = plans[name]["initialWindows"][1]["body"]
        detail = plans[name]["initialWindows"][2]["body"]
        check("Held units: 0" in body and "Reserved buy units: 0" in body and "Working order: none" in body and
              f"ID: {state_open['lastAction']['id']}" in detail, "Saved native view hid genuine final state")

    def safe_dir(name):
        d = work / name
        d.mkdir(mode=0o700)
        return d

    stage = safe_dir("matrix")
    envelope = json.loads(canonical)
    restored = envelope["restored"]
    for name, value in (("restored", restored), ("gated-fill", fixture["firstFill"]["frame"])):
        raw = enc(dict(envelope, latest=value))
        (stage/LATEST).write_bytes(raw)
        (stage/LATEST).chmod(0o600)
        check(result_json(managed(raw))["displayed"] == identity(value) and
              result_json(inspection(stage)) == dict(status="historical", frame=value), name)

    def change_ratio(s):
        s["state"].update(heldUnits=1, contingentBuyUnits=3)
    def shorten(s):
        s.update(revision=3)
        s["state"]["lastAction"]["index"] = 3
    def false_complete(s):
        change_ratio(s)
        s.update(revision=5)
        s["state"]["complete"] = True
    def forged_provenance(s):
        s["state"]["quoteSha256"] = "0"*64
    def false_cut(s):
        s["revision"] = 5
        s["state"]["lastAction"]["index"] = 5

    invalid = [
        b"{", canonical + b"\n", b" " + canonical,
        b"[" * 512 + b"]" * 512, b"X" * (RECORD_LIMIT + 1), b"",
        canonical.replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1', 1),
        canonical.replace(b'"schemaVersion":1', b'"schemaVersion":true', 1),
        canonical.replace(b'"restored":', b'"repair":', 1),
        canonical.replace(b'"kind":"persistedEpochTransition"', b'"kind":"lookalike"', 1),
        enc(dict(envelope, restored=rehash(restored, change_ratio))),
        enc(dict(envelope, restored=rehash(restored, false_cut))),
        enc(dict(envelope, latest=rehash(restored, shorten))),
        enc(dict(envelope, latest=rehash(restored, change_ratio))),
        enc(dict(envelope, latest=rehash(restored, false_complete))),
        enc(dict(envelope, latest=rehash(latest, forged_provenance))),
        enc(dict(envelope, latest=rehash(latest, lambda s: s.update(epoch="other-epoch")))),
        enc(dict(envelope, old=rehash(previous, change_ratio))),
        enc(dict(status="historical", frame=latest)),  # Do not trust flattened inspector JSON.
    ]
    for raw in invalid:
        (stage/LATEST).write_bytes(raw)
        rejected = inspection(stage)
        check(rejected.returncode == 1 and json.loads(rejected.stdout) == dict(status="noSnapshot", frame=None),
              (raw[:50], rejected))
        expect_failure(managed(raw))
        expect_failure(launch(stage))
    for p in (("a"*64, *normal_pins[1:]), (normal_pins[0], "wrong-old", *normal_pins[2:]),
              (*normal_pins[:2], "wrong-new", normal_pins[3]), (*normal_pins[:3], "b"*64),
              (*normal_pins[:2], normal_pins[1], normal_pins[3])):
        expect_failure(managed(canonical, p))
        expect_failure(launch(canonical_dir, p))

    # Even eligible-looking Wayland names do not let malformed input reach GTK.
    plausible = dict(base, WAYLAND_DISPLAY="unused-valid-name")
    expect_failure(managed(b"{", mode=GTK, env=plausible), 1)
    expect_failure(launch(stage, mode="gtk", env=plausible), 1)
    expect_failure(run("dotnet", preview, MODE, normal_pins[0], raw=canonical), 2)

    # Directory and file ownership/mode/type guards must refuse without promoting pending content.
    absent = safe_dir("missing")
    (absent/PENDING).write_bytes(canonical)
    expect_failure(launch(absent))
    aliased = work / "symlink-directory"
    aliased.symlink_to(canonical_dir, target_is_directory=True)
    expect_failure(launch(aliased))
    symlink = safe_dir("symlink-record")
    (symlink/LATEST).symlink_to(canonical_dir/LATEST)
    expect_failure(launch(symlink))
    fifo = safe_dir("fifo")
    os.mkfifo(fifo/LATEST, mode=0o600)
    expect_failure(launch(fifo))
    permissive = safe_dir("unsafe-directory")
    permissive.chmod(0o755)
    expect_failure(launch(permissive))
    writable = safe_dir("unsafe-mode")
    (writable/LATEST).write_bytes(canonical)
    (writable/LATEST).chmod(0o644)
    expect_failure(launch(writable))
    link = safe_dir("unsafe-hardlink")
    os.link(canonical_dir/LATEST, link/LATEST)
    try:
        expect_failure(launch(link))
    finally:
        (link/LATEST).unlink()

    # The only child is the preview. Mutate the on-disk name after the exact
    # bytes reach that child; success must still reflect the original record.
    watch = safe_dir("capture-once")
    (watch/LATEST).write_bytes(canonical)
    (watch/LATEST).chmod(0o600)
    helpers = safe_dir("path-observer")
    real_dotnet = shutil.which("dotnet")
    check(real_dotnet is not None, "Expected SDK")
    child = helpers/"dotnet"
    child.write_text(f"""#!{sys.executable}
import hashlib, json, os, pathlib, subprocess, sys
source = sys.stdin.buffer.read()
path = pathlib.Path(os.environ["SAVED_TEST_LATEST"])
temporary = path.with_name("replacement")
temporary.write_bytes(b"{{")
temporary.chmod(0o600)
temporary.replace(path)
with pathlib.Path(os.environ["SAVED_TEST_LOG"]).open("a", encoding="utf-8") as log:
    log.write(json.dumps([sys.argv[1:], hashlib.sha256(source).hexdigest()]) + "\\n")
result = subprocess.run([{real_dotnet!r}, *sys.argv[1:]], input=source)
raise SystemExit(result.returncode)
""")
    child.chmod(0o700)
    log = helpers/"calls"
    observed = launch(watch, env=dict(base, PATH=str(helpers)+os.pathsep+base["PATH"],
                                      SAVED_TEST_LATEST=str(watch/LATEST), SAVED_TEST_LOG=str(log)))
    check(result_json(observed) == plans["complete"] and (watch/LATEST).read_bytes() == b"{" and
          [json.loads(line) for line in log.read_text().splitlines()] == [
              [[str(preview), MODE, *normal_pins], digest(canonical)]],
          "Viewer reopened a path, used a transformed payload, or started anything besides the preview")

    east = dict(base, TZ="America/New_York")
    check(managed(canonical, env=east).stdout == managed(canonical).stdout, "Saved view changed with timezone")
    old = run("dotnet", preview, "--historical-snapshot-record", normal_pins[0], normal_pins[1], raw=enc(previous))
    check(old.returncode == 0 and not old.stderr and old.stdout == enc(previous) + b"\n", old)
    legacy_native = run("dotnet", preview, "--native-plan", trace)
    legacy_jev = run("dotnet", preview, "--native-jev-playback-plan", trace)
    archived_chart = run("dotnet", preview, "--native-recorded-quotes-plan", trace,
                         reports/"recorded-quotes-receipt.json", "--sha256", RECEIPT_SHA)
    check(all(r.returncode == 0 and not r.stderr for r in (legacy_native, legacy_jev, archived_chart)) and
          (digest(legacy_native.stdout), digest(legacy_jev.stdout), digest(archived_chart.stdout)) ==
          (PLAN_SHA, JEV_SHA, CHART_SHA), "Existing native, Jev or chart report changed")
    return enc(dict(schemaVersion=1, kind="savedTransitionOpenerEvidence", plans=plans,
                    completeAuthority=fixture["authority"], faultAuthority=fixture["lateFaultAuthority"],
                    exactReadOnce=True)) + b"\n"


if __name__ == "__main__":
    replay, preview, trace, reports = (Path(p).resolve(strict=True) for p in sys.argv[1:5])
    with TemporaryDirectory() as temp:
        evidence = verify(replay, preview, trace, reports, Path(temp))
    check(digest(evidence) == EVIDENCE_SHA, "Reference saved view evidence changed")
    if len(sys.argv) > 5:
        with Path(sys.argv[5]).open("xb") as output:
            output.write(evidence)
    print("PASS: saved cut-4 prior, real r11 open/r12 complete, strict reader parity, safe open and one exact child;",
          "SHA-256", digest(evidence))
