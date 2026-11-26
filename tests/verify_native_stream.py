"""Headless native stream presentation, stale evidence and close while real stdin remains open."""
from array import array
import fcntl
import json
import os
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import sys
import termios
import time
from tempfile import TemporaryDirectory

from verify_snapshot_pipe import RISK, enc, framed


FIX=Path(__file__).resolve().parents[1]/"fixtures"
REFERENCE="957e777557f9a11332088e3167483ffe0f676453ff85d9d60bf190b223a27a88"


def check(value,error):
    if not value: raise AssertionError(error)


def check_fragmented_frame(command, env, frames, reference):
    # Observe each deliberately short write being drained before sending more.
    # Back-to-back writes alone could be coalesced into a complete read.
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env) as consumer:
        try:
            write_fd = consumer.stdin.fileno()
            queued = array("i", [0])
            deadline = time.monotonic() + 12
            first = frames[0]
            for part in (first[:1], first[1:4], first[4:17]):
                check(os.write(write_fd, part) == len(part), "Short fixture write")
                while True:
                    fcntl.ioctl(write_fd, termios.FIONREAD, queued, True)
                    check(consumer.poll() is None, "Reader exited before the first frame was complete")
                    if queued[0] == 0:
                        break
                    check(time.monotonic() < deadline, "Reader did not consume the partial frame")
                    time.sleep(.01)
            out, err = consumer.communicate(input=first[17:] + b"".join(frames[1:]), timeout=12)
            check(consumer.returncode == 0 and not err and out == reference,
                  "Short header or payload reads changed a canonical native stream")
        finally:
            if consumer.poll() is None:
                consumer.kill()
                consumer.wait(timeout=12)


def verify(replay,preview,root,evidence=None):
    files=[FIX/"synthetic-quotes.jsonl","--scenario",FIX/"synthetic-risk-scenario.json","--policy",FIX/"synthetic-risk-policy.json"]
    env=dict(os.environ,TZ="UTC",LANG="C",XDG_RUNTIME_DIR=str(root))
    for key in ("DISPLAY","WAYLAND_DISPLAY","WAYLAND_SOCKET"): env.pop(key,None)
    def run(args,**kw):
        return subprocess.run(args,capture_output=True,env=kw.pop("env",env),timeout=12,**kw)
    producer=run(["dotnet",replay,"snapshot-pipe",*files,"--max-quote-age-ms","250"])
    check(producer.returncode==0,producer)
    def decode(data):
        parts=[]
        while data:
            n=struct.unpack_from(">I",data)[0]
            check(len(data)>=n+4,"Unexpected producer frame")
            parts.append(data[:n+4]);data=data[n+4:]
        return parts
    frames=decode(producer.stdout)
    current=lambda n: json.loads(frames[n][4:])
    run_id=current(0)["snapshot"]["runId"]
    command=["dotnet",preview,"--native-stream-plan",run_id]
    p=run(command,input=producer.stdout)
    check(p.returncode==0 and not p.stderr,p)
    report=json.loads(p.stdout)
    summary=report["finalPlan"]
    check(report["kind"]=="nativePipeWindowPlans" and report["endReason"]=="endOfStream" and
          report["completeBeforeEnd"] and len(report["updates"])==14,"Native headless stream completion")
    check([x["plan"]["cursor"]["revision"] for x in report["updates"]]==[None,*range(13)] and
          [x["framesRead"] for x in report["updates"]]==list(range(14)),"Native plans failed to follow actual revisions")
    start=report["updates"][0]["plan"]["initialWindows"][1]["body"]
    opening=report["updates"][5]["plan"]
    paper=opening["initialWindows"][1]["body"]
    check("No validated snapshot" in start and "Held units:" not in start and
          "Held units: 2" in paper and "Reserved buy units: 2" in paper and "Working order: B" in paper,
          "Native buffer changed real exposure or invented bootstrap values")
    check("Type: requestCancel" in opening["initialWindows"][2]["body"],"Native detail did not update")
    check(summary["cursor"]["status"]=="staleLastKnown" and summary["cursor"]["revision"]==12 and
          summary["cursor"]["snapshotSha256"]==current(12)["snapshotSha256"] and
          "Stale last-known snapshot" in summary["initialWindows"][1]["body"] and
          "Local input ended: endOfStream" in summary["initialWindows"][1]["body"] and
          "Replay input completed: yes" in summary["initialWindows"][1]["body"] and
          "Live view unavailable" in summary["initialWindows"][3]["body"],
          "EOF rendered fresh or erased last known")
    check(run(command,input=producer.stdout,env=dict(env,TZ="America/New_York")).stdout==p.stdout,"Native plan timezone")
    digest=sha256(p.stdout).hexdigest()
    check(digest==REFERENCE,"Native stream reference digest")
    check_fragmented_frame(command, env, frames, p.stdout)

    for last,reason in [(b"","endOfStream"),(frames[5][:-1],"truncatedPayload"),
                        (struct.pack(">I",2049),"invalidSize")]:
        bad=run(command,input=b"".join(frames[:5])+last)
        d=json.loads(bad.stdout)
        body=d["finalPlan"]["initialWindows"][1]["body"]
        check(bad.returncode==1 and not d["completeBeforeEnd"] and d["endReason"]==reason and
              d["finalPlan"]["cursor"]["snapshotSha256"]==current(4)["snapshotSha256"] and
              "Held units: 2" in body and "Reserved buy units: 2" in body and
              f"Local input ended: {reason}" in body and "Stale last-known snapshot" in body,
              "Native projection dropped the last validated position on stream failure")

    # A restarted producer must not replace a still-attached view. A deliberate fresh
    # attachment presents the restored paper exposure and then the genuine resumed fill.
    engine = ["dotnet", replay]
    age = ["--max-quote-age-ms", "250"]
    checkpoint = run([*engine, "engine-checkpoint", *files, "--after-actions", "4", *age])
    check(checkpoint.returncode == 0 and not checkpoint.stderr, checkpoint)
    receipt = root / "native-stream-restart-receipt"
    with receipt.open("xb") as f:
        f.write(checkpoint.stdout)
    resumed = run([*engine, "engine-resume", *files, "--checkpoint", receipt,
                   "--restart-epoch", "native-restarted", *age])
    check(resumed.returncode == 0 and not resumed.stderr, resumed)
    resume = json.loads(resumed.stdout)
    restored = resume["restored"]
    resumed_frames = [restored, *resume["suffix"]]
    check(resume["checkpoint"] == current(4) and resume["finalRiskReportSha256"] == RISK.decode(),
          "Native restart fixture lost its source checkpoint or canonical outcome")

    old = run(command, input=frames[4] + framed(restored))
    check(old.returncode == 1 and not old.stderr and old.stdout, old)
    rejected = json.loads(old.stdout)
    stale = rejected["finalPlan"]
    stale_body = stale["initialWindows"][1]["body"]
    check(rejected["endReason"] == "resetRequired" and not rejected["completeBeforeEnd"] and
          stale["cursor"] == dict(opening["cursor"], status="staleLastKnown") and
          "Held units: 2" in stale_body and "Reserved buy units: 2" in stale_body and
          "Working order: B" in stale_body and "Local input ended: resetRequired" in stale_body,
          "Old native attachment overwrote or lost the last known unresolved order")

    fresh = run(command, input=b"".join(map(framed, resumed_frames)))
    check(fresh.returncode == 0 and not fresh.stderr and fresh.stdout, fresh)
    attached = json.loads(fresh.stdout)
    plans = [entry["plan"] for entry in attached["updates"]]
    check([plan["cursor"]["revision"] for plan in plans] == [None, *range(4, 13)],
          "A fresh native attachment skipped or replayed revisions before the cut")
    for plan, frame in zip(plans[1:], resumed_frames, strict=True):
        snap = frame["snapshot"]
        check(plan["cursor"] == dict(status="validatedSnapshot", runId=run_id, epoch="native-restarted",
                                     revision=snap["revision"], snapshotSha256=frame["snapshotSha256"]) and
              not plan["controlsAvailable"], "Resumed native projection lost its source or enabled controls")
    restore_body = plans[1]["initialWindows"][1]["body"]
    fill_body = plans[2]["initialWindows"][1]["body"]
    check("Held units: 2" in restore_body and "Reserved buy units: 2" in restore_body and
          "Working order: B" in restore_body and "Type: requestCancel" in plans[1]["initialWindows"][2]["body"] and
          "Held units: 3" in fill_body and "Reserved buy units: 1" in fill_body,
          "Reattached native view lost pending exposure or the first resumed fill")
    ended = attached["finalPlan"]
    end_body = ended["initialWindows"][1]["body"]
    check(attached["completeBeforeEnd"] and attached["endReason"] == "endOfStream" and
          ended["cursor"] == dict(plans[-1]["cursor"], status="staleLastKnown") and
          "Stale last-known snapshot" in end_body and "Replay input completed: yes" in end_body,
          "Resumed native display remained fresh or erased completed evidence at EOF")

    # Resume a separately pinned fixture whose final quote is malformed. The engine
    # reports the fault; the view receives one genuine frame and then incomplete EOF.
    quotes = root / "restart-fault-quotes.jsonl"
    scenario = root / "restart-fault-scenario.json"
    policy = root / "restart-fault-policy.json"
    quote_bytes = files[0].read_bytes() + b"{}\n"
    quote_pin = sha256(quote_bytes).hexdigest()
    scenario_data = json.loads(files[2].read_bytes())
    scenario_bytes = enc(dict(scenario_data, quoteSha256=quote_pin, actions=scenario_data["actions"][:4]))
    policy_bytes = enc(dict(json.loads(files[4].read_bytes()), quoteSha256=quote_pin,
                            scenarioSha256=sha256(scenario_bytes).hexdigest()))
    for path, raw in ((quotes, quote_bytes), (scenario, scenario_bytes), (policy, policy_bytes)):
        with path.open("xb") as f:
            f.write(raw)
    fault_inputs = [quotes, "--scenario", scenario, "--policy", policy]
    cut = run([*engine, "engine-checkpoint", *fault_inputs, "--after-actions", "4", *age])
    check(cut.returncode == 0 and not cut.stderr, cut)
    fault_receipt = root / "native-stream-fault-receipt"
    with fault_receipt.open("xb") as f:
        f.write(cut.stdout)
    failed = run([*engine, "engine-resume", *fault_inputs, "--checkpoint", fault_receipt,
                  "--restart-epoch", "native-fault-restarted", *age])
    check(failed.returncode == 1 and b"faulted after checkpoint" in failed.stderr and failed.stdout, failed)
    fault = json.loads(failed.stdout)
    fault_frame = fault["restored"]
    fault_run = fault_frame["snapshot"]["runId"]
    check(fault_run != run_id and fault["runStatus"] == "faulted" and fault["revision"] == 4 and
          fault["observerStale"] and not fault["suffix"] and fault["finalRiskReportSha256"] is None,
          "Malformed quote did not produce a distinct, unfinished restart fixture")
    interrupted = run([*command[:-1], fault_run], input=framed(fault_frame))
    check(interrupted.returncode == 1 and not interrupted.stderr and interrupted.stdout, interrupted)
    notice = json.loads(interrupted.stdout)
    check([entry["plan"]["cursor"]["revision"] for entry in notice["updates"]] == [None, 4] and
          notice["endReason"] == "endOfStream" and not notice["completeBeforeEnd"],
          "Fresh attachment fabricated progress or completion after the restart fault")
    known = notice["finalPlan"]
    known_body = known["initialWindows"][1]["body"]
    check(known["cursor"] == dict(status="staleLastKnown", runId=fault_run, epoch="native-fault-restarted",
                                  revision=4, snapshotSha256=fault_frame["snapshotSha256"]) and
          not known["controlsAvailable"] and "Held units: 2" in known_body and
          "Reserved buy units: 2" in known_body and "Working order: B" in known_body and
          "Local input ended: endOfStream" in known_body and "Replay input completed: no" in known_body,
          "Incomplete native EOF lost the restored order or presented it as complete")

    # The same four actions with a valid tape finish with a working paper order, not a flat book.
    open_scenario, open_policy = root / "open-scenario.json", root / "open-policy.json"
    open_scenario.write_bytes(enc(dict(scenario_data, actions=scenario_data["actions"][:4])))
    open_policy.write_bytes(enc(dict(json.loads(files[4].read_bytes()),
                                     scenarioSha256=sha256(open_scenario.read_bytes()).hexdigest())))
    open_inputs = [files[0], "--scenario", open_scenario, "--policy", open_policy]
    cut = run([*engine, "engine-checkpoint", *open_inputs, "--after-actions", "4", *age])
    check(cut.returncode == 0 and not cut.stderr, cut)
    open_receipt = root / "native-stream-open-receipt"
    open_receipt.write_bytes(cut.stdout)
    completed = run([*engine, "engine-resume", *open_inputs, "--checkpoint", open_receipt,
                     "--restart-epoch", "native-open-restarted", *age])
    check(completed.returncode == 0 and not completed.stderr, completed)
    result = json.loads(completed.stdout)
    check(result["runStatus"] == "completed" and result["revision"] == 5 and
          len(result["suffix"]) == 1, "Open restart did not reach its terminal frame")
    open_frames = [result["restored"], *result["suffix"]]
    open_run = open_frames[0]["snapshot"]["runId"]
    projected = run([*command[:-1], open_run], input=b"".join(map(framed, open_frames)))
    check(projected.returncode == 0 and not projected.stderr, projected)
    display = json.loads(projected.stdout)
    open_plans = [entry["plan"] for entry in display["updates"]]
    check([plan["cursor"]["revision"] for plan in open_plans] == [None, 4, 5] and
          display["endReason"] == "endOfStream" and display["completeBeforeEnd"],
          "Native view lost completion for the open restart")
    for plan,frame,status,complete in zip(
            [*open_plans[1:], display["finalPlan"]], [*open_frames, open_frames[-1]],
            ["validatedSnapshot", "validatedSnapshot", "staleLastKnown"], ["no", "yes", "yes"], strict=True):
        body = plan["initialWindows"][1]["body"].splitlines()
        check(plan["cursor"] == dict(status=status, runId=open_run, epoch="native-open-restarted",
                                     revision=frame["snapshot"]["revision"], snapshotSha256=frame["snapshotSha256"]) and
              not plan["controlsAvailable"] and all(line in body for line in (
                  "Held units: 2", "Reserved buy units: 2", "Potential units: 4 / cap 4", "Working order: B",
                  f"Replay input completed: {complete}")), "Native completion hid exposure or changed attachment")

    r=run(["dotnet",preview,"--gtk-stream",run_id],input=frames[0])
    check(r.returncode==3 and not r.stdout and b"no GTK initialization" in r.stderr,
          "Headless native stream attempted a display")

    # The actual worker reaches a second-read boundary while the writer stays open. Do not signal EOF
    # or release another frame; a close implementation waiting on stdin cannot pass this check.
    with subprocess.Popen(command+["--close-check"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,env=env) as client:
        client.stdin.write(frames[4]);client.stdin.flush()
        try:
            check(client.wait(timeout=12)==0,"Worker blocked preview close while a writer kept stdin open")
            r,stderr=client.stdout.read(),client.stderr.read()
        finally:
            if client.poll() is None: client.kill()
            client.stdin.close()
        check(not stderr,stderr)
    cancelled=json.loads(r)
    before,after=cancelled["before"],cancelled["after"]
    check(cancelled["kind"]=="nativePipeCancellationCheck" and before["readPending"] and before["frames"]==1 and
          before["projection"]["cursor"]["status"]=="validatedSnapshot" and before["endReason"] is None and
          after["frames"]==before["frames"] and after["version"]==before["version"]+1 and
          not after["readPending"] and after["endReason"]=="cancelled" and
          dict(after["projection"]["cursor"],status="validatedSnapshot")==before["projection"]["cursor"] and
          after["projection"]["state"]==before["projection"]["state"] and
          "Local input ended: cancelled" in cancelled["plan"]["initialWindows"][1]["body"],
          "Close failed to suppress updates while preserving stale data")
    if evidence:
        with evidence.open("xb") as f: f.write(p.stdout)
        with evidence.with_name("native-stream-close.json").open("xb") as f: f.write(r)
    print(f"PASS: actual and fragmented frames update native plans; stale EOF/failure and checkpoint reattachment with success and late fault; a pending stdin read did not block close; SHA-256 {digest}")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True),Path(d),
               Path(sys.argv[3]) if len(sys.argv)>3 else None)
