"""Use independent producer/checkpoint evidence with the actual local preview across explicit epochs."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

from verify_snapshot_pipe import FIX, RISK, TIMEOUT, check, enc, framed, sha

CUT4 = "b721a4f8043c2f525b8751f1562b3ee265754b66825b0b7ed3c365295e800c0c"

FAULT_CUT4 = "116db1a984d38d56805d920d34f59cf7d80d1ea1d3e57c340be5fd28d63de42b"

def verify(replay, preview, work):
    quotes, scenario, policy = [FIX / p for p in
        ("synthetic-quotes.jsonl", "synthetic-risk-scenario.json", "synthetic-risk-policy.json")]
    env = dict(os.environ, XDG_RUNTIME_DIR=str(work), TZ="UTC")
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        env.pop(key, None)

    def execute(args):
        return subprocess.run(args, capture_output=True, env=env, timeout=TIMEOUT)

    def authority(case, q, s, p, succeeded):
        fixture = [q, "--scenario", s, "--policy", p]
        def cmd(mode, *extra):
            return ["dotnet", replay, mode, *fixture, *extra, "--max-quote-age-ms", "250"]
        receipt = execute(cmd("engine-checkpoint", "--after-actions", "4"))
        check(receipt.returncode == 0 and not receipt.stderr, receipt)
        checkpoint = json.loads(receipt.stdout)
        receipt_path = work / f"{case}-checkpoint.json"
        receipt_path.write_bytes(receipt.stdout)
        epoch = f"native-{case}-restarted"
        opts = ["--checkpoint", receipt_path, "--restart-epoch", epoch]
        inspection = execute(cmd("engine-inspect-checkpoint", "--checkpoint", receipt_path))
        check(inspection.returncode == 0 and not inspection.stderr, inspection)
        old = json.loads(inspection.stdout)["checkpoint"]
        run = old["snapshot"]["runId"]
        pin = checkpoint["snapshotSha256"]
        check(old["snapshotSha256"] == pin and old["snapshot"]["revision"] == 4 and
              old["snapshot"]["epoch"] == checkpoint["verificationEpoch"], "Independent pin mismatch")

        result = execute(cmd("engine-resume", *opts))
        check(result.returncode == (0 if succeeded else 1), result)
        report = json.loads(result.stdout)
        check(report["checkpoint"] == old and report["runId"] == run and
              report["runStatus"] == ("completed" if succeeded else "faulted") and
              report["finalRiskReportSha256"] == (RISK.decode() if succeeded else None) and
              (report["fault"] is None) == succeeded, report)
        frames = [report["restored"], *report["suffix"]]
        check([x["snapshot"]["revision"] for x in frames] == list(range(4, (12 if succeeded else 11) + 1)), report)
        check(all(x["snapshot"]["epoch"] == epoch and x["snapshot"]["runId"] == run for x in frames) and
              dict(frames[0]["snapshot"], epoch=old["snapshot"]["epoch"]) == old["snapshot"],
              "Restart did not restore the exact held/reserved cut")
        check(sum(x["snapshot"]["state"]["complete"] for x in frames) == int(succeeded), frames)
        return old, epoch, cmd("snapshot-resume-pipe", *opts), frames, receipt_path, receipt.stdout

    def consume_status(producer, succeeded):
        expected = 0 if succeeded else 1
        code = producer.wait(timeout=TIMEOUT)
        diag = producer.stderr.read()
        check(code == expected, (code,diag))
        if succeeded:
            check(diag == b"Snapshot pipe completed at revision 12; risk SHA-256 " + RISK + b".\n", diag)
        else:
            check(b"faulted after revision 11:" in diag and b"risk SHA-256" not in diag, diag)
        return dict(exitCode=code, revision=12 if succeeded else 11,
                    canonicalRiskSha256=RISK.decode() if succeeded else None)

    @contextmanager
    def launch(old, epoch, paced=False, pin=None, gtk=False):
        a,b=os.pipe()
        c,d=os.pipe()
        files=[a,b,c,d]
        try:
            snap=old["snapshot"]
            mode="--gtk-local-restart" if gtk else "--native-restart-plan"
            command=["dotnet",preview,mode,snap["runId"],snap["epoch"],epoch,
                     pin or old["snapshotSha256"],str(a),str(c),*(["--paced"] if paced else [])]
            with subprocess.Popen(command, pass_fds=(a,c), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, bufsize=0, env=env) as viewer:
                os.close(a);files.remove(a)
                os.close(c);files.remove(c)
                with os.fdopen(b, "wb", buffering=0) as initial, os.fdopen(d, "wb", buffering=0) as replacement:
                    files.remove(b);files.remove(d)
                    try:
                        yield viewer, initial, replacement
                    finally:
                        if viewer.poll() is None:
                            viewer.kill();viewer.wait(timeout=TIMEOUT)
        finally:
            for fd in files: os.close(fd)

    def take(viewer, stage):
        check(select.select([viewer.stdout], [], [], TIMEOUT)[0], f"Missing {stage}")
        raw=viewer.stdout.readline()
        check(raw, f"Exited before {stage}")
        value=json.loads(raw)
        check(value["stage"] == stage and value["authorityOutcome"] == "notObserved", value)
        return value

    def cursor(report, frame, status):
        x=frame["snapshot"]
        want=dict(status=status,runId=x["runId"],epoch=x["epoch"],revision=x["revision"],
                  snapshotSha256=frame["snapshotSha256"])
        plan=report["plan"]
        check(plan["cursor"] == report["value"]["projection"]["cursor"] == want and not plan["controlsAvailable"], report)
        check([w["role"] for w in plan["initialWindows"]] == ["explorer","paper","detail","liveDisabled"], plan)
        lines=plan["initialWindows"][1]["body"].splitlines()
        state=x["state"]
        check(f'Held units: {state["heldUnits"]}' in lines and
              f'Reserved buy units: {state["contingentBuyUnits"]}' in lines and
              f'Replay input completed: {"yes" if state["complete"] else "no"}' in lines, report)

    def predecessor(viewer, writer, old, data=None):
        init=take(viewer,"initial")
        check(init["refused"] and init["value"]["readPending"] and init["plan"]["cursor"]["status"] == "noSnapshot", init)
        writer.write(framed(old) if data is None else data)
        writer.close()
        end=take(viewer,"predecessorEnd")
        cursor(end,old,"staleLastKnown")
        return end

    def arm(viewer, old, end):
        result=take(viewer,"armed")
        cursor(result,old,"staleLastKnown")
        check(result["refused"] and result["value"]["frames"] == 0 and
              result["value"]["version"] == end["value"]["version"] + 1, result)
        return result

    def terminal(viewer, last, complete, reason, count):
        result=take(viewer,"terminal")
        cursor(result,last,"staleLastKnown")
        check(result["observedComplete"] == complete and result["value"]["endReason"] == reason and
              result["value"]["frames"] == count, result)
        check(viewer.wait(timeout=TIMEOUT) == (0 if complete else 1) and not viewer.stderr.read(), result)
        return result

    canonical=authority("canonical",quotes,scenario,policy,True)
    q,s,p=[work / name for name in ("fault-quotes","fault-scenario","fault-policy")]
    q.write_bytes(quotes.read_bytes()+b"{}\n")
    s.write_bytes(enc(dict(json.loads(scenario.read_bytes()),quoteSha256=sha(q.read_bytes()))))
    p.write_bytes(enc(dict(json.loads(policy.read_bytes()),quoteSha256=sha(q.read_bytes()),scenarioSha256=sha(s.read_bytes()))))
    faulty=authority("fault",q,s,p,False)
    check(canonical[0]["snapshotSha256"] == CUT4 and faulty[0]["snapshotSha256"] == FAULT_CUT4 and
          faulty[0]["snapshot"]["runId"] != canonical[0]["snapshot"]["runId"], "Distinguish independently pinned runs")

    def paced_read(reader, count):
        deadline=time.monotonic()+TIMEOUT
        payload=bytearray()
        while len(payload)<count:
            left=max(0,deadline-time.monotonic())
            check(select.select([reader],[],[],left)[0],"Authority stalled before a paced boundary")
            piece=os.read(reader.fileno(),count-len(payload))
            if not piece: break
            payload.extend(piece)
        return bytes(payload)

    def actual(case, succeeded, paced=False):
        old,epoch,command,frames,receipt,saved=case
        with launch(old,epoch,paced) as (viewer, initial, replacement):
            before=predecessor(viewer,initial,old)
            armed=arm(viewer,old,before)
            stages=dict(predecessor=before,armed=armed)
            with subprocess.Popen(command, stdout=subprocess.PIPE if paced else replacement,
                                  stderr=subprocess.PIPE, env=env, bufsize=0) as engine:
                try:
                    if paced:
                        for i,expected in enumerate(frames):
                            header=paced_read(engine.stdout,4)
                            check(header == struct.pack(">I",len(enc(expected))), "Producer did not emit the pinned framing")
                            block=header+paced_read(engine.stdout,len(enc(expected)))
                            check(block == framed(expected), "Producer did not emit the pinned frame")
                            check(replacement.write(block) == len(block), "Short preview write")
                            if i<2:
                                name=["continuity","advancement"][i]
                                stage=take(viewer,name)
                                cursor(stage,expected,"validatedSnapshot")
                                check(stage["value"]["readPending"] and stage["value"]["endReason"] is None, stage)
                                stages[name]=stage
                        check(paced_read(engine.stdout,1) == b"", "Unexpected authority suffix")
                    replacement.close()
                    outcome=consume_status(engine,succeeded)
                finally:
                    if engine.poll() is None:
                        engine.kill();engine.wait(timeout=TIMEOUT)
            stages["terminal"]=terminal(viewer,frames[-1],succeeded,"endOfStream",len(frames))
            check(receipt.read_bytes() == saved, "Producer mutated checkpoint receipt")
            return dict(viewer=stages,authority=outcome)

    paced=actual(canonical,True,paced=True)
    unpaced=actual(canonical,True)
    fault=actual(faulty,False)
    cut,fresh=canonical[3][:2]
    check([f["snapshot"]["state"]["heldUnits"] for f in (cut,fresh)] == [2,3] and
          [f["snapshot"]["state"]["contingentBuyUnits"] for f in (cut,fresh)] == [2,1],
          "Fixture did not show real restored exposure and resumed fill")

    old,epoch,_,frames,_,_=canonical
    def forged(frame, **changes):
        snapshot=dict(frame["snapshot"], **changes)
        return framed(dict(snapshot=snapshot,snapshotSha256=sha(enc(snapshot))))

    def refused_input(payload, shown, reason, count):
        with launch(old,epoch) as (viewer,initial,replacement):
            before=predecessor(viewer,initial,old)
            arm(viewer,old,before)
            replacement.write(payload)
            replacement.close()
            return terminal(viewer,shown,False,reason,count)

    altered=dict(cut["snapshot"]["state"],heldUnits=1,contingentBuyUnits=3)
    failures=dict(
        wrongEpoch=refused_input(framed(old)+framed(cut),old,"resetRequired",1),
        wrongRun=refused_input(forged(cut,runId="a"*64)+framed(cut),old,"resetRequired",1),
        wrongCut=refused_input(framed(fresh)+framed(cut),old,"restartContinuityMismatch",1),
        unexpectedState=refused_input(forged(cut,state=altered)+framed(cut),old,"restartContinuityMismatch",1),
        truncated=refused_input(framed(cut)[:-1],old,"truncatedPayload",0),
        rollback=refused_input(framed(cut)+framed(fresh)+framed(cut),fresh,"olderRevision",3),
        conflict=refused_input(framed(cut)+forged(cut,state=altered),cut,"invalid",2),
        invalidAfterComplete=refused_input(b"".join(map(framed,frames))+struct.pack(">I",2049),
                                          frames[-1],"invalidSize",len(frames)),
        changedSource=refused_input(forged(cut,state=dict(cut["snapshot"]["state"],quoteSha256="a"*64)),
                                    old,"restartContinuityMismatch",1),
    )

    # Even an independently selected complete frame, empty first stream, or wrong old pin
    # does not authorize crossing epochs. Only an incomplete exact predecessor may arm.
    last=frames[-1]["snapshot"]
    last_old=dict(last,epoch=old["snapshot"]["epoch"])
    terminal_old=dict(snapshot=last_old,snapshotSha256=sha(enc(last_old)))
    forbidden=[(old, "a"*64, framed(old), "endOfStream"),(terminal_old,None,framed(terminal_old),"endOfStream"),
               (old,None,framed(old)+struct.pack(">I",2049),"invalidSize"),(old,None,b"","endOfStream")]
    for candidate,pin,data,reason in forbidden:
        with launch(candidate,epoch,pin=pin) as (viewer,initial,replacement):
            take(viewer,"initial")
            initial.write(data);initial.close()
            prior=take(viewer,"predecessorEnd")
            stop=take(viewer,"notArmed")
            check(prior["value"]["endReason"] == reason and not stop["observedComplete"] and
                  viewer.wait(timeout=TIMEOUT) == 1 and not viewer.stderr.read(), stop)
    with launch(old,epoch,gtk=True) as (viewer,_,_):
        out,err=viewer.communicate(timeout=TIMEOUT)
        check(viewer.returncode == 3 and not out and b"no GTK initialization" in err, (out,err))

    return dict(schemaVersion=1,kind="nativeRestartAttachment",paced=paced,unpaced=unpaced,lateFault=fault,
                negative={k:v["value"]["endReason"] for k,v in failures.items()},blockedPredecessors=len(forbidden))

if __name__ == "__main__":
    replay,preview=map(lambda v:Path(v).resolve(strict=True),sys.argv[1:3])
    with TemporaryDirectory() as temp:
        report=verify(replay,preview,Path(temp))
    result=enc(report)+b"\n"
    if len(sys.argv)>3:
        with Path(sys.argv[3]).open("xb") as output:output.write(result)
    print("PASS: explicit pinned predecessor and successor, paced actual cut/fill, independent normal and fault authority evidence; SHA-256",sha(result))
