"""Present one verified synthetic paper cursor in both Explorer and Detail."""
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
from omarchy_demo import ROOT
from omarchy_explorer_history import prepare
from omarchy_paced_stream import (Cancelled, EPOCH, PHASE_LIMIT, ROLES, cancellation, emit, fixed_capture, owned_child,
                                 play, read_bounded, send, sha256)

RUN = "5d4ada4faa64891fffa54e8caecb80ed29bb5f181f6e7c9778066a24ecba9204"
RISK = "66712625b03c1d060b0bf83fa1d3194b7a7bc1d5cc53a6c7d5a9a9d14f6ce4f8"
FIXTURES = (
    ("synthetic-quotes.jsonl", 5105, "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"),
    ("synthetic-joint-paper-v1.json", 569, "421b4c80eb1708213b6bad0e34a4322842baaef8c16c9e9cb96102b6597c166c"),
    ("synthetic-joint-policy-v1.json", 224, "ec215b80f280ac1cb6e2656176cc8eab5bd09d9cc5f31b5b3fab97bc38cb7a7f"),
    ("synthetic-joint-receipts-v1.json", 2739, "affee5e9f6861c5bf3cdbaac06f110397154b69785dc00f58d58cd84b54b9186"),
)
WIRE = (3175, "5c61047ae1141ad8280def9555ff251b95a6e42578ba7da2291caafd71159b31")
REPORT = (11432, "3532c4a0d8a2b8002da309daa4c57be4547fe8d4aa87d095b719cda61bbaf3f8")
LINES = (2, 3, 7)
PIPE_DIAGNOSTIC = f"Snapshot pipe completed at revision 4; risk SHA-256 {RISK}.\n".encode("ascii")


def acquire(replay, work, env, check):
    captures = []
    raw_tape = None
    for name, size, pin in FIXTURES:
        check()
        data = read_bounded(ROOT/"fixtures"/name, size)
        if len(data) != size or sha256(data) != pin:
            raise ValueError("independently pinned joint fixture did not match")
        target = work/name
        target.write_bytes(data)
        captures.append(target)
        if raw_tape is None:
            raw_tape = data.splitlines()
    q, s, p, r = captures
    age = ["--max-quote-age-ms", "250"]
    phases = (
        ("native.frames", ["snapshot-pipe", q, "--scenario", s, "--policy", p, *age], *WIRE, PIPE_DIAGNOSTIC),
        ("native-quotes.json", ["recorded-quote-receipt", q, *age], 2903,
         "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c", b""),
        ("native-quote-clock.json", ["recorded-quote-clock", q, *age], 3348,
         "6f8b8c27ae81f288c491907b571e6e332631931f2ef53c7f1feb8cd2d3302e28", b""),
        ("joint.json", ["synthetic-joint-same-run-paper", q, s, p, r], *REPORT, b""),
    )
    paths, payloads = [], []
    for name, args, size, pin, diag in phases:
        data = fixed_capture("dotnet", replay, args, work, env, check, size, pin, diag, sha256)
        dest = work/name
        dest.write_bytes(data)
        paths.append(dest)
        payloads.append(data)

    stream, qproof, clock, advisory = payloads
    frames = []
    for revision in range(5):
        n = int.from_bytes(stream[:4], "big")
        if not 0 < n <= 2048 or len(stream) < n+4:
            raise ValueError("bounded joint native framing did not match")
        body, stream = stream[:n+4], stream[n+4:]
        frame = json.loads(body[4:])
        v = frame["snapshot"]
        if (v["runId"], v["epoch"], v["revision"], v["state"]["complete"]) != (RUN, EPOCH, revision, revision == 4):
            raise ValueError("different joint native identity")
        frames.append((body, frame))
    artifact = json.loads(advisory)
    quote_rows, clock_rows = (json.loads(doc)["rows"] for doc in (qproof, clock))
    if stream or artifact["final"] != frames[4][1] or len(artifact["candidates"]) != len(LINES):
        raise ValueError("joint proof did not use the exact complete native stream")
    for i, (row, line) in enumerate(zip(artifact["candidates"], LINES, strict=True)):
        quote = row["input"]["quote"]
        if (row["prior"] != frames[i][1] or row["after"] != frames[i+1][1] or
                frames[i+1][1]["snapshot"]["state"]["lastAction"]["line"] != line or
                quote_rows[line-1]["result"] != "ready" or clock_rows[line-1]["line"] != line or
                quote["line"] != line or quote["lineSha256"] != sha256(raw_tape[line-1])):
            raise ValueError("joint quote and forecast evidence do not bind this exact native action")
    return paths, frames


def observe(io, first, spare, frames):
    deadline, offset, version = time.monotonic()+PHASE_LIMIT, 0, 0

    def verify(stage, frame, count, status, end=None):
        nonlocal offset, version
        limit = 20*1024

        def ready():
            newline = io.output.find(b"\n", offset)
            if newline >= offset+limit or len(io.output)-offset > limit and newline < 0:
                raise ValueError("joint observation exceeds the bounded row size")
            return newline >= 0 or io.done()

        io.wait_until(ready, deadline)
        stop = io.output.find(b"\n", offset)
        if stop < 0:
            raise ValueError("joint observer stopped before the expected acknowledgment")
        row = json.loads(io.output[offset:stop])
        value, plan = row["value"], row["plan"]
        cursor = dict(status=status, runId=None, epoch=None, revision=None, snapshotSha256=None)
        state = None
        if frame is not None:
            revision = frame["snapshot"]["revision"]
            cursor.update(runId=RUN, epoch=EPOCH, revision=revision, snapshotSha256=frame["snapshotSha256"])
            state = frame["snapshot"]["state"]
        v = value["projection"]
        if (row["stage"] != stage or value["version"] != version or value["frames"] != count or
                value.get("endReason") != end or v.get("state") != state or
                any(x["selectedRunId"] != RUN or x["cursor"] != cursor for x in (v, plan)) or
                plan["schemaVersion"] != 1 or plan["kind"] != "omarchyNativeWindowPlan" or
                plan["controlsAvailable"] is not False or tuple(w["role"] for w in plan["initialWindows"]) != ROLES):
            raise ValueError("joint observer did not confirm the exact read-only cursor")
        explorer, paper, detail, live = plan["initialWindows"]
        if (any("recordedQuotes" in w for w in (paper,detail,live)) or
            any("recordedForecast" in w or "recordedNativeRule" in w for w in (explorer,paper,live))):
            raise ValueError("joint observer exposed evidence in the wrong role")
        if stage == "update" and cursor["revision"] in (1,2,3):
            cut = LINES[cursor["revision"]-1]
            plot = explorer["recordedQuotes"]
            bars = detail["recordedForecast"]["rows"]
            rule = detail["recordedNativeRule"].get("percent")
            if (plot["lastLine"] != cut or len(plot["rows"]) != cut or len(plot["quoteClock"]["rows"]) != cut or
                    rule != {2:0,3:100,7:None}[cut] or len(bars) != (0 if cut == 3 else 3)):
                raise ValueError("joint observer projected mismatched chart or advisory evidence")
        elif "recordedQuotes" in explorer or "recordedForecast" in detail or "recordedNativeRule" in detail:
            raise ValueError("stale or terminal joint evidence was not cleared")
        offset, version = stop+1, version+1

    verify("initial", None, 0, "noSnapshot")
    for count,(wire,frame) in enumerate(frames,1):
        if not send(io,first,wire,deadline):
            raise ValueError("joint observer did not receive the pinned frame")
        verify("update",frame,count,"validatedSnapshot")
    first.close()
    spare.close()
    verify("end",frame,len(frames),"staleLastKnown","endOfStream")
    verify("armed",frame,0,"staleLastKnown")
    verify("end",frame,0,"staleLastKnown","endOfStream")
    io.wait_until(io.done,deadline)
    if io.child.returncode or io.errors or offset != len(io.output):
        raise ValueError("joint observer did not complete cleanly")
    return bytes(io.output)


def present(preview, work, env, check, paths, frames, gui):
    with ExitStack() as owned:
        def pipe():
            r,w = os.pipe()
            rp = owned.enter_context(os.fdopen(r,"rb",buffering=0))
            wp = owned.enter_context(os.fdopen(w,"wb",buffering=0))
            if min(r,w) < 3:
                raise ValueError("the launcher needs ordinary stdin, stdout and stderr descriptors")
            os.set_blocking(w,False)
            return rp,wp
        a,first = pipe()
        b,spare = pipe()
        descriptors = (a.fileno(),b.fileno())
        mode = "--gtk-joint-paper" if gui else "--native-joint-paper-plan"
        argv = ["dotnet",preview,mode,*map(str,descriptors),*paths]
        with owned_child(argv,work,env,check,8192 if gui else 144*1024,descriptors) as io:
            a.close()
            b.close()
            if gui:
                code, diagnostic = play(io,first,spare,frames)
                return code if code >= 0 else 128-code,b"",diagnostic
            return 0,observe(io,first,spare,frames),b""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence",type=Path,help="existing trusted offline runner directory")
    parser.add_argument("build_manifest_sha256",help="previously retained already-tested build manifest pin")
    parser.add_argument("--gtk",action="store_true",help="explicitly open a local GTK3/Wayland preview")
    args = parser.parse_args()
    deny = ("DOTNET_", "COREHOST_", "CORECLR_", "COMPLUS_", "COR_")
    env = dict({k:v for k,v in os.environ.items() if not k.upper().startswith(deny)},
               TZ="UTC",LC_ALL="C",DOTNET_EnableDiagnostics="0",
               DOTNET_CLI_TELEMETRY_OPTOUT="1",DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
    try:
        with cancellation() as check:
            try:
                if not sys.platform.startswith("linux"):
                    raise ValueError("joint preview requires local Linux")
                with tempfile.TemporaryDirectory(prefix="egm-omarchy-joint-") as tmp:
                    work = Path(tmp)
                    build = prepare(args.evidence.resolve(strict=True),args.build_manifest_sha256,work)
                    paths,frames = acquire(build["Egm.Replay"],work,env,check)
                    code,body,diagnostic = present(build["Egm.Omarchy.Preview"],work,env,check,paths,frames,args.gtk)
                check()
                emit(sys.stdout.fileno(),body,check)
                try:
                    emit(sys.stderr.fileno(),diagnostic,check)
                except (OSError,ValueError):
                    if code == 0:
                        raise
                check()
                return code
            except (OSError,ValueError,KeyError,IndexError,TypeError,subprocess.TimeoutExpired):
                try:
                    emit(sys.stderr.fileno(),b"Offline joint paper preview could not verify or present the sealed fixture.\n",check)
                except (OSError,ValueError):
                    pass
                check()
                return 1
    except Cancelled as error:
        return error.args[0]


if __name__ == "__main__":
    sys.exit(main())
