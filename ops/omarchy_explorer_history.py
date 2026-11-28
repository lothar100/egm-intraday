"""Open the guarded, cut-bounded synthetic bid/ask Explorer demo."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from omarchy_demo import PREVIEW, REPLAY, PIPE_DIAGNOSTIC, ROOT, stage_tested_build
from omarchy_paced_stream import (BUILD_SLOTS, EPOCH, PHASE_LIMIT, ROLES, Cancelled, build_manifest,
                                 cancellation, emit, fixed_capture, hex_pin, owned_child,
                                 play, read_bounded, send, sha256)

RUN = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747"
INPUTS = (
    ("synthetic-quotes.jsonl", 5105, "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"),
    ("synthetic-risk-scenario.json", 1039, "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee"),
    ("synthetic-risk-policy.json", 224, "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057"),
)


def prepare(evidence, expected, work, env, check):
    if not hex_pin(expected) or sha256(read_bounded(evidence / "demo-build.sha256", 4096)) != expected:
        raise ValueError("the independent, already tested build manifest did not match")
    build = stage_tested_build(evidence, work)
    # Compare the actual private copies, not just the earlier manifest read.
    contents = {key: read_bounded(work / app / name, limit)
                for key, _, app, name, limit in BUILD_SLOTS}
    if sha256(build_manifest(contents)) != expected:
        raise ValueError("private build copies differ from the independently retained manifest")
    inputs = []
    for name, length, digest in INPUTS:
        check()
        raw = read_bounded(ROOT / "fixtures" / name, length)
        if len(raw) != length or sha256(raw) != digest:
            raise ValueError("the independently fixed Explorer fixture did not match")
        target = work / name
        target.write_bytes(raw)
        inputs.append(target)
    quotes, scenario, policy = inputs
    age = ["--max-quote-age-ms", "250"]
    specs = (
        ("native.frames", ["snapshot-pipe", quotes, "--scenario", scenario, "--policy", policy, *age],
         8163, "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae", PIPE_DIAGNOSTIC),
        ("native-quotes.json", ["recorded-quote-receipt", quotes, *age],
         2903, "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c", b""),
        ("native-quote-clock.json", ["recorded-quote-clock", quotes, *age],
         3348, "6f8b8c27ae81f288c491907b571e6e332631931f2ef53c7f1feb8cd2d3302e28", b""),
    )
    paths = []
    for name, args, length, digest, diagnostic in specs:
        raw = fixed_capture("dotnet", build[REPLAY], args, work, env, check, length, digest, diagnostic, sha256)
        path = work / name
        path.write_bytes(raw)
        paths.append(path)
        if name == "native.frames":
            frames = unpack(raw)
    return build[PREVIEW], paths, frames


def unpack(wire):
    frames = []
    for rev in range(13):
        n = int.from_bytes(wire[:4], "big")
        if not 0 < n <= 2048 or len(wire) < 4 + n:
            raise ValueError("incomplete framed Explorer fixture")
        raw, wire = wire[:4+n], wire[4+n:]
        frame = json.loads(raw[4:])
        snap = frame["snapshot"]
        if (snap["runId"], snap["epoch"], snap["revision"], snap["state"]["complete"]) != (RUN, EPOCH, rev, rev == 12):
            raise ValueError("wrong frozen Explorer frame identity")
        frames.append((raw, frame))
    if wire:
        raise ValueError("unexpected Explorer fixture data after terminal frame")
    return frames


def observe(io, initial, spare, frames):
    deadline, offset, version = time.monotonic() + PHASE_LIMIT, 0, 0

    def read(stage, frame, count, status, end=None):
        nonlocal offset, version

        def line_available():
            if len(io.output) - offset > 20 * 1024 and io.output.find(b"\n", offset, offset+20*1024) < 0:
                raise ValueError("Explorer native observer row exceeded its cap")
            return io.output.find(b"\n", offset) >= 0 or io.done()

        io.wait_until(line_available, deadline)
        stop = io.output.find(b"\n", offset)
        if stop < 0:
            raise ValueError("Explorer native observer ended before its expected row")
        actual = json.loads(io.output[offset:stop])
        value, plan = actual["value"], actual["plan"]
        cursor = dict(status=status, runId=None, epoch=None, revision=None, snapshotSha256=None)
        state = None
        if frame is not None:
            cursor.update(runId=RUN, epoch=EPOCH, revision=frame["snapshot"]["revision"],
                          snapshotSha256=frame["snapshotSha256"])
            state = frame["snapshot"]["state"]
        view = value["projection"]
        windows = plan["initialWindows"]
        active = state is not None and status == "validatedSnapshot" and not state["complete"] and state["lastAction"]
        plot = windows[0].get("recordedQuotes")
        cut = active["line"] if active else None
        if (actual["stage"] != stage or value["version"] != version or value["frames"] != count or
                value.get("endReason") != end or view.get("state") != state or
                any(x["selectedRunId"] != RUN or x["cursor"] != cursor for x in (view, plan)) or
                plan["schemaVersion"] != 1 or plan["kind"] != "omarchyNativeWindowPlan" or
                plan["controlsAvailable"] is not False or tuple(x["role"] for x in windows) != ROLES or
                any("recordedForecast" in x or "recordedNativeRule" in x for x in windows) or
                any("recordedQuotes" in x for x in windows[1:]) or
                ((plot is not None) != (cut is not None)) or
                (plot is not None and (plot["lastLine"] != cut or len(plot["rows"]) != cut or
                                       len(plot["quoteClock"]["rows"]) != cut))):
            raise ValueError("native observer did not acknowledge the exact cut-bounded Explorer state")
        offset, version = stop+1, version+1

    read("initial", None, 0, "noSnapshot")
    for i, (raw, frame) in enumerate(frames, 1):
        if not send(io, initial, raw, deadline):
            raise ValueError("native observer did not take the fixed Explorer frame")
        read("update", frame, i, "validatedSnapshot")
    initial.close()
    spare.close()
    read("end", frame, len(frames), "staleLastKnown", "endOfStream")
    read("armed", frame, 0, "staleLastKnown")
    read("end", frame, 0, "staleLastKnown", "endOfStream")
    io.wait_until(io.done, deadline)
    if io.child.returncode or io.errors or offset != len(io.output):
        raise ValueError("native Explorer observer did not finish cleanly")
    return bytes(io.output)


def present(preview, paths, frames, gtk, work, env, check):
    with ExitStack() as fds:
        def own_pipe():
            inp, out = os.pipe()
            read = fds.enter_context(os.fdopen(inp, "rb", buffering=0))
            write = fds.enter_context(os.fdopen(out, "wb", buffering=0))
            if min(inp, out) <= 2:
                raise ValueError("expected normal stdin, stdout, and stderr descriptors")
            os.set_blocking(out, False)
            return read, write

        one, send_one = own_pipe()
        two, empty = own_pipe()
        passed = (one.fileno(), two.fileno())
        flag = "--gtk-explorer-history" if gtk else "--native-explorer-history-plan"
        argv = ["dotnet", preview, flag, *map(str, passed), *paths]
        with owned_child(argv, work, env, check, 8192 if gtk else 192*1024, passed) as io:
            one.close()
            two.close()
            if gtk:
                status, diagnostic = play(io, send_one, empty, frames)
                return status if status >= 0 else 128-status, b"", diagnostic
            return 0, observe(io, send_one, empty, frames), b""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="previously tested offline runner directory in this trusted checkout workflow")
    parser.add_argument("build_manifest_sha256", help="independently retained, already-tested build manifest SHA-256")
    parser.add_argument("--gtk", action="store_true", help="explicitly start the local Wayland/GTK native demo")
    args = parser.parse_args()
    managed = ("DOTNET_", "COREHOST_", "CORECLR_", "COMPLUS_", "COR_")
    inherited = {k: v for k,v in os.environ.items() if not k.upper().startswith(managed)}
    env = dict(inherited, TZ="UTC", LC_ALL="C", DOTNET_EnableDiagnostics="0",
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
    try:
        with cancellation() as check:
            try:
                with tempfile.TemporaryDirectory(prefix="egm-omarchy-explorer-") as tmp:
                    work = Path(tmp)
                    preview, paths, frames = prepare(args.evidence.resolve(strict=True), args.build_manifest_sha256,
                                                     work, env, check)
                    status, body, diagnostic = present(preview, paths, frames, args.gtk, work, env, check)
                check()
                emit(sys.stdout.fileno(), body, check)
                try:
                    emit(sys.stderr.fileno(), diagnostic, check)
                except (OSError, ValueError):
                    if status == 0:
                        raise
                check()
                return status
            except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired) as error:
                try:
                    emit(sys.stderr.fileno(), f"Offline Explorer history refused: {error}\n".encode("utf-8", errors="replace"), check)
                except (OSError, ValueError):
                    pass
                check()
                return 1
    except Cancelled as error:
        return error.args[0]


if __name__ == "__main__":
    sys.exit(main())
