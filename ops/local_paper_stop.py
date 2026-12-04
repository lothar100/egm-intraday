"""Own one finite, interactive local synthetic paper-stop session."""
import argparse
from contextlib import nullcontext
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import stat
import subprocess
import sys
import termios
from tempfile import TemporaryDirectory
import time

from paper_evaluation_queue import directory
from paper_operational_envelope import ENV, capture, read_at
from portable_paper_checkpoint import sha, pin, strict_json
from strategy_candidate_family import ready_runtime

ROOT = Path(__file__).resolve().parents[1]
SCOPE = "local-synthetic-paper-stop-v1"
FIXTURES = {
    "synthetic-quotes.jsonl": "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e",
    "synthetic-paper-controls-primary-scenario.json": "5cb1591b46acbb8c0404c52cfee0ca109e09cb149cacda439c8e20dda99ad663",
    "synthetic-paper-controls-primary-policy.json": "8e8d2556846c399b061188fefd74bde5c8ba39e34b32bd64589ed0b31de26774",
}
ASSEMBLY = "Egm.PaperOrderTelemetryEvidence"
MEMBERS = (ASSEMBLY + ".deps.json", ASSEMBLY + ".dll", ASSEMBLY + ".runtimeconfig.json",
           "Egm.Replay.dll", "Egm.Snapshot.dll")
RUN = "32fb61757e4d6bb078bef0307bc3854dbf5256e07abf8256f278e829ffcfe385"
EPOCH = "incremental-fixture-epoch"
HEAD = "a6575a9b426a0c3e61f7ff532f1cbc8eaa95526ab0b50267e4f32efc6f05299e"
FINAL = {
    "pause": ("3d0c9bfcf343b886bd14b2715fcde971ce6b165e32da1d6424219dd142123d06",
              "ee24db3cda3924f6afda7c6530cc4656ef1c56fa90c53831e80f62e99c927aef"),
    "drain": ("94813bba99272bd0dd03a778160cdd4d94f31898149224150cc37b85db72e3b9",
              "bdb2c753a2842e1071e699f4dda85338ae4f356e3e7a94840a6285cd60e073e6"),
}
START_SECONDS, DECISION_SECONDS, COLLECTION_SECONDS = 5, 18, 5


def need(ok):
    if not ok:
        raise ValueError("Unverified local paper-stop evidence.")


def wire(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def typed_equal(received, expected):
    """Compare the actual JSON types, not Python numeric aliases."""
    if type(received) is not type(expected):
        return False
    if type(expected) is dict:
        return received.keys() == expected.keys() and all(
            typed_equal(received[key], value) for key, value in expected.items())
    if type(expected) is list:
        return len(received) == len(expected) and all(
            typed_equal(left, right) for left, right in zip(received, expected, strict=True))
    return received == expected


def buy(filled, pending=False):
    return dict(orderId="B", side="buy", original=4, filled=filled, canceled=0, outstanding=4-filled,
                lifecycle="open" if filled==0 else "partial", cancelPending=pending)


SELL = dict(orderId="S", side="sell", original=3, filled=0, canceled=0, outstanding=3,
            lifecycle="open", cancelPending=False)


def state(mode, held, working):
    return dict(entryMode=mode, held=held, reservedBuy=working["outstanding"] if working and working["side"]=="buy" else 0,
                workingOrder=working)


INITIAL = state("open", 2, buy(2))


def row(index, line, order_id, kind, reason, fill, quote, sequence, status):
    return dict(action=dict(index=index,line=line,id=order_id,type=kind,outcome="accepted" if reason is None else "rejected",
                            reason=reason),nativeFill=fill,quoteResult=quote,quoteSequence=sequence,state=status)


def expected_rows(choice):
    opening = [row(1,2,"C1","submit",None,False,"ready",2,state("open",0,buy(0))),
               row(2,3,"F1","fill",None,True,"ready",3,INITIAL)]
    drain = choice == "drain"
    mode = "draining" if drain else "paused"
    blocked = "entriesDraining" if drain else "entriesPaused"
    after = state(mode,2,buy(2,drain))
    f2 = state(mode,3,buy(3,drain))
    a1 = state(mode,3,None) if drain else f2
    c5 = state(mode,3,SELL) if drain else a1
    ending = state(mode,0,None) if drain else c5
    remaining = [
        row(3,3,"R","submit",blocked,False,"ready",3,after),
        row(4,7,"F2","fill",None,True,"ready",5,f2),
        row(5,8,"A1","confirmCancel",None if drain else "cancelNotPending",False,"sequenceGap",7,a1),
        row(6,13,"G","submit",blocked,False,"ready",11,a1),
        row(7,13,"C5","submit",None if drain else "workingOrderExists",False,"ready",11,c5),
        row(8,14,"FS","fill","quoteNotReady" if drain else "unknownOrder",False,"staleQuote",12,c5),
        row(9,18,"F4","fill",None if drain else "unknownOrder",drain,"ready",16,ending),
    ]
    return opening,after,remaining,ending


def expected_snapshot(frame, completed, snapshot_sha, current, last_action):
    snap = frame["snapshot"]
    need(set(frame)=={"snapshot","snapshotSha256"} and frame["snapshotSha256"]==snapshot_sha
         and sha(wire(snap))==snapshot_sha)
    need(typed_equal(snap,dict(schemaVersion=1,runId=RUN,epoch=EPOCH,revision=10 if completed else 2,state=dict(
        quoteSha256=FIXTURES["synthetic-quotes.jsonl"],
        scenarioSha256=FIXTURES["synthetic-paper-controls-primary-scenario.json"],complete=completed,
        heldUnits=current["held"],contingentBuyUnits=current["reservedBuy"],
        potentialUnits=current["held"]+current["reservedBuy"],maxPotentialUnits=4,
        workingOrderId=current["workingOrder"]["orderId"] if current["workingOrder"] else None,
        lastAction=last_action))))


def preview(raw):
    p = strict_json(raw)
    need(set(p)=={"kind","scope","nonce","decisionMs","frame","current","actions"} and
         p["kind"]=="operatorPreview" and p["scope"]==SCOPE and pin(p["nonce"],32) and
         type(p["decisionMs"]) is int and p["decisionMs"]==20_000 and typed_equal(p["current"],INITIAL))
    opening,_,_,_=expected_rows("pause")
    need(typed_equal(p["actions"],opening))
    expected_snapshot(p["frame"],False,HEAD,INITIAL,opening[-1]["action"])
    return p


def request(nonce, action):
    return wire(dict(scope=SCOPE,nonce=nonce,runId=RUN,epoch=EPOCH,revision=2,
                     snapshotSha256=HEAD,expectedMode="open",action=action))


def terminal(raw, p, action, sent):
    t = strict_json(raw)
    _,after,later,ending = expected_rows(action)
    final,risk = FINAL[action]
    need(set(t)=={"kind","scope","nonce","action","commandSha256","openingSnapshotSha256","disposition","after",
                  "actions","terminalFrame","terminal","riskSha256","syntheticOnly","brokerageFlatVerified",
                  "protectionVerified","serviceShutdownSafe"}
         and t["kind"]=="operatorTerminal" and t["scope"]==SCOPE and t["nonce"]==p["nonce"]
         and t["action"]==action and t["commandSha256"]==sha(sent) and t["openingSnapshotSha256"]==HEAD
         and t["disposition"]==("buyCancelRequested" if action=="drain" else "workingOrderUnchanged")
         and typed_equal(t["after"],after) and typed_equal(t["actions"],later)
         and typed_equal(t["terminal"],ending) and t["riskSha256"]==risk
         and t["syntheticOnly"] is True and t["brokerageFlatVerified"] is False
         and t["protectionVerified"] is False and t["serviceShutdownSafe"] is False)
    expected_snapshot(t["terminalFrame"],True,final,ending,later[-1]["action"])
    return t


def inputs(build, build_pin):
    with directory(build) as fd:
        values={n:read_at(fd,n,5<<20) for n in MEMBERS}
    calculated="".join(f"{sha(values[n])}  {n}\n" for n in MEMBERS).encode("ascii")
    need(pin(build_pin,64) and sha(calculated)==build_pin)
    for filename, digest in FIXTURES.items():
        raw=capture(ROOT/"fixtures"/filename,8192)
        need(sha(raw)==digest)
        values[filename]=raw
    return values


def read_pipe(child, end, *, opening=False):
    limit=24<<10
    raw=bytearray()
    with selectors.DefaultSelector() as watch:
        watch.register(child.stdout,selectors.EVENT_READ)
        watch.register(child.stderr,selectors.EVENT_READ)
        while watch.get_map():
            remaining=end-time.monotonic()
            need(remaining>0)
            for key,_ in watch.select(remaining):
                got=os.read(key.fd,min(4096,limit-len(raw)+1) if key.fileobj is child.stdout else 1)
                if not got:
                    watch.unregister(key.fileobj)
                    continue
                need(key.fileobj is child.stdout)
                raw.extend(got)
                need(len(raw)<=limit)
                if opening and b"\n" in raw:
                    need(raw.endswith(b"\n") and raw.count(b"\n")==1)
                    return strict_line(raw)
    need(not opening and child.wait(timeout=max(end-time.monotonic(),0.001))==0)
    return strict_line(raw)


def strict_line(raw):
    need(raw.endswith(b"\n") and raw.count(b"\n")==1)
    return bytes(raw[:-1])


def foreground_terminal(in_fd, out_fd):
    """Use one device for observation and confirmation; this is not human identity."""
    leader = os.getpgrp()
    def owned(fd):
        need(os.isatty(fd))
        item = os.fstat(fd)
        need(stat.S_ISCHR(item.st_mode) and os.tcgetpgrp(fd) == leader)
        return item.st_dev, item.st_ino, item.st_rdev
    source, sink = owned(in_fd), owned(out_fd)
    need(source == sink)
    return source


def console_line(fd, deadline):
    # Input is canonical and exclusively read by this supervisor; child owns only anonymous pipes.
    with selectors.DefaultSelector() as s:
        s.register(fd,selectors.EVENT_READ)
        remaining=deadline-time.monotonic()
        need(remaining>0 and bool(s.select(remaining)))
        raw=os.read(fd,192)
    need(raw.endswith(b"\n") and raw.count(b"\n")==1)
    return raw[:-1].decode("ascii")


def choose(fd, expiration):
    termios.tcflush(fd,termios.TCIFLUSH)
    print("Pause blocks new entries, leaving the working buy alone. Drain also requests cancellation, but cannot undo a fill.",flush=True)
    print("Choose pause or drain, then confirm the fresh prompt.",flush=True)
    action=console_line(fd,expiration)
    need(action in ("pause","drain"))
    termios.tcflush(fd,termios.TCIFLUSH)
    # Displayed only now, so input queued ahead of this choice cannot confirm.
    code=secrets.token_hex(6)
    print(f"Type {action} {code} to confirm this preview.",flush=True)
    need(console_line(fd,expiration)==f"{action} {code}" and time.monotonic()<expiration)
    return action


def running(child):
    need(child.poll() is None)
    with selectors.DefaultSelector() as watch:
        watch.register(child.stdout,selectors.EVENT_READ)
        watch.register(child.stderr,selectors.EVENT_READ)
        need(not watch.select(0))


@dataclass
class StopProgress:
    attempted: bool = False
    child_reaped: bool = False


# Keep the public unrecorded path and verifier behavior; the opt-in recorded
# path adds its own publication and exact-native-wire requirements.
FAILURES = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError,
            subprocess.TimeoutExpired, KeyboardInterrupt)


def pipe_identity(pipe):
    fd = pipe.fileno()
    item = os.fstat(fd)
    need(stat.S_ISFIFO(item.st_mode))
    return fd, item.st_dev, item.st_ino


def run_child(stage, materials, host, runtime, terminal_device, progress, case):
    for name, raw in materials.items():
        (stage/name).write_bytes(raw)
    env = ENV | dict(HOME=str(stage), DOTNET_CLI_HOME=str(stage), DOTNET_ROOT=str(host.parent),
                     DOTNET_ROLL_FORWARD="Disable", PATH="/usr/bin:/bin")
    command = [host, "exec", "--fx-version", "10.0.14", stage/(ASSEMBLY+".dll"), "local-paper-stop"]
    command.extend(stage/n for n in FIXTURES)
    mode = {"bufsize": 0} if case else {}
    with subprocess.Popen(command, cwd=stage, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True, **mode) as child:
        original_pipe = child.stdin
        try:
            origin = pipe_identity(original_pipe) if case else None
            raw_opening = read_pipe(child, time.monotonic()+START_SECONDS, opening=True)
            expiration = time.monotonic()+DECISION_SECONDS
            live = preview(raw_opening)
            fd = sys.stdin.fileno()
            if case:
                case.opening(raw_opening+b"\n")
                need(foreground_terminal(fd, sys.stdout.fileno()) == terminal_device)
                need(time.monotonic() < expiration)
            print("SYNTHETIC PAPER ONLY. Scripted Buy B and F1 already occurred.", flush=True)
            print("Current revision 2: entries open. Held 2; reserved buy 2. Buy B partially filled, cancel not pending.", flush=True)
            action = choose(fd, expiration)
            sent = request(live["nonce"], action)
            ipc = sent+b"\n"
            if case:
                case.intent(action, ipc)
                need(child.stdin is original_pipe and pipe_identity(original_pipe) == origin)
                need(len(ipc) <= os.fpathconf(origin[0], "PC_PIPE_BUF"))
            running(child)
            need(foreground_terminal(fd, sys.stdout.fileno()) == terminal_device)
            need(time.monotonic() < expiration)
            # Nothing between this last admission check and the single admitted write
            # except its conservative ambiguity flag. The native deadline is separate.
            progress.attempted = True
            n = os.write(origin[0], ipc) if case else child.stdin.write(ipc)
            need(n == len(ipc))
            original_pipe.close()  # Actual EOF; no re-emission in the recorded mode.
            raw_final = read_pipe(child, time.monotonic()+COLLECTION_SECONDS)
            final = terminal(raw_final, live, action, sent)
            ready_runtime(host, runtime)
        finally:
            if child.poll() is None:
                child.kill()
            if not original_pipe.closed:
                try:
                    original_pipe.close()
                except BrokenPipeError:
                    # A recorded pipe is unbuffered, and it is never retried.
                    pass
            child.wait(timeout=COLLECTION_SECONDS)
            progress.child_reaped = True
    return final, raw_final+b"\n"


def saved_case(pin_value):
    print(f"Local Stop Case terminal envelope SHA-256: {pin_value}", flush=True)


def operate(build, build_pin, host, host_pin, runtime_pin, record=None, *, print_reservation_sha=False):
    progress = StopProgress()
    case = None
    reserving = False
    try:
        terminal_device = foreground_terminal(sys.stdin.fileno(), sys.stdout.fileno())
        materials = inputs(build, build_pin)
        runtime = dict(runtimeHostSha256=host_pin, runtimeInventorySha256=runtime_pin)
        ready_runtime(host, runtime)
        context = nullcontext()
        if record is not None:
            from local_paper_stop_case import reserve
            context = reserve(record, build_pin, host_pin, runtime_pin)
        reserving = record is not None
        with context as case:
            reserving = False
            if case:
                print(f"Local Stop Case {case.id} reserved. This does not establish child start.", flush=True)
                if print_reservation_sha:
                    print(f"Local Stop Case reservation envelope SHA-256: {case.previous}", flush=True)
            try:
                with TemporaryDirectory(prefix=".egm-local-stop-") as workspace:
                    final, native_line = run_child(Path(workspace), materials, host, runtime, terminal_device,
                                                   progress, case)
            except FAILURES:
                if case and not case.failed and not progress.attempted and progress.child_reaped:
                    saved_case(case.no_send())
                raise
            if case:
                saved_case(case.terminal(native_line))
        if final["action"] == "pause":
            print("Pause applied once. Buy B was not canceled; the later fixture fill left 3 held and 1 reserved buy.")
            print("Synthetic terminal revision 10: unresolved exposure, with Buy B still working.")
        else:
            print("Drain applied once. Cancel requested, then confirmed after the later fixture fill.")
            print("Synthetic terminal revision 10: scripted reducing sell filled; 0 held and no working order.")
        print("No brokerage flatness, confirmed protection, or service shutdown safety was established.")
        return 0
    except FAILURES:
        if reserving or (case and case.failed):
            print("Local Stop Case publication unconfirmed. Inspect the saved case; do not retry or assume a result.",
                  file=sys.stderr, flush=True)
            if not progress.attempted:
                return 2
        message = ("Controlled run outcome unknown. A command may have been sent; no automatic retry or rollback."
                   if progress.attempted else "Control not sent by this invocation. No completed synthetic stop result."
                   if record is not None else "Control not sent. No completed synthetic stop result.")
        print(message, file=sys.stderr, flush=True)
        return 2


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("build",type=Path)
    p.add_argument("build_pin")
    p.add_argument("dotnet",type=Path)
    p.add_argument("host_pin")
    p.add_argument("runtime_pin")
    p.add_argument("--record", type=Path, metavar="NEW_CASE_DIR",
                   help="Save one private local synthetic stop case; never overwrite or resume.")
    p.add_argument("--print-reservation-sha", action="store_true",
                   help="Print the committed reservation digest before child launch (requires --record).")
    args=p.parse_args()
    if args.print_reservation_sha and args.record is None:
        p.error("--print-reservation-sha requires --record")
    os.umask(0o077)
    return operate(args.build,args.build_pin,args.dotnet,args.host_pin,args.runtime_pin,args.record,
                   print_reservation_sha=args.print_reservation_sha)


if __name__=="__main__":
    raise SystemExit(main())
