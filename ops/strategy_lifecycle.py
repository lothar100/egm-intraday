"""Keep one local synthetic strategy lifecycle: a sealed cohort plus one verified evidence attachment."""
import argparse
import base64
from contextlib import contextmanager
import errno
import fcntl
import os
from pathlib import Path
import re
import stat
import sys
from uuid import uuid4

from dot_restart_rehearsal import bounded, require, sha, strict_json, sync_dir
from record_paper_session import write_synced
import strategy_batch as batch

GENESIS, ATTACH, LOCK = "0000-genesis.json", "0001-evidence.json", ".writer.lock"
PENDING = re.compile(r"\.pending-[a-f0-9]{32}\Z")
DIR_ENTRIES, GENESIS_LIMIT, ATTACH_LIMIT = 32, 256 << 10, 512 << 10


def enc(x):
    return base64.b64encode(x).decode("ascii")


def dec(value, limit):
    require(type(value) is str and 0 < len(value) <= 4*((limit+2)//3), "Invalid evidence encoding")
    raw = base64.b64decode(value, validate=True)
    require(enc(raw) == value and 0 < len(raw) <= limit, "Invalid canonical evidence bytes")
    return raw


def command(op, request, seal_pin, head, ledger_pin=None):
    require(batch.tag(request) and batch.hexpin(seal_pin), "Invalid request identity or external seal pin")
    if op == "attach":
        require(batch.hexpin(head) and batch.hexpin(ledger_pin), "Invalid external head or ledger pin")
    else:
        require(head is None and ledger_pin is None, "Genesis expects an empty journal")
    return dict(operation=op, requestId=request, sealSha256=seal_pin, expectedHeadSha256=head, ledgerSha256=ledger_pin)


def envelope(which, cmd, artifact, report=None):
    if which == GENESIS:
        return batch.wire(dict(schemaVersion=1, kind="syntheticStrategyGenesis", revision=0,
                               command=cmd, sealBase64=enc(artifact)))
    return batch.wire(dict(schemaVersion=1, kind="syntheticStrategyEvidenceAttach", revision=1, command=cmd,
                           ledgerBase64=enc(artifact), scorerReportBase64=None if report is None else enc(report)))


def directory(path, create=False):
    require(path.name not in ("", ".", ".."), "Choose a private journal directory")
    path = path.parent.resolve(strict=True)/path.name
    require(not path.is_relative_to(batch.ROOT), "Journal must be outside the source checkout")
    if create:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
    st = path.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_mode & 0o077 == 0 and st.st_uid == os.geteuid(),
            "Expected a private user-owned journal directory")
    return path


class JournalBusy(Exception):
    """The nonblocking browser capture encountered a conflicting journal lock."""


@contextmanager
def lock(path, create=False, shared=False, read_only=False, try_shared=False):
    flags = (os.O_RDONLY if read_only else os.O_RDWR) | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path/LOCK, flags)
    except FileNotFoundError:
        require(create, "Missing stable writer lock")
        with os.scandir(path) as entries:
            has_members = next(entries, None) is not None
        if has_members:
            # A concurrent initializer could have created the lock since the first open.
            # Do not create one in a preexisting unrelated directory or a journal that lost it.
            fd = os.open(path/LOCK, flags)
        else:
            try:
                fd = os.open(path/LOCK, flags | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                fd = os.open(path/LOCK, flags)
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and st.st_mode & 0o077 == 0,
                "Expected private stable lock")
        if try_shared:
            require(shared and read_only and not create, "Nonblocking capture requires a read-only shared lock")
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    raise JournalBusy() from error
                raise
        else:
            fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def names(path):
    committed = set()
    with os.scandir(path) as entries:
        for i, entry in enumerate(entries, 1):
            require(i <= DIR_ENTRIES, "Journal directory entry limit exceeded")
            if entry.name in (GENESIS, ATTACH):
                committed.add(entry.name)
            elif entry.name != LOCK:
                require(PENDING.fullmatch(entry.name) and entry.is_file(follow_symlinks=False),
                        "Unexpected journal member")
    require(ATTACH not in committed or GENESIS in committed, "Attachment without genesis")
    return committed


def load(path, seal_pin):
    present = names(path)
    if GENESIS not in present:
        return None
    raw0 = bounded(path/GENESIS, GENESIS_LIMIT)
    g = strict_json(raw0)
    genesis_cmd = command("init", g["command"]["requestId"], seal_pin, None)
    seal_bytes = dec(g["sealBase64"], batch.SEAL_LIMIT)
    require(raw0 == envelope(GENESIS, genesis_cmd, seal_bytes), "Invalid committed genesis")
    sealed = batch.recover(seal_bytes, seal_pin)
    genesis_head = sha(raw0)
    cmd, proof, report, head = None, None, None, genesis_head
    if ATTACH in present:
        raw1 = bounded(path/ATTACH, ATTACH_LIMIT)
        a = strict_json(raw1)
        cmd = command("attach", a["command"]["requestId"], seal_pin, genesis_head, a["command"]["ledgerSha256"])
        require(cmd["requestId"] != genesis_cmd["requestId"], "Duplicate committed request")
        ledger_bytes = dec(a["ledgerBase64"], batch.LEDGER_LIMIT)
        report = None if a["scorerReportBase64"] is None else dec(a["scorerReportBase64"],
                                                                max(x[0] for x in batch.REPORT_PINS.values()))
        require(raw1 == envelope(ATTACH, cmd, ledger_bytes, report), "Invalid committed attachment")
        _, proof = batch.verify_captured(seal_bytes, ledger_bytes, report, cmd["ledgerSha256"], seal_pin)
        head = sha(raw1)
    return dict(genesis=genesis_cmd, attached=cmd, proof=proof, head=head, genesisHead=genesis_head,
                sealed=sealed, sealBytes=seal_bytes, verifiedReportBytes=report)


def durable(path):
    sync_dir(path)
    sync_dir(path.parent)


def commit(path, slot, raw):
    require(len(raw) <= (GENESIS_LIMIT if slot == GENESIS else ATTACH_LIMIT), "Journal record too large")
    with os.scandir(path) as entries:
        require(sum(1 for _ in entries) <= DIR_ENTRIES - 2, "No room for a private stage and committed slot")
    # A unique private staged file and atomic no-replace link, all on one filesystem. No reader promotes pending files.
    staged = path/(".pending-" + uuid4().hex)
    write_synced(staged, raw)
    os.link(staged, path/slot, follow_symlinks=False)
    durable(path)
    staged.unlink()
    sync_dir(path)


def acknowledgement(cmd, result_head, replayed):
    return dict(kind="strategyLifecycleCommit", operation=cmd["operation"], requestId=cmd["requestId"],
                revision=0 if cmd["operation"]=="init" else 1, sealSha256=cmd["sealSha256"],
                headSha256=result_head, replayed=replayed, syntheticOnly=True)


def replay(state, cmd):
    if state is not None:
        for known, head in [(state["genesis"], state["genesisHead"]), (state["attached"], state["head"])]:
            if known is not None and known["requestId"] == cmd["requestId"]:
                require(known == cmd, "Request ID conflict")
                return head
    return None


def initialize(dest, request, src, seal_pin):
    cmd = command("init", request, seal_pin, None)
    dest = directory(dest, create=True)
    with lock(dest, create=True):
        state = load(dest, seal_pin)
        retried = replay(state, cmd)
        if retried:
            durable(dest)
            return acknowledgement(cmd, retried, True)
        require(state is None, "Genesis requires an empty committed journal")
        batch.check_dir(src, {batch.SEAL})
        seal_bytes = bounded(src/batch.SEAL, batch.SEAL_LIMIT)
        batch.recover(seal_bytes, seal_pin)
        raw = envelope(GENESIS, cmd, seal_bytes)
        commit(dest, GENESIS, raw)
        return acknowledgement(cmd, sha(raw), False)


def attach(dest, request, seal_pin, expected_head, src, ledger_pin):
    cmd = command("attach", request, seal_pin, expected_head, ledger_pin)
    dest = directory(dest)
    with lock(dest):
        state = load(dest, seal_pin)
        retried = replay(state, cmd)
        if retried:
            durable(dest)
            return acknowledgement(cmd, retried, True)
        require(state is not None, "Expected committed genesis")
        require(state["head"] == expected_head, "Stale expected journal head")
        require(state["attached"] is None, "This synthetic journal supports one evidence attachment")
        _, _, seal_bytes, ledger, report = batch.capture_and_verify(src, ledger_pin, seal_pin)
        require(seal_bytes == state["sealBytes"], "Attachment does not contain the committed seal")
        raw = envelope(ATTACH, cmd, ledger, report)
        commit(dest, ATTACH, raw)
        return acknowledgement(cmd, sha(raw), False)


def inspect(dest, seal_pin, expected_head):
    require(batch.hexpin(seal_pin) and batch.hexpin(expected_head), "Supply independent seal and journal head pins")
    dest = directory(dest)
    with lock(dest, shared=True):
        state = load(dest, seal_pin)
        require(state is not None and expected_head in (state["genesisHead"], state["head"]),
                "Known journal head missing or inconsistent")
        durable(dest)
        return inspection(state, seal_pin, expected_head)


def read_current_for_browser(dest, seal_pin, current_head, *, include_scorer=False, try_shared=False):
    require(batch.hexpin(seal_pin) and batch.hexpin(current_head), "Supply independent seal and current head pins")
    dest = directory(dest)
    with lock(dest, shared=True, read_only=True, try_shared=try_shared):
        state = load(dest, seal_pin)
        require(state is not None and current_head == state["head"], "Current journal head missing or inconsistent")
        snapshot = inspection(state, seal_pin, current_head)
        if include_scorer:
            raw = state["verifiedReportBytes"]
            snapshot["costScorer"] = (batch.checked_report(state["sealed"]["context"]["case"], raw)
                                      if raw is not None else None)
        return snapshot


def inspection(state, seal_pin, expected_head):
    proof = state["proof"]
    history = []
    for i, row in enumerate(state["sealed"]["attempts"]):
        evidence = proof["attempts"][i] if proof is not None else None
        status = ("rejected" if row["admission"] == "rejected" else
                  "skippedAsSealed" if row["proposal"]["disposition"] == "skip" else
                  "sealedNotEvaluated" if proof is None else "historicalFixtureRecorded")
        history.append(dict(attempt=row, lifecycle=status,
                            evaluationId=evidence["evaluationId"] if evidence else None,
                            result=evidence["result"] if evidence else None))
    attached = state["attached"]
    chain = [dict(revision=0, command=state["genesis"], headSha256=state["genesisHead"])]
    if attached:
        chain.append(dict(revision=1, command=attached, headSha256=state["head"]))
    return dict(kind="syntheticStrategyLifecycle", syntheticOnly=True, promotionAllowed=False,
                sealSha256=seal_pin, headSha256=state["head"], verifiedKnownHeadSha256=expected_head,
                attachedLedgerSha256=attached["ledgerSha256"] if attached else None,
                scorerReportSha256=proof["selectorReportSha256"] if proof else None, chain=chain, attempts=history)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    start = modes.add_parser("init")
    start.add_argument("journal", type=Path)
    start.add_argument("request_id")
    start.add_argument("seal_dir", type=Path)
    start.add_argument("expected_seal_sha256")
    add = modes.add_parser("attach")
    add.add_argument("journal", type=Path)
    add.add_argument("request_id")
    add.add_argument("expected_seal_sha256")
    add.add_argument("expected_head_sha256")
    add.add_argument("evaluation_dir", type=Path)
    add.add_argument("expected_ledger_sha256")
    read = modes.add_parser("inspect")
    read.add_argument("journal", type=Path)
    read.add_argument("expected_seal_sha256")
    read.add_argument("known_head_sha256")
    a = cli.parse_args()
    os.umask(0o077)
    try:
        if a.mode == "init":
            result = initialize(a.journal, a.request_id, a.seal_dir, a.expected_seal_sha256)
        elif a.mode == "attach":
            result = attach(a.journal, a.request_id, a.expected_seal_sha256, a.expected_head_sha256,
                            a.evaluation_dir, a.expected_ledger_sha256)
        else:
            result = inspect(a.journal, a.expected_seal_sha256, a.known_head_sha256)
        sys.stdout.buffer.write(batch.wire(result))
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as error:
        print(f"Strategy lifecycle failed: {error}", file=sys.stderr)
        raise SystemExit(1)


if __name__=="__main__":
    main()
