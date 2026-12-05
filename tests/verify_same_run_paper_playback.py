"""Match exact headless ordered frames against actual fake-ABI GTK callbacks and lifecycle."""
from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

NATIVE = "--gtk-same-run-paper-playback"
PLAN = "--native-same-run-paper-playback-plan"
STATIC = "--native-same-run-paper-plan"
ARTIFACT = "31251cfbc37b20ac2bd8b380b16427a8f5fc246eec4169540d4065e18a7a8619"
IDS = ("too-large", "within-cap", "working-order")
CAP = (0, 100, None)
BAR_TEXTS = (("50%", "50%", "0%"), (), ("33.3333%", "33.3334%", "33.3333%"))
LABELS = ("Target first", "Stop first", "Timeout")
VERDICTS = ("eligibleSyntheticEvidence", "abstain", "eligibleSyntheticEvidence")
REASONS = (None, "lateReceipt", None)
STEPS = ("Recorded step 1/3", "Recorded step 2/3", "End of recording · 3/3")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def compact(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode()


def run(preview, *args, env=None, code=0, error=None):
    result = subprocess.run(["dotnet", str(preview), *map(str, args)], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=20, check=False)
    assert result.returncode == code, (result.args, result.returncode, result.stderr, result.stdout)
    if error is None:
        assert not result.stderr, result.stderr
    else:
        assert not result.stdout and error in result.stderr, result
    return result.stdout


def checked_headless(preview, report):
    original = report.read_bytes()
    assert len(original) == 11441 and sha(original) == ARTIFACT
    model = json.loads(original)
    raw = run(preview, PLAN, report)
    data = json.loads(raw, parse_float=Decimal)
    assert data["schemaVersion"] == 1 and data["kind"] == "omarchySameRunSyntheticPaperPlaybackPlan"
    assert data["syntheticOnly"] is True and data["controlsAvailable"] is False and data["reportSha256"] == ARTIFACT
    assert data["runId"] == model["runId"] and data["epoch"] == model["epoch"] and data["displayIntervalMs"] == 1500
    stages = data["frames"]
    assert len(stages) == 3
    for i, (stage, candidate) in enumerate(zip(stages, model["candidates"], strict=True)):
        id = IDS[i]
        before, after = (candidate[name] for name in ("prior", "after"))
        for f in (before, after):
            assert sha(compact(f["snapshot"])) == f["snapshotSha256"]
            assert f["snapshot"]["runId"] == data["runId"] and f["snapshot"]["epoch"] == data["epoch"]
            assert not f["snapshot"]["state"]["complete"]
        assert stage["priorSnapshotSha256"] == before["snapshotSha256"] and stage["priorRevision"] == i
        assert stage["afterSnapshotSha256"] == after["snapshotSha256"] and stage["afterRevision"] == i+1
        assert stage["afterSnapshotSha256"] != model["final"]["snapshotSha256"]
        assert stage["forecastInputSha256"] == candidate["inputSha256"] == sha(compact(candidate["input"]))
        assert stage["step"] == i+1 and stage["actionId"] == id and stage["endOfRecording"] == (i == 2)
        assert stage["forecastEvidenceStatus"] == VERDICTS[i] and stage["forecastAbstainReason"] == REASONS[i]
        original_plan = json.loads(run(preview, STATIC, report, id), parse_float=Decimal)
        (window,) = original_plan["initialWindows"]
        assert stage["forecastBars"] == window["recordedForecast"]["rows"]
        assert stage["nativeRule"] == window["recordedNativeRule"]
        assert stage["nativeRule"]["percent"] == CAP[i]
        assert tuple(row["barText"] for row in stage["forecastBars"]) == BAR_TEXTS[i]
        assert stage["body"] == STEPS[i] + "\n\n" + window["body"]
        if i:
            assert before == model["candidates"][i-1]["after"]
            assert stage["priorSnapshotSha256"] == stages[i-1]["afterSnapshotSha256"]
    assert run(preview, PLAN, report) == raw
    return raw, stages


def checked_quote_detail(preview, report, defaults):
    detail = json.loads(run(preview, PLAN, report, "--quote-clock-detail"), parse_float=Decimal)
    model = json.loads(report.read_bytes())
    tape = Path(__file__).resolve().parents[1] / "fixtures/synthetic-quotes.jsonl"
    unique_actions, unique_inputs, unique_priors = set(), set(), set()
    for view, old, candidate in zip(detail["frames"], defaults, model["candidates"], strict=True):
        native = candidate["input"]
        witness = native["quote"]
        line = tape.read_bytes().splitlines()[witness["line"] - 1]
        q = json.loads(line)
        assert witness["lineSha256"] == sha(line) and witness["result"] == "ready"
        event, received = (datetime.fromisoformat(q[k]) for k in ("eventAtUtc", "receivedAtUtc"))
        ticks = (received - event) // timedelta(microseconds=1) * 10
        def utc(t):
            return t.strftime("%Y-%m-%dT%H:%M:%S.%f") + "0+00:00"
        suffix = (f'Bound native quote · {q["source"]}/{q["instrument"]} · line {witness["line"]}, sequence {q["sequence"]}\n'
                  f'Source event UTC: {utc(event)}\nNative quote receipt UTC: {utc(received)}\n'
                  f'Source-to-receipt age: {ticks} ticks (100 ns); recorded quote gate: ready.\n'
                  'These are recorded quote clocks, not the forecast observer clock or measured provider latency.')
        assert dict(view, body=old["body"]) == old and view["body"] == old["body"] + "\n\n" + suffix
        unique_actions.add(view["actionId"])
        unique_inputs.add(view["forecastInputSha256"])
        unique_priors.add(view["priorSnapshotSha256"])
        distinct_cut = f'Authored cut {native["inputCutoffTick"]}; request {native["requestTick"]};'
        assert distinct_cut in view["body"]
    assert len(unique_actions) == len(unique_inputs) == len(unique_priors) == 3
    return detail["frames"]


def fake_environment(compiler, folder, *flags):
    folder.mkdir()
    src = Path(__file__).resolve().with_name("fake_same_run_playback_gtk.c")
    name = "libgtk-3.so.0"
    subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                    *flags, str(src), "-o", str(folder/name)], check=True, capture_output=True, timeout=30)
    for other in ("libgdk-3.so.0", "libgobject-2.0.so.0", "libglib-2.0.so.0"):
        (folder/other).symlink_to(name)
    env = dict(os.environ, LD_LIBRARY_PATH=str(folder), WAYLAND_DISPLAY="fixture-playback",
               XDG_RUNTIME_DIR=str(folder), LC_ALL="C")
    for name in ("WAYLAND_SOCKET", "EGM_RECORD_PLAYBACK_CLOSE_EARLY", "EGM_RECORD_PLAYBACK_UNLINK_ARTIFACT"):
        env.pop(name, None)
    return env


def compare_trace(raw, stages, *, removed=False, early=False, markup=True):
    t = raw.decode()
    assert t.startswith("backend:wayland\ninit\nwindow\n") and "UNEXPECTED" not in t
    assert t.count("\nwindow\n") == t.count("show-all\n") == t.count("timer-install:1500\n") == t.count("\nmain\n") == 1
    assert ("private-report-removed\n" in t) == removed
    blocks = re.findall(r"(?ms)^phase:(\d+)\nbody<(.*?)>\n(.*?)^phase-end\n", t)
    assert len(blocks) == (1 if early else 3)
    for i, (n, body, fields) in enumerate(blocks):
        stage = stages[i]
        assert int(n) == i+1 and body == stage["body"]
        assert re.findall(r"^rule-style:(.*)$", fields, re.M) == [f"{int(markup)}:1:1"]
        rows = re.findall(r"(?ms)^row:(\d+):([01]):([01]):([01]):([0-9.]+):<(.*?)><(.*?)>\n", fields)
        assert len(rows) == 4
        for j, (ix, caption_on, bar_on, show_text, fraction, label, text) in enumerate(rows):
            assert int(ix) == j
            if j < 3 and not stage["forecastBars"]:
                assert (caption_on, bar_on, show_text, Decimal(fraction), label, text) == ("0", "0", "0", 0, "", "")
            elif j < 3:
                f = stage["forecastBars"][j]
                assert (caption_on, bar_on, show_text, Decimal(fraction), label, text) == (
                    "1", "1", "1", f["barFraction"], LABELS[j], f["barText"])
            else:
                r = stage["nativeRule"]
                if markup:
                    root = ElementTree.fromstring("<caption>" + label + "</caption>")
                    bold, = root
                    assert root.text == r["heading"] + "\n"
                    assert bold.tag == "b" and not bold.attrib and len(bold) == 0
                    assert bold.text == r["disposition"] and bold.tail == ": " + r["explanation"]
                    label = "".join(root.itertext())
                assert caption_on == "1" and label == r["heading"] + "\n" + r["disposition"] + ": " + r["explanation"]
                if r["percent"] is None:
                    assert (bar_on, show_text, Decimal(fraction), text) == ("0", "0", 0, "")
                else:
                    assert (bar_on, show_text, Decimal(fraction), text) == ("1", "1", r["percent"]/100, f"{r['percent']}%")
    explanation = ("Blocking order paper-y. At revision 2, the simulator accepted within-cap: "
                   "4 synthetic buy units reserved, 0 held. At revision 3, paper-y still occupied the slot. "
                   "The simulator rejected paper-z before evaluating its unit cap. Neither submission filled.")
    clicks = [line for line in t.splitlines() if line.startswith("click:")]
    expected = ["click:1:0:<>"]
    if not early:
        expected += ["click:2:0:<>", f"click:3:1:<{explanation}>", f"click:3:1:<{explanation}>"]
    expected.append("click:4:0:<>" if early else f"click:4:1:<{explanation}>")
    assert clicks == expected
    if early:
        assert f"close-before-tick\ntimer-remove:23\nquit\nstale-tick:0:2:2\n{expected[-1]}\nmain-return:0:1\n" in t
        assert "tick:1:" not in t and "tick:2:" not in t
    else:
        assert "tick:1:1\nphase:2\n" in t and "tick:2:0\nphase:3\n" in t
        assert f"stale-tick:0:4:4\nclose-after-timer\nquit\n{expected[-1]}\nmain-return:0:0\n" in t
        assert "timer-remove:" not in t and t.count("End of recording · 3/3") == 1


def main():
    preview, evidence = (Path(a).resolve() for a in sys.argv[1:])
    source = evidence / "synthetic-same-run-paper.json"
    raw, stages = checked_headless(preview, source)
    (evidence / "same-run-paper-playback-plan.json").write_bytes(raw)
    detailed = checked_quote_detail(preview, source, stages)
    with TemporaryDirectory(prefix="same-run-fake-playback-", dir=evidence.parent) as tmp:
        folder = Path(tmp)
        no_window = dict(os.environ)
        no_window.pop("WAYLAND_DISPLAY", None)
        no_window.pop("WAYLAND_SOCKET", None)
        run(preview, NATIVE, source, env=no_window, code=3, error=b"no GTK initialization was attempted")
        run(preview, PLAN, code=2, error=b"Usage")
        run(preview, NATIVE, source, "pick", code=2, error=b"Usage")
        tampered = folder / "bad artifact"
        untrusted = source.read_bytes()
        parsed = json.loads(untrusted)
        z = parsed["candidates"]
        broken_native_link = json.loads(untrusted)
        broken_native_link["candidates"][2]["prior"] = z[0]["prior"]
        swapped = json.loads(untrusted)
        swapped["candidates"][2]["forecast"] = z[0]["forecast"]
        variants = (untrusted[:-1], untrusted+b"x", compact(broken_native_link)+b"\n", compact(swapped)+b"\n",
                    untrusted.replace(b'"workingOrderExists"', b'"workingOrderMisses"'))
        for bad in variants:
            tampered.write_bytes(bad)
            run(preview, PLAN, tampered, code=1, error=b"exact canonical")
        compiler = shutil.which("cc")
        if sys.platform != "linux" or compiler is None:
            print("SKIP: Linux C compiler unavailable; same-run GTK process callbacks not tested.")
        else:
            env = fake_environment(compiler, folder / "gtk")
            first = run(preview, NATIVE, source, env=env)
            compare_trace(first, stages)
            compare_trace(run(preview, NATIVE, source, "--quote-clock-detail", env=env), detailed)
            plain = fake_environment(compiler, folder / "gtk-plain", "-DOMIT_RULE_MARKUP")
            compare_trace(run(preview, NATIVE, source, env=plain), stages, markup=False)
            compare_trace(run(preview, NATIVE, source, "--quote-clock-detail", env=plain), detailed, markup=False)
            assert run(preview, NATIVE, source, env=env) == first
            copy = folder / "remove captured test copy.json"
            copy.write_bytes(untrusted)
            observed = run(preview, NATIVE, copy, env=dict(env, EGM_RECORD_PLAYBACK_UNLINK_ARTIFACT=str(copy)))
            compare_trace(observed, stages, removed=True)
            assert not copy.exists()
            compare_trace(run(preview, NATIVE, source, env=dict(env, EGM_RECORD_PLAYBACK_CLOSE_EARLY="1")),
                          stages, early=True)
            for bad in variants:
                tampered.write_bytes(bad)
                run(preview, NATIVE, tampered, env=env, code=1, error=b"exact canonical")  # no native stdout
            for flag in ("OMIT_PLAYBACK_VISIBILITY", "OMIT_BLOCKING_ORDER_BUTTON"):
                missing = fake_environment(compiler, folder / flag, "-D"+flag)
                run(preview, NATIVE, source, env=missing, code=3, error=b"no display initialized")
            print("PASS: actual fake GTK timer displays exactly the validated 3 pairs; resets absence, handles close/stale tick, no window for invalid evidence.")
    print("PASS: exact ordered historical playback, same-run links, pinned-only artifact, both independent bar materials.")


if __name__ == "__main__":
    main()
