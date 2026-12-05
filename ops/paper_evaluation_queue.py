"""Plan, run, or verify a bounded local queue of sealed synthetic strategy-evaluation cohorts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys

sys.dont_write_bytecode = True
import strategy_batch as batch
from dot_restart_rehearsal import require, sha, strict_json, sync_dir
from record_paper_session import write_synced

PLAN_LIMIT, RECEIPT_LIMIT = 24 << 10, 128 << 10
PART = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}\Z")
DIRECTORY = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
MANIFEST, RECEIPT = "queue-input.json", "queue-receipt.json"
SOURCE, RESULTS = "captured-seals", "results"
ENVIRONMENT = dict(TZ="UTC", LANG="C", LC_ALL="C", DOTNET_EnableDiagnostics="0",
                   DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1", DOTNET_MULTILEVEL_LOOKUP="0")


@contextmanager
def directory(path):
    path = path if path.is_absolute() else Path.cwd() / path
    require(".." not in path.parts, "Traversal in input root")
    fd = os.open("/", DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def parts(relative):
    require(type(relative) is str and 1 <= len(relative) <= 512, "Invalid input path")
    split = relative.split("/")
    require(len(split) <= 8 and all(PART.fullmatch(x) for x in split), "Expected a relative, traversal-free input path")
    return split


def require_members(fd, expected):
    seen = set()
    # Do not enumerate or allocate arbitrarily many unexpected files in a tampered run directory.
    with os.scandir(fd) as entries:
        for entry in entries:
            require(entry.name in expected and entry.name not in seen, "Unexpected run member")
            seen.add(entry.name)
    require(seen == expected, "Missing run member")


def require_members_at(root, relative, expected):
    fd = os.dup(root)
    try:
        for part in parts(relative):
            child = os.open(part, DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        require_members(fd, expected)
    finally:
        os.close(fd)


def read_at(root, relative, limit):
    components = parts(relative)
    parent = os.dup(root)
    try:
        for part in components[:-1]:
            child = os.open(part, DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(components[-1], FILE, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Expected a regular local input file")
            raw = stream.read(limit + 1)
        require(0 < len(raw) <= limit, "Input is empty or over its byte limit")
        return raw
    finally:
        os.close(parent)


@dataclass(frozen=True)
class Cohort:
    identifier: str
    pin: str
    raw: bytes
    seal: dict

    @property
    def versions(self):
        return tuple(row["versionSha256"] for row in batch.scheduled(self.seal))


def recover_plan(raw, expected, get_seal):
    require(batch.hexpin(expected) and sha(raw) == expected, "Queue manifest SHA-256 mismatch")
    obj = strict_json(raw)
    batch.keys(obj, "schemaVersion maxParallelCohorts maxReservedVersions maxWaitingCohorts cohorts")
    require(type(obj["schemaVersion"]) is int and obj["schemaVersion"] == 1, "Unsupported queue manifest version")
    p, v, w = (obj[k] for k in ("maxParallelCohorts", "maxReservedVersions", "maxWaitingCohorts"))
    require(batch.limits(p, 1, 4) and batch.limits(v, 1, 16) and batch.limits(w, 0, 16),
            "Required bounds: parallel 1–4, versions 1–16, waiting 0–16")
    supplied = obj["cohorts"]
    require(type(supplied) is list and 1 <= len(supplied) <= 24, "Expected 1 to 24 physical cohorts")
    ids, cohorts = set(), []
    for ordinal, row in enumerate(supplied, 1):
        batch.keys(row, "id sealFile sealSha256")
        key, relative, pin = (row[k] for k in ("id", "sealFile", "sealSha256"))
        require(batch.tag(key) and key not in ids and batch.hexpin(pin), "Invalid or repeated cohort ID or seal pin")
        parts(relative)
        ids.add(key)
        data = get_seal(ordinal, relative)
        seal = batch.recover(data, pin)
        cohorts.append(Cohort(key, pin, data, seal))
    return make_plan(expected, p, v, w, cohorts), cohorts


def make_plan(input_pin, p, v, w, cohorts):
    seen, reserved = set(), set()
    waiting, current_wave, processes, versions = 0, 1, 0, 0
    rows = []
    for ordinal, co in enumerate(cohorts, 1):
        members = co.versions
        overlap = sorted(set(members) & reserved)
        weight = len(members)
        wave = None
        if co.pin in seen:
            admission = "duplicateSeal"
        elif not weight:
            admission = "noEvaluationScheduled"
        elif weight > v:
            admission = "exceedsVersionCapacity"
        elif overlap:
            admission = "overlappingAdmittedVersion"
        else:
            # A runnable head-of-line miss closes its current wave, even if no pending slot is left.
            if processes == p or versions + weight > v:
                current_wave += 1
                processes = versions = 0
            if current_wave > 1 and waiting == w:
                admission = "deferredBackpressure"
            else:
                wave = current_wave
                waiting += int(wave > 1)
                processes += 1
                versions += weight
                reserved.update(members)
                admission = "admitted"
        seen.add(co.pin)  # Physical identity takes precedence even for a previously non-admitted seal.
        rows.append(dict(ordinal=ordinal, id=co.identifier, sealSha256=co.pin, versions=list(members),
                         admission=admission, wave=wave,
                         overlappingVersions=overlap if admission == "overlappingAdmittedVersion" else []))
    return dict(schemaVersion=1, kind="syntheticPaperEvaluationPlan", syntheticOnly=True,
                historicalFixtures=True, activePaperTrading=False, promotionAllowed=False,
                inputSha256=input_pin, maxParallelCohorts=p, maxReservedVersions=v, maxWaitingCohorts=w,
                cohorts=rows)


def capture_inputs(root, relative, expected):
    with directory(root) as fd:
        raw = read_at(fd, relative, PLAN_LIMIT)
        plan, cohorts = recover_plan(raw, expected, lambda _, path: read_at(fd, path, batch.SEAL_LIMIT))
    return raw, plan, cohorts


def readiness(plan, cohorts, release, executable):
    admitted = [co for row, co in zip(plan["cohorts"], cohorts, strict=True) if row["wave"] is not None]
    if not admitted:
        return {}, {}, None
    with directory(release) as fd:
        build = {name: read_at(fd, name, 5 << 20) for name in batch.BUILD}
    fingerprints = {name: sha(raw) for name, raw in build.items()}
    require(all(co.seal["context"]["releaseSha256"] == fingerprints for co in admitted),
            "Trusted Release differs from an admitted seal")
    fixtures = {case: batch.pinned_fixture(case) for case in
                sorted({c.seal["context"]["case"] for c in admitted})}
    require(executable.is_absolute() and ".." not in executable.parts, "Give the trusted absolute dotnet executable")
    with directory(executable.parent) as fd:
        info = os.stat(executable.name, dir_fd=fd, follow_symlinks=False)
        require(stat.S_ISREG(info.st_mode) and info.st_mode & 0o111, "Expected a regular executable, not a symlink")
    return build, fixtures, executable


def evaluated(co, build, fixtures, executable):
    try:
        ledger, report = batch.evaluate_captured(co.seal, co.pin, fixtures[co.seal["context"]["case"]], build,
                                                 executable=executable, environment=ENVIRONMENT)
        pin = sha(ledger)
        batch.verify_captured(co.raw, ledger, report, pin, co.pin)
        return outcome("evaluated", pin), ledger, report
    except (OSError, ValueError, subprocess.TimeoutExpired):
        # Do not expose diagnostics, paths or output. Existing worker killed/reaped the child before return.
        return outcome("evaluationFailed", reason="executionOrEvidenceFailure"), None, None


def outcome(status, pin=None, reason=None):
    return dict(status=status, ledgerSha256=pin, reason=reason)


def terminal(plan, results):
    failures = any(row["status"] == "evaluationFailed" for row in results)
    return dict(schemaVersion=1, kind="syntheticPaperEvaluationReceipt",
                completion="completedWithFailures" if failures else "completed",
                plan=plan, planSha256=sha(batch.wire(plan)),
                outcomes=[dict(ordinal=i, **row) for i, row in enumerate(results, 1)])


def key(ordinal):
    return f"{ordinal:02d}"


def run(raw, plan, cohorts, release, executable, dest):
    dest = batch.new_target(dest)
    build, fixtures, dotnet = readiness(plan, cohorts, release, executable)
    dest.mkdir(mode=0o700)
    captured, results = dest / SOURCE, dest / RESULTS
    captured.mkdir(mode=0o700)
    results.mkdir(mode=0o700)
    write_synced(dest / MANIFEST, raw)
    for i, co in enumerate(cohorts, 1):
        write_synced(captured / f"{key(i)}.json", co.raw)
    sync_dir(captured)

    verdicts = [outcome(row["admission"]) for row in plan["cohorts"]]
    waves = sorted({r["wave"] for r in plan["cohorts"] if r["wave"] is not None})
    for wave in waves:
        ordinals = [i for i, row in enumerate(plan["cohorts"]) if row["wave"] == wave]
        with ThreadPoolExecutor(max_workers=len(ordinals)) as pool:
            pending = [pool.submit(evaluated, cohorts[i], build, fixtures, dotnet) for i in ordinals]
            for i, job in zip(ordinals, pending, strict=True):
                verdicts[i], ledger, report = job.result()
                if ledger is not None:
                    batch.publish(results / key(i + 1),
                                  {batch.SEAL: cohorts[i].raw, batch.REPORT: report}, batch.LEDGER, ledger)
        # This wave's actual children have all been reaped before the next one can start.
    sync_dir(results)
    record = batch.wire(terminal(plan, verdicts))
    require(len(record) <= RECEIPT_LIMIT, "Receipt exceeds its byte limit")
    staged = dest / ".receipt-pending"
    write_synced(staged, record)
    os.link(staged, dest / RECEIPT, follow_symlinks=False)
    staged.unlink()
    sync_dir(dest)
    sync_dir(dest.parent)
    return dict(kind="syntheticPaperEvaluationRun", receiptSha256=sha(record),
                completion=terminal(plan, verdicts)["completion"])


def capture_verified_run(dest, input_pin, receipt_pin):
    """Return the verified receipt, physical cohorts and reconstructed ledgers from one capture."""
    require(batch.hexpin(receipt_pin), "Record an independent receipt pin")
    with directory(dest) as fd:
        require_members(fd, {MANIFEST, SOURCE, RESULTS, RECEIPT})
        raw = read_at(fd, MANIFEST, PLAN_LIMIT)
        plan, cohorts = recover_plan(raw, input_pin, lambda i, _: read_at(fd, f"{SOURCE}/{key(i)}.json", batch.SEAL_LIMIT))
        require_members_at(fd, SOURCE, {f"{key(i)}.json" for i in range(1, len(cohorts) + 1)})
        record = read_at(fd, RECEIPT, RECEIPT_LIMIT)
        require(sha(record) == receipt_pin, "Queue receipt SHA-256 mismatch")
        saved = strict_json(record)
        outcomes = saved["outcomes"]
        require(type(outcomes) is list and len(outcomes) == len(cohorts), "Incomplete outcomes")
        expected, ledgers = [], {}
        for i, (slot, row, co) in enumerate(zip(outcomes, plan["cohorts"], cohorts, strict=True), 1):
            batch.keys(slot, "ordinal status ledgerSha256 reason")
            if row["wave"] is None:
                expected.append(outcome(row["admission"]))
            elif slot["status"] == "evaluationFailed":
                require(slot["reason"] == "executionOrEvidenceFailure", "Invalid failure reason")
                expected.append(outcome("evaluationFailed", reason=slot["reason"]))
            else:
                base = f"{RESULTS}/{key(i)}"
                require_members_at(fd, base, {batch.LEDGER, batch.SEAL, batch.REPORT})
                bounded_ledger = read_at(fd, f"{base}/{batch.LEDGER}", batch.LEDGER_LIMIT)
                report = read_at(fd, f"{base}/{batch.REPORT}", batch.REPORT_PINS[co.seal["context"]["case"]][0])
                require(read_at(fd, f"{base}/{batch.SEAL}", batch.SEAL_LIMIT) == co.raw, "Cohort output seal differs")
                _, ledgers[i] = batch.verify_captured(co.raw, bounded_ledger, report, slot["ledgerSha256"], co.pin)
                expected.append(outcome("evaluated", slot["ledgerSha256"]))
        require_members_at(fd, RESULTS, {key(i) for i in ledgers})
        receipt = terminal(plan, expected)
        require(record == batch.wire(receipt), "Receipt does not match verified plan and outcomes")
    return receipt, cohorts, ledgers


def verify(dest, input_pin, receipt_pin):
    receipt, _, ledgers = capture_verified_run(dest, input_pin, receipt_pin)
    return dict(kind="syntheticPaperEvaluationVerified", receiptSha256=receipt_pin,
                completion=receipt["completion"], verifiedCohortLedgers=len(ledgers))


def prepare_deferred(archive, input_pin, receipt_pin, name):
    require(PART.fullmatch(archive.name) and PART.fullmatch(name) and name != archive.name,
            "Expected a packet directory and a distinct sibling filename")
    with directory(archive.parent) as parent:
        receipt, cohorts, _ = capture_verified_run(archive, input_pin, receipt_pin)
        try:
            os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise ValueError("Choose an unused sibling filename")

        plan = receipt["plan"]
        entries, mapping = [], []
        for row, outcome_row, cohort in zip(plan["cohorts"], receipt["outcomes"], cohorts, strict=True):
            if row["admission"] == outcome_row["status"] == "deferredBackpressure":
                ordinal = row["ordinal"]
                entries.append(dict(id=cohort.identifier, sealSha256=cohort.pin,
                                    sealFile=f"{archive.name}/{SOURCE}/{key(ordinal)}.json"))
                mapping.append(dict(id=cohort.identifier, sourceOrdinal=ordinal, manifestOrdinal=len(entries)))

        result = dict(kind="syntheticPaperDeferredPreparation", sourceManifestSha256=input_pin,
                      sourceReceiptSha256=receipt_pin, cohorts=mapping)
        if not entries:
            return dict(result, status="noDeferredCohorts")

        raw = batch.wire(dict(schemaVersion=1, maxParallelCohorts=plan["maxParallelCohorts"],
                              maxReservedVersions=plan["maxReservedVersions"],
                              maxWaitingCohorts=plan["maxWaitingCohorts"], cohorts=entries))
        require(len(raw) <= PLAN_LIMIT, "Prepared manifest exceeds the queue limit")
        temp = ".deferred-" + secrets.token_hex(16)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
        finally:
            os.unlink(temp, dir_fd=parent)
        os.fsync(parent)
    return dict(result, status="preparedForPlanning", manifest=name, manifestSha256=sha(raw))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest="mode", required=True)
    for mode in ("plan", "run"):
        cmd = commands.add_parser(mode)
        cmd.add_argument("input_root", type=Path)
        cmd.add_argument("manifest")
        cmd.add_argument("expected_manifest_sha256")
        if mode == "run":
            cmd.add_argument("release", type=Path)
            cmd.add_argument("trusted_dotnet_executable", type=Path)
            cmd.add_argument("new_output", type=Path)
    for mode in ("verify", "prepare-deferred"):
        cmd = commands.add_parser(mode)
        cmd.add_argument("output", type=Path)
        cmd.add_argument("expected_manifest_sha256")
        cmd.add_argument("expected_receipt_sha256")
        if mode == "prepare-deferred":
            cmd.add_argument("new_manifest_name", help="Unused filename beside the source packet directory")
    a = p.parse_args()
    os.umask(0o077)
    try:
        if a.mode == "verify":
            result = verify(a.output, a.expected_manifest_sha256, a.expected_receipt_sha256)
        elif a.mode == "prepare-deferred":
            result = prepare_deferred(a.output, a.expected_manifest_sha256, a.expected_receipt_sha256,
                                      a.new_manifest_name)
        else:
            raw, plan, cohorts = capture_inputs(a.input_root, a.manifest, a.expected_manifest_sha256)
            result = plan if a.mode == "plan" else run(raw, plan, cohorts, a.release,
                                                      a.trusted_dotnet_executable, a.new_output)
        sys.stdout.buffer.write(batch.wire(result))
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError):
        print("Paper evaluation queue refused invalid input, inconsistent evidence or an unavailable local path.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
