"""Linux process-loss proof: the original fictional rule decision, one joint slot, no real control."""
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "tests/support/command_loss_worker.py"
PROJECT = ROOT / "tests/hosts/CommandLossHost/CommandLossHost.csproj"
TRUST = ROOT / "fixtures/synthetic-command-trust-v1.json"
REQUESTS = ROOT / "fixtures/synthetic-command-requests-v1.json"
MAIN = "lost-ack-and-immutable-identity"
SLOT = "joint-state.json"
MEMBERS = ["Egm.Replay.deps.json", "Egm.Replay.dll", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll"]
DENIED = b'{"outcome":"requestUnavailable","receipt":null}\n'
SCOPE = "one-lab"
release, reports = Path(sys.argv[1]).resolve(strict=True).parent, Path(sys.argv[2]).resolve(strict=True)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def wire(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()


def checked(args, *, env=None):
    p = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    assert not p.returncode, (args, p.stdout, p.stderr)


def receipt(raw, cmd, action, stage):
    body = dict(commandId=cmd, action=action, target="paper-lab-a", mode="syntheticPaper",
                appliedEpoch=4, appliedRevision=8, stage=stage)
    actual = json.loads(raw)
    assert set(actual) == {"outcome", "receipt"} and actual["outcome"] == "receiptObserved"
    assert actual["receipt"]["result"] == body, actual
    assert actual["receipt"]["receiptSha256"] == sha(wire(dict(domain="egm-synthetic-command-receipt-v1", body=body)))
    return actual["receipt"]


def killed_at(args, store, cut, expected_slot, pending_bytes):
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        until = time.monotonic() + 25
        while time.monotonic() < until:
            pid, status = os.waitpid(proc.pid, os.WUNTRACED | os.WNOHANG)
            if pid:
                assert os.WIFSTOPPED(status) and os.WSTOPSIG(status) == signal.SIGSTOP, (cut, status)
                break
            time.sleep(.02)
        else:
            raise AssertionError(f"No real child STOP at {cut}")
        assert not select.select([proc.stdout, proc.stderr], [], [], 0)[0], "Premature response or diagnostic"
        assert (store / SLOT).read_bytes() == expected_slot
        pending = list(store.glob(".command-pending-*"))
        if pending_bytes is None:
            assert not pending
        else:
            assert len(pending) == 1 and pending[0].read_bytes() == pending_bytes
        os.kill(proc.pid, signal.SIGKILL)
        stdout, stderr = proc.communicate(timeout=10)
        assert proc.returncode == -signal.SIGKILL and stdout == stderr == b""
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            proc.communicate(timeout=10)


assert sys.platform.startswith("linux")
with TemporaryDirectory(prefix="egm-command-loss-proof-") as label:
    tmp = Path(label)
    empty = tmp / "empty"
    empty.mkdir()
    conf = tmp / "nuget.config"
    conf.write_text("<configuration><packageSources><clear/></packageSources><auditSources><clear/></auditSources></configuration>")
    build = tmp / "host-build"
    env = dict(os.environ, NUGET_PACKAGES=str(tmp / "packages"), DOTNET_CLI_HOME=str(tmp / "home"),
               DOTNET_CLI_USE_MSBUILD_SERVER="0", DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1",
               DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
    checked(["dotnet", "restore", str(PROJECT), "--artifacts-path", str(build), "--configfile", str(conf),
             "--source", str(empty), "-p:NuGetAudit=false"], env=env)
    checked(["dotnet", "build", str(PROJECT), "--no-restore", "--configuration", "Release", "--warnaserror",
             "--artifacts-path", str(build), "-p:UseSharedCompilation=false"], env=env)
    host = build / "bin/CommandLossHost/release/CommandLossHost.dll"
    pin = sha("".join(f"{sha((release / name).read_bytes())}  {name}\n" for name in MEMBERS).encode())

    def worker(store, cut, *, case=MAIN, scope=SCOPE, stop="none", release_pin=pin, trust=TRUST, requests=REQUESTS):
        return [sys.executable, str(WORKER), str(host), str(release), release_pin, str(trust), str(requests),
                str(store), scope, case, cut, stop]

    def call(store, cut, *, status=0, **opts):
        p = subprocess.run(worker(store, cut, **opts), stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        assert p.returncode == status, (cut, p.stdout, p.stderr)
        assert (not p.stdout and p.stderr) if status else (p.stdout and not p.stderr), (cut, p.stdout, p.stderr)
        return p.stdout

    def init(name, *, case=MAIN):
        store = tmp / name
        assert call(store, "enroll", case=case) == b'{"outcome":"initialized","receipt":null}\n'
        return store

    normal = init("normal")
    genesis = (normal / SLOT).read_bytes()
    opened = json.loads(genesis)
    assert (opened["epoch"], opened["revision"], opened["stage"], opened["origin"], opened["record"]) == (4, 7, "open", None, None)
    assert call(normal, "capture-01") == DENIED and (normal / SLOT).read_bytes() == genesis
    first = call(normal, "capture-03")
    first_receipt = receipt(first, "pause-original", "pause", "pauseRequested")
    applied = (normal / SLOT).read_bytes()
    committed = json.loads(applied)
    assert (committed["epoch"], committed["revision"], committed["stage"], committed["origin"],
            committed["record"]["receipt"]) == (4, 8, "pauseRequested", "capture-03", first_receipt)
    assert call(normal, "capture-05") == first and (normal / SLOT).read_bytes() == applied
    # Same incoming projection for a revoked/foreign/etc. caller whether or not ID exists.
    pre = init("kill-before")
    assert call(pre, "capture-05") == DENIED  # Known valid retry with stale revision cannot create a fresh effect.
    killed_at(worker(pre, "capture-03", stop="before-replace"), pre, "before-replace", genesis, applied)
    assert call(pre, "capture-05") == DENIED and (pre / SLOT).read_bytes() == genesis
    assert call(pre, "capture-03") == first and (pre / SLOT).read_bytes() == applied
    assert call(pre, "capture-05") == first

    post = init("kill-after")
    killed_at(worker(post, "capture-03", stop="after-sync"), post, "after-sync", applied, None)
    assert call(post, "capture-05") == first
    assert call(post, "capture-05") == first and (post / SLOT).read_bytes() == applied

    loser = init("denied-no-receipt")
    for cut in ("capture-02", "capture-06", "capture-07", "capture-08", "capture-17", "capture-18", "capture-19"):
        # The changed immutable ID rows might be valid as free-standing fixture operations, but the
        # closed transaction lanes never treat such later rows as an alternative original origin.
        assert call(loser, cut) == call(post, cut) == DENIED
    assert (loser / SLOT).read_bytes() == genesis and (post / SLOT).read_bytes() == applied

    def race(store, cuts):
        pair = []
        try:
            for cut in cuts:
                pair.append(subprocess.Popen(worker(store, cut), stdin=subprocess.DEVNULL,
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE))
            outputs = []
            for proc in pair:
                stdout, stderr = proc.communicate(timeout=25)
                assert proc.returncode == 0 and not stderr
                outputs.append(stdout)
            return outputs
        finally:
            for proc in pair:
                if proc.returncode is None:
                    proc.kill()
                    proc.communicate(timeout=10)

    # Exact concurrent retries get identical bytes; distinct same-revision origins have one winner.
    same = init("concurrent-exact")
    assert race(same, ("capture-03", "capture-03")) == [first, first]
    assert (same / SLOT).read_bytes() == applied

    rival = init("concurrent-rivals")
    cmds = ("capture-03", "capture-04")
    outs = race(rival, cmds)
    assert outs.count(DENIED) == 1
    winning = next(i for i,x in enumerate(outs) if x != DENIED)
    winner_bytes = (rival / SLOT).read_bytes()
    assert call(rival, cmds[winning]) == outs[winning]
    assert call(rival, cmds[1-winning]) == DENIED and (rival / SLOT).read_bytes() == winner_bytes
    assert json.loads(winner_bytes)["revision"] == 8
    drain = init("drain-wins")
    drain_reply = call(drain, "capture-04")
    drain_receipt = receipt(drain_reply, "stale-drain", "drain", "drainRequested")
    assert call(drain, "capture-04") == drain_reply and call(drain, "capture-03") == DENIED

    # Delivery failure is not a reason to roll back the already synced transaction.
    if Path("/dev/full").exists():
        failed_delivery = init("receipt-delivery-fails")
        with open("/dev/full", "wb") as sink:
            result = subprocess.run(worker(failed_delivery, "capture-03"), stdin=subprocess.DEVNULL,
                                    stdout=sink, stderr=subprocess.PIPE, timeout=25)
        assert result.returncode == 1 and b"could not deliver its response" in result.stderr
        assert (failed_delivery / SLOT).read_bytes() == applied and call(failed_delivery, "capture-05") == first

    def parity(case, family, denied_cuts, original="capture-01", permitted=None):
        staged = init(f"{family}-exists", case=case)
        absent = init(f"{family}-absent", case=case)
        opening = (absent / SLOT).read_bytes()
        sent = call(staged, original, case=case)
        if permitted is not None:
            assert call(staged, permitted, case=case) == sent
        committed_bytes = (staged / SLOT).read_bytes()
        assert json.loads(committed_bytes)["revision"] == 8
        for cut in denied_cuts:
            assert call(staged, cut, case=case) == call(absent, cut, case=case) == DENIED
        assert (staged / SLOT).read_bytes() == committed_bytes and (absent / SLOT).read_bytes() == opening

    parity("untrusted-provenance-and-missing-grant", "non-auth", ["capture-02", "capture-03", "capture-04",
               "capture-05", "capture-06", "capture-07", "capture-08", "capture-09", "capture-10"])
    for case in ("grant-expiry", "confirmation-expiry", "grant-revocation", "confirmation-revocation"):
        parity(case, case, ["capture-04", "capture-05"], original="capture-02", permitted="capture-03")
    parity("epoch-rollover-no-rebind", "old-epoch", ["capture-03", "capture-04", "capture-07", "capture-08"],
           permitted="capture-02")

    invalid = init("invalid")
    slot = invalid / SLOT
    wrong = dict(committed, revision=9)
    for raw in (applied[:-1], wire(wrong), applied+b"\n", b"", bytes(4097)):
        slot.write_bytes(raw)
        call(invalid, "capture-03", status=1)
        assert slot.read_bytes() == raw
    slot.unlink()
    call(invalid, "capture-03", status=1)
    call(invalid, "enroll", status=1)
    assert not slot.exists()
    slot.write_bytes(applied)
    call(invalid, "capture-03", status=1, scope="different-lab")
    call(invalid, "capture-03", status=1, release_pin="0" * 64)
    changed = tmp / "mutated.json"
    changed.write_bytes(REQUESTS.read_bytes()+b"\n")
    call(invalid, "capture-03", status=1, requests=changed)
    changed.write_bytes(TRUST.read_bytes()+b"\n")
    call(invalid, "capture-03", status=1, trust=changed)
    (invalid / ".command-lab.lock").unlink()
    call(invalid, "capture-05", status=1)
    assert slot.read_bytes() == applied
    witness = dict(schemaVersion=1, kind="syntheticCommandReceiptProcessLoss", syntheticOnly=True,
                   actualAuthenticationChecked=False, actualCommandsSent=0, externalEffectsMade=False,
                   openingRevision=7, committedRevision=8, beforePublicationUnchanged=True,
                   durableCommitBeforeLostAcknowledgment=True, processLossObserved=True,
                   originalReceipt=first_receipt, alternateDrainReceipt=drain_receipt,
                   sameRevisionRivalCommittedExactlyOne=True, deniedProjectionIndependentOfStoredReceipt=True,
                   committedStateAndReceiptShareSlot=True, powerLossDurabilityVerified=False,
                   externalExactlyOnceVerified=False)
    data = wire(witness)+b"\n"
    assert sha(data) == "9546802aae5b55845971fac226a3299b679ea442035793221fd514cee302e510"
    (reports / "synthetic-command-receipt-loss.json").write_bytes(data)
    print("PASS: same running OS process loss before replace and after fsync, immutable exact retry, scoped non-disclosure, races, no real authority.")
    print(f"Canonical fictional receipt-process-loss proof SHA-256 {sha(data)}.")
