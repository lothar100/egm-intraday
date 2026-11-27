"""Exercise checkpoint recovery feeding the existing headless reader over a real OS pipe."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_snapshot_pipe import FIX, RISK, TIMEOUT, check, enc, framed, sha


def verify(replay, preview, work, evidence=None):
    q, s, p = (FIX / f"synthetic-{name}" for name in ("quotes.jsonl", "risk-scenario.json", "risk-policy.json"))
    receipt = work / "checkpoint.json"
    quote_bytes = q.read_bytes()
    scenario = json.loads(s.read_bytes())
    policy = json.loads(p.read_bytes())
    epoch = "pipe-restored"

    def command(mode, cut=4, label=epoch, age=250):
        extras = (["--after-actions", str(cut)] if mode == "engine-checkpoint" else
                  ["--checkpoint", receipt, "--restart-epoch", label])
        return ["dotnet", replay, mode, q, "--scenario", s, "--policy", p,
                *extras, "--max-quote-age-ms", str(age)]

    def execute(args, **kwargs):
        return subprocess.run(args, capture_output=True, timeout=TIMEOUT, **kwargs)

    def checkpoint(cut):
        result = execute(command("engine-checkpoint", cut=cut))
        check(result.returncode == 0 and not result.stderr and result.stdout.endswith(b"\n"), result)
        receipt.write_bytes(result.stdout)
        return result.stdout

    def compare(cut, completed=True):
        saved = checkpoint(cut)
        report = execute(command("engine-resume"))
        pipe = execute(command("snapshot-resume-pipe"))
        expected_exit = 0 if completed else 1
        check(report.returncode == pipe.returncode == expected_exit, (report, pipe))
        doc = json.loads(report.stdout)
        frames = [doc["restored"], *doc["suffix"]]
        check(pipe.stdout == b"".join(map(framed, frames)) and receipt.read_bytes() == saved,
              "Wire bytes differ from verified restored frame and suffix or the receipt changed")
        check(doc["checkpoint"]["snapshot"]["revision"] == cut and
              doc["checkpoint"]["snapshot"]["epoch"] != epoch and
              all(f["snapshot"]["epoch"] == epoch and f["snapshot"]["runId"] == doc["runId"] and
                  f["snapshot"]["revision"] == i for i, f in enumerate(frames, cut)) and
              not any(f["snapshot"]["state"]["complete"] for f in frames[:-1]) and
              frames[-1]["snapshot"]["state"]["complete"] == completed, "Incorrect frame order or boundary")
        if completed:
            check(pipe.stderr == (f"Snapshot pipe completed at revision {doc['revision']}; risk SHA-256 "
                                  f"{doc['finalRiskReportSha256']}.\n").encode(), pipe.stderr)
        else:
            check(b"faulted after revision " in pipe.stderr and b"risk SHA-256" not in pipe.stderr and
                  doc["finalRiskReportSha256"] is None and doc["fault"] is not None, (doc, pipe.stderr))
        return doc, frames, pipe

    def consumer(run_id):
        return ["dotnet", preview, "--snapshot-stream", run_id]

    def client(result, previous, code, reason, count):
        check(result.returncode == code and result.stdout.count(b"\n") == 1, result)
        report = json.loads(result.stdout)
        snap = previous["snapshot"]
        cursor = report["cursor"]
        check(report["kind"] == "omarchySnapshotPipe" and report["endReason"] == reason and
              report["frames"] == count and report["completeBeforeEnd"] == snap["state"]["complete"] and
              cursor["revision"] == snap["revision"] and cursor["snapshotSha256"] == previous["snapshotSha256"] and
              cursor["status"] == "staleLastKnown" and
              report["views"][1]["cursor"] == cursor and report["views"][-1]["status"] == "unavailable", report)

    def disconnected(args):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            with subprocess.Popen(args, stdout=writer, stderr=subprocess.PIPE) as process:
                os.close(writer)
                writer = None
                _, stderr = process.communicate(timeout=TIMEOUT)
                return process.returncode, stderr
        finally:
            if writer is not None:
                os.close(writer)

    genesis, genesis_frames, _ = compare(0)
    last, last_frames, _ = compare(len(scenario["actions"]))
    standard, frames, pipe = compare(4)
    check(len(genesis_frames) == 13 and len(last_frames) == 2 and len(frames) == 9 and
          all(d["finalRiskReportSha256"] == RISK.decode() for d in (genesis, last, standard)),
          "Cuts changed final risk result or frame count")
    state, paid = [f["snapshot"]["state"] for f in frames[:2]]
    check((state["heldUnits"], state["contingentBuyUnits"], state["potentialUnits"],
           state["workingOrderId"], state["lastAction"]["type"]) == (2, 2, 4, "B", "requestCancel") and
          (paid["heldUnits"], paid["contingentBuyUnits"], paid["potentialUnits"], paid["workingOrderId"],
           paid["lastAction"]["id"]) == (3, 1, 4, "B", "F2"), (state, paid))
    listen = consumer(standard["runId"])
    first = framed(frames[0])
    old_frame = framed(standard["checkpoint"])
    client(execute(listen, input=old_frame + pipe.stdout), standard["checkpoint"], 1, "resetRequired", 2)
    client(execute(listen, input=first + old_frame), frames[0], 1, "resetRequired", 2)

    args = command("snapshot-resume-pipe")
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as producer:
        connected = execute(listen, stdin=producer.stdout)
        producer.stdout.close()
        check(producer.wait(timeout=TIMEOUT) == 0 and producer.stderr.read() == pipe.stderr,
              "Actual pipe producer failed")
    client(connected, frames[-1], 0, "endOfStream", len(frames))
    check(connected.stdout == execute(listen, input=pipe.stdout, env=dict(os.environ, TZ="America/New_York")).stdout and
          pipe.stdout == execute(args, env=dict(os.environ, TZ="America/New_York")).stdout, "Timezone parity")
    closed_code, closed_stderr = disconnected(args)
    check(closed_code == 0 and RISK in closed_stderr, "Closed reader changed the finite replay result")

    def reject(marker, code=1, **options):
        failed = execute(command("snapshot-resume-pipe", **options))
        check(failed.returncode == code and not failed.stdout and marker.lower() in failed.stderr.lower(),
              (marker, failed.returncode, failed.stderr, len(failed.stdout)))

    saved = receipt.read_bytes()
    reject(b"usage: egm.replay snapshot-resume-pipe", 2, label="invalid epoch")
    reject(b"epoch", label=standard["checkpoint"]["snapshot"]["epoch"])
    reject(b"engineCheckpointMismatch", age=251)
    receipt.write_bytes(saved[:-1])
    reject(b"engineCheckpointMismatch")
    receipt.write_bytes(b"{}\n")
    reject(b"invalidEngineCheckpoint")
    receipt.write_bytes(saved)
    alias = work / "snapshot-resume-pipe"
    alias.write_bytes(quote_bytes)
    legacy = execute(["dotnet", replay, alias.name, "--max-quote-age-ms", "250"], cwd=work)
    check(legacy.returncode == 0 and not legacy.stderr and
          sha(legacy.stdout) == "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755",
          "Legacy three-argument filename dispatch")

    q, s, p = (work / name for name in ("quotes", "scenario", "policy"))
    def write_inputs(tape, actions):
        q.write_bytes(tape)
        s.write_bytes(enc(dict(scenario, actions=actions, quoteSha256=sha(tape))))
        p.write_bytes(enc(dict(policy, quoteSha256=sha(tape), scenarioSha256=sha(s.read_bytes()))))

    write_inputs(quote_bytes, scenario["actions"][:4])
    reject(b"engineCheckpointMismatch")
    short, short_frames, opened = compare(4)
    end = short_frames[-1]["snapshot"]["state"]
    check(len(short_frames) == 2 and end["complete"] and
          (end["heldUnits"], end["contingentBuyUnits"], end["potentialUnits"], end["workingOrderId"]) == (2, 2, 4, "B"),
          "True EOF incorrectly flattened an open simulated position")
    client(execute(consumer(short["runId"]), input=opened.stdout), short_frames[-1], 0, "endOfStream", 2)

    write_inputs(quote_bytes + b"{}\n", scenario["actions"])
    fault, fault_frames, faulted = compare(4, completed=False)
    check(len(fault_frames) == 8 and b"revision 11" in faulted.stderr, "Lost valid progress after restart")
    client(execute(consumer(fault["runId"]), input=faulted.stdout), fault_frames[-1], 1, "endOfStream", 8)
    closed_code, closed_stderr = disconnected(command("snapshot-resume-pipe"))
    check(closed_code == 1 and b"faulted after revision 11" in closed_stderr and b"risk SHA-256" not in closed_stderr,
          "Closed reader masked the genuine engine failure")
    q.write_bytes(quote_bytes)
    reject(b"sha256")

    write_inputs(b"{}\n" + quote_bytes, scenario["actions"])
    saved = json.loads(checkpoint(0))
    receipt.write_bytes(enc(dict(saved, afterActions=4)) + b"\n")
    reject(b"engineCheckpointPrefixFault")

    if evidence:
        with evidence.open("xb") as output:
            output.write(connected.stdout)
    print(f"PASS: resumed incremental OS pipe, canonical receipt, explicit epoch, open terminal/fault; SHA-256 {sha(connected.stdout)}")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), Path(temp),
               Path(sys.argv[3]) if len(sys.argv) > 3 else None)
