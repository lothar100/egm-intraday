"""Drive the pinned report through the actual Preview CLI, then its GTK callback shell with a fake ABI."""
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

PIN = "1960947e816e2ad8fe3db731d7da72405de44a74eb0c43f4e576c75b27df52fc"
SNAPSHOT = "5497983ced014cc45b25d94b5a52fe35139514ee978fada28d1dad5e00ae4c1d"
HEADLESS = "--native-recorded-forecast-plan"
GTK = "--gtk-recorded-forecast"
ROWS = (("targetFirst", "Target first"), ("stopFirst", "Stop first"), ("timeout", "Timeout"))
VALID = {
    "valid-edge": (600000, 300000, 100000), "equal-tops": (500000, 500000, 0),
    "profile-start": (600000, 300000, 100000), "profile-last": (0, 0, 1000000),
}
ABSTAIN = {
    "late-at": ("valid", "lateReceipt", "receipt at or after the deadline"),
    "late-after": ("valid", "lateReceipt", "receipt at or after the deadline"),
    "future-hidden": ("not-observed", "notObservedAtAsOf", "no receipt observed as of this tick"),
    "missing": ("not-observed", "missingAtDeadline", "no receipt observed by the deadline"),
    "before-request": ("valid", "receiptBeforeRequest", "receipt preceded the request"),
    "stale": ("valid", "staleSource", "source data was too old at receipt"),
    "uncalibrated": ("valid", "incompatibleCalibrationFixture", "fixture compatibility check failed"),
    "bad-input": ("valid", "identityMismatch", "receipt identity did not match the request"),
    "malformed": ("invalid", "invalidPayload", "invalid recorded response"),
    "bad-sum": ("invalid", "invalidDistribution", "invalid outcome distribution"),
    "profile-before": ("valid", "incompatibleCalibrationFixture", "fixture compatibility check failed"),
    "profile-end": ("valid", "incompatibleCalibrationFixture", "fixture compatibility check failed"),
}
TICKS = ("sourceAvailableTick", "requestTick", "deadlineTick", "asOfTick",
         "observerReceivedTick", "latencyTicks", "sourceAgeTicks")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(preview, *args, env=None):
    return subprocess.run(["dotnet", str(preview), *map(str, args)], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=False)


def require(result, code):
    assert result.returncode == code, (result.args, result.returncode, result.stdout, result.stderr)
    return result


def refuse(result, code, message):
    require(result, code)
    assert not result.stdout and message in result.stderr, result


def verify_plans(preview, report, cases, d):
    rendered = {}
    for source in cases:
        case = source["requestId"]
        result = require(run(preview, HEADLESS, report, case), 0)
        assert not result.stderr and result.stdout.endswith(b"\n")
        plan = json.loads(result.stdout, parse_float=Decimal)
        assert set(plan) == {
            "schemaVersion", "kind", "syntheticOnly", "controlsAvailable", "reportSha256", "snapshotSha256",
            "caseId", "task", "basis", "origin", "horizonTicks", "initialWindows",
        }
        assert plan["schemaVersion"] == 1 and plan["kind"] == "omarchyRecordedSyntheticForecastPlan"
        assert plan["syntheticOnly"] is True and plan["controlsAvailable"] is False
        assert (plan["reportSha256"], plan["snapshotSha256"]) == (PIN, SNAPSHOT)
        assert plan["caseId"] == case
        assert (plan["task"], plan["basis"], plan["origin"], plan["horizonTicks"]) == (
            "demo-long-competing-outcomes-v1", "exclusive-target-stop-timeout-v1", "observer-receipt", 20)
        (window,) = plan["initialWindows"]
        assert set(window) == {"role", "title", "width", "height", "menuLabel", "body", "recordedForecast"}
        assert window["role"] == "recordedForecast" and window["title"] == "Recorded Forecast (synthetic)"
        assert window["menuLabel"] == "Recorded forecast" and window["width"] > 0 and window["height"] > 0
        text, data = window["body"], window["recordedForecast"]
        assert "HISTORICAL SYNTHETIC FORECAST EVIDENCE" in text and f"Case: {case}\n" in text
        assert "Authored fixture, not a model call" in text and "No decision or trading control." in text
        assert "Horizon: 20 fixture ticks from observer receipt." in text
        assert set(data) == {*TICKS, "evidenceStatus", "distributionState", "abstainReason", "rows"}
        assert {key: data[key] for key in TICKS} == {key: source[key] for key in TICKS}
        assert b"observedPayloadSha256" not in result.stdout
        if source["observedPayloadSha256"]:
            assert source["observedPayloadSha256"].encode() not in result.stdout
        if case in VALID:
            assert (data["evidenceStatus"], data["distributionState"], data["abstainReason"]) == (
                "eligibleSyntheticEvidence", "valid", None)
            assert "Eligible synthetic evidence: recorded outcome distribution" in text
            assert len(data["rows"]) == 3
            for (key, label), ppm, actual in zip(ROWS, VALID[case], data["rows"], strict=True):
                percentage = Decimal(ppm) / 10000
                assert actual == {"id": key, "label": label, "probabilityPpm": ppm, "percent": percentage,
                                  "barText": f"{percentage}%", "barFraction": Decimal(ppm) / 1000000}, actual
        else:
            dist, reason, label = ABSTAIN[case]
            assert data["evidenceStatus"] == "abstain" and data["distributionState"] == dist
            assert data["abstainReason"] == reason and data["rows"] == []
            assert f"Abstained: {label}. No outcome distribution shown." in text
            assert "%" not in text and b"probabilityPpm" not in result.stdout and b"barFraction" not in result.stdout
        if data["observerReceivedTick"] is None:
            assert "No receipt observed at the selected as-of tick." in text
            assert "Observer received tick" not in text and "latency:" not in text and "source age:" not in text
        else:
            assert f"Observer received tick: {data['observerReceivedTick']}" in text
            if data["latencyTicks"] is None:
                assert "latency:" not in text
        rendered[case] = result.stdout
    assert sorted(rendered) == sorted(VALID.keys() | ABSTAIN.keys())
    for case in ("equal-tops", "future-hidden"):
        (d / f"recorded-forecast-{case}.json").write_bytes(rendered[case])
    assert require(run(preview, HEADLESS, report, "equal-tops"), 0).stdout == rendered["equal-tops"]
    return rendered


def mock_env(compiler, folder, missing_bars=False, demo=False):
    folder.mkdir()
    stub = folder / "libgtk-3.so.0"
    src = Path(__file__).resolve().with_name("fake_recorded_forecast_gtk.c")
    flags = ["-DOMIT_PROGRESS_ABI"] if missing_bars else []
    if demo:
        flags.append("-DEGM_DEMO_ABI")
    subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                    *flags, str(src), "-o", str(stub)], check=True, capture_output=True, timeout=30)
    for name in ("libgdk-3.so.0", "libgobject-2.0.so.0", "libglib-2.0.so.0"):
        (folder / name).symlink_to(stub.name)
    env = dict(os.environ, LD_LIBRARY_PATH=str(folder), WAYLAND_DISPLAY="forecast-fixture-test",
               XDG_RUNTIME_DIR=str(folder), LC_ALL="C")
    env.pop("WAYLAND_SOCKET", None)
    return env


def check_native(output, case):
    text = output.decode()
    assert text.startswith("backend:wayland\ninit\nwindow:1\n"), text
    assert text.endswith("main\nactivate\npresent:1\ndestroy\nquit\nmain-return:0\n"), text
    assert text.count("window:") == 1 and text.count("present:") == 1 and text.count("show:") == 1, text
    assert "menu:Recorded forecast\n" in text and "HISTORICAL SYNTHETIC FORECAST EVIDENCE" in text
    assert f"Case: {case}\n" in text and "UNEXPECTED" not in text and "set-label:" not in text
    bar_ids = re.findall(r"(?m)^bar:(\d+)$", text)
    expected = VALID.get(case, ())
    assert len(bar_ids) == len(expected) and len(set(bar_ids)) == len(expected), text
    if expected:
        for bar, (_, label), ppm in zip(bar_ids, ROWS, expected, strict=True):
            assert f"label<{label}>\n" in text
            assert f"fraction:{bar}:{Decimal(ppm) / 1000000:.9f}\n" in text
            assert f"text:{bar}:{Decimal(ppm) / 10000}%\n" in text
            assert f"show-text:{bar}:1\n" in text
    else:
        assert not any(s in text for s in ("fraction:", "show-text:", "label<Target first>", "%"))
        assert ABSTAIN[case][2] in text


def verify_gtk(preview, report, bad, folder):
    env = dict(os.environ)
    env.pop("WAYLAND_DISPLAY", None)
    refuse(run(preview, GTK, report, "equal-tops", env=env), 3, b"no GTK initialization was attempted")
    refuse(run(preview, GTK, bad, "equal-tops", env=env), 1, b"exact canonical")
    compiler = shutil.which("cc")
    if sys.platform != "linux" or compiler is None:
        print("SKIP: fake GTK process ABI gate needs a local Linux C compiler; no GTK process tested.")
        return
    env = mock_env(compiler, folder / "gtk")
    for case in ("equal-tops", "profile-last", "late-at", "future-hidden"):
        result = require(run(preview, GTK, report, case, env=env), 0)
        assert not result.stderr
        check_native(result.stdout, case)
        fresh = require(run(preview, GTK, report, case, env=env), 0)
        assert not fresh.stderr and fresh.stdout == result.stdout
    refuse(run(preview, GTK, bad, "equal-tops", env=env), 1, b"exact canonical")
    refuse(run(preview, GTK, report, "absent-case", env=env), 1, b"exact forecast case")
    no_bars = mock_env(compiler, folder / "no-bars", missing_bars=True)
    refuse(run(preview, GTK, report, "equal-tops", env=no_bars), 3, b"no display initialized")
    abstain = require(run(preview, GTK, report, "late-at", env=no_bars), 0)
    assert not abstain.stderr
    check_native(abstain.stdout, "late-at")
    print("PASS: fake GTK process ABI gate; Wayland policy order, exact widgets, active role presentation, "
          "synthetic close, fresh launch, no timer or invalid-artifact paint. Not native visual acceptance.")


def main():
    replay, preview, out = map(Path, sys.argv[1:])
    with tempfile.TemporaryDirectory(prefix="recorded-forecast-", dir=out.parent) as temporary:
        folder = Path(temporary)
        report = folder / "receipt.json"
        generated = require(run(replay, "probability-receipt-rehearsal",
                                "fixtures/synthetic-probability-receipts-v1.json"), 0)
        raw = generated.stdout
        assert not generated.stderr and len(raw) == 6636 and sha(raw) == PIN
        report.write_bytes(raw)
        model = json.loads(raw)
        assert model["snapshotSha256"] == SNAPSHOT
        rendered = verify_plans(preview, report, model["cases"], out)
        for case in ("", "unknown", "Equal-tops", "equal-tops ", "--sha256"):
            refuse(run(preview, HEADLESS, report, case), 1, b"exact forecast case")
        for args in [(HEADLESS, report), (GTK, report), (HEADLESS, report, "equal-tops", "--sha256", PIN)]:
            refuse(run(preview, *args), 2, b"Usage:")
        bad = folder / "bad.json"
        # Wrong length, a same-length valid edit, focused outcome/eligibility alter, and re-encoded trusted data.
        for altered in (raw[:-1], raw + b" ", raw + b"x" * 7000,
                        raw.replace(b'600000', b'600001', 1),
                        raw.replace(b'valid-edge', b'evil-edge!', 1),
                        raw.replace(b'"syntheticOnly":true', b'"syntheticOnly":null', 1),
                        json.dumps(model, indent=2).encode()):
            assert altered != raw and sha(altered) != PIN
            bad.write_bytes(altered)
            refuse(run(preview, HEADLESS, bad, "equal-tops"), 1, b"exact canonical")
        migrated = folder / "identical-byte-copy.json"
        migrated.write_bytes(raw)
        assert require(run(preview, HEADLESS, migrated, "equal-tops"), 0).stdout == rendered["equal-tops"]
        if sys.platform == "linux":
            # Supply the exact bytes once on a FIFO; a second opening for parsing would not get data.
            fifo = folder / "one-capture"
            os.mkfifo(fifo)
            proc = subprocess.Popen(["dotnet", str(preview), HEADLESS, str(fifo), "equal-tops"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                import time
                cutoff = time.monotonic() + 15
                while True:
                    try:
                        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                        break
                    except OSError as e:
                        import errno
                        if e.errno != errno.ENXIO or time.monotonic() >= cutoff or proc.poll() is not None:
                            raise
                        time.sleep(0.01)
                with os.fdopen(fd, "wb") as writer:
                    writer.write(raw)
                output, err = proc.communicate(timeout=20)
                assert proc.returncode == 0 and not err and output == rendered["equal-tops"], err
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
        verify_gtk(preview, report, bad, folder)
    print("PASS: recorded forecast managed plans for all 16 cases, strict raw pin, exact selection, and as-of privacy.")


if __name__ == "__main__":
    main()
