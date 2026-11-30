"""Seal and inspect one offline family of fixed synthetic routing hypotheses."""
import argparse
import base64
from contextlib import contextmanager
from decimal import Decimal
import json
import os
from pathlib import Path
import secrets
import selectors
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from evaluation_packet import FIXTURES, GOLDEN, INPUT, PROTOCOL_SHA
from paper_clocked_pilot import runtime_inventory
from paper_evaluation_queue import directory
from paper_operational_envelope import ENV, capture, fields, integer, read_at, runtime_host
from portable_paper_checkpoint import BUILD, BUILD_LIMIT, canonical, pin, sha, strict_json
from reproducible_paper_release import PROTOCOL as RELEASE_PROTOCOL, SDK, RUNTIME
from strategy_batch import REPORT_PINS, ROUTER_PIN, checked_report

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "synthetic-strategy-candidate-family-v1"
GRAMMAR = "last-two-ready-bid-delta-integer-cents-v1"
BASENAMES = ("fixedEntry", "noTrade")
RECIPES = tuple((threshold, arm) for threshold in (1, 2, 3) for arm in BASENAMES)
CUTOFF = 20_000_000
PLAN_LIMIT = 4096
SEAL_LIMIT = 32 << 10
RECEIPT_LIMIT = 256 << 10
SEAL = "family-seal.json"
RESERVED = "evaluation-reserved.json"
REPORT = "selector-report.json"
TERMINAL = "evaluation-terminal.json"
WRAPPERS = ("dot_restart_rehearsal.py", "evaluation_packet.py", "paper_clocked_pilot.py",
            "paper_evaluation_queue.py", "paper_operational_envelope.py", "portable_paper_checkpoint.py",
            "record_paper_session.py", "reproducible_paper_release.py", "strategy_batch.py",
            "strategy_candidate_family.py")
ISSUE = "Synthetic strategy family refused or unavailable."


def require(ok, reason=ISSUE):
    if not ok:
        raise ValueError(reason)


def identity(role, *args):
    return sha(canonical([PROFILE, role, *args]))


def wrapper_pin():
    require(sys.flags.dont_write_bytecode and not (ROOT / "ops" / "__pycache__").exists(),
            "Use the trusted source checkout without cached Python bytecode (python3 -EB).")
    inventory = {n: sha(capture(ROOT / "ops" / n, 128 << 10)) for n in WRAPPERS}
    return identity("local-wrapper-inventory", inventory)


def parser(raw, expected):
    require(pin(expected, 64) and sha(raw) == expected, "Independent generation plan pin mismatch.")
    p = strict_json(raw)
    require(fields(p, "schemaVersion profile case seed proposals attemptBudget admissionCap parentVersionSha256 "
                      "sourceCommit sourceTree wrapperSha256 releaseSha256 releaseManifestSha256 "
                      "runtimeInventorySha256 runtimeHostSha256"))
    require(integer(p["schemaVersion"], 1, 1) and p["profile"] == PROFILE and
            type(p["case"]) is str and p["case"] in FIXTURES and p["parentVersionSha256"] is None)
    require(integer(p["seed"], 0, 1_000_000) and integer(p["proposals"], 0, 12) and
            integer(p["attemptBudget"], 0, 12) and integer(p["admissionCap"], 0, 6))
    require(pin(p["sourceCommit"], 40) and pin(p["sourceTree"], 40))
    require(all(pin(p[k], 64) for k in ("wrapperSha256", "releaseSha256", "releaseManifestSha256",
                                       "runtimeInventorySha256", "runtimeHostSha256")))
    require(p["wrapperSha256"] == wrapper_pin(), "Reviewed family wrapper bytes differ.")
    return p


def build_seal(raw, expected):
    p = parser(raw, expected)
    fixture_size, fixture_pin = GOLDEN[p["case"]][INPUT]
    report_size, report_pin = REPORT_PINS[p["case"]]
    bound = {k: p[k] for k in ("case", "sourceCommit", "sourceTree", "wrapperSha256", "releaseSha256",
                              "releaseManifestSha256", "runtimeInventorySha256", "runtimeHostSha256")}
    bound.update(grammar=GRAMMAR, fixtureSha256=fixture_pin, fixtureBytes=fixture_size,
                 selectorReportSha256=report_pin, selectorReportBytes=report_size,
                 nativeExecutionProtocolSha256=PROTOCOL_SHA, nativeSelectorPolicySha256=ROUTER_PIN,
                 observationCutoffExclusiveTicks=CUTOFF, benchmarkArms=list(BASENAMES),
                 feePerFill="0.01", slippagePerFill="0.01", maxQuoteAgeMs=250,
                 metric="same-session-resolved-net-native-after-costs",
                 ordering="threshold-ascending-fixedEntry-then-noTrade-rotate-left-seed-mod6-cycle",
                 stoppingRule="fixed-proposals-no-outcome-dependent-stop",
                 originalParentVersionSha256=None)
    attempts = []
    seen = {}
    admitted = 0
    for i in range(p["proposals"]):
        threshold, lower = RECIPES[(i + p["seed"]) % len(RECIPES)]
        semantic = identity("semantic-recipe", GRAMMAR, threshold, lower)
        old = seen.get(semantic)
        reason = ("attemptBudget" if i >= p["attemptBudget"] else
                  "duplicateRecipe" if old is not None else
                  "admissionCap" if admitted >= p["admissionCap"] else None)
        attempt = identity("physical-attempt", expected, i + 1)
        if i < p["attemptBudget"]:
            seen.setdefault(semantic, attempt)
        version = identity("material-version", bound, semantic, None) if reason is None else None
        admitted += int(version is not None)
        attempts.append(dict(ordinal=i + 1, attemptId=attempt, thresholdCents=threshold, belowThresholdArm=lower,
                             recipeSha256=semantic, versionSha256=version, rejection=reason,
                             duplicateOfAttempt=old if reason == "duplicateRecipe" else None))
    return canonical(dict(schemaVersion=1, profile=PROFILE, kind="sealedSyntheticStrategyFamily",
                          originalPlanSha256=expected, originalPlanBase64=base64.b64encode(raw).decode("ascii"),
                          syntheticOnly=True, blindHoldout=False, rankingsComputed=False, promotionAllowed=False,
                          context=bound, attempts=attempts, admitted=admitted))


def checked_seal(raw, expected):
    require(pin(expected, 64) and sha(raw) == expected, "Independent family seal pin mismatch.")
    value = strict_json(raw)
    require(type(value) is dict and type(value.get("originalPlanBase64")) is str)
    plan = base64.b64decode(value["originalPlanBase64"], validate=True)
    require(0 < len(plan) <= PLAN_LIMIT and raw == build_seal(plan, value["originalPlanSha256"]),
            "Sealed family does not match its deterministic roster.")
    return value


def safe_dir(path, fd):
    a, b = os.fstat(fd), path.stat(follow_symlinks=False)
    require(stat.S_ISDIR(b.st_mode) and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
            and a.st_uid == os.getuid() and not (a.st_mode & 0o077)
            and path.resolve(strict=True) == path, "Bundle directory changed or is not private.")


@contextmanager
def new_bundle(path):
    require(path.is_absolute() and ".." not in path.parts and bool(path.name)
            and path != ROOT and ROOT not in path.parents, "Choose a fresh absolute directory outside the checkout.")
    with directory(path.parent) as parent:
        os.mkdir(path.name, 0o700, dir_fd=parent)
        with directory(path) as fd:
            safe_dir(path, fd)
            os.fsync(parent)
            yield fd


def stored(path, fd, name, raw):
    safe_dir(path, fd)
    temp = ".new-" + secrets.token_hex(12)
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                           dir_fd=fd), "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        safe_dir(path, fd)
        os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        os.unlink(temp, dir_fd=fd)
    os.fsync(fd)
    safe_dir(path, fd)


def seal(plan, expected, bundle):
    raw = build_seal(capture(plan, PLAN_LIMIT), expected)
    require(len(raw) <= SEAL_LIMIT)
    with new_bundle(bundle) as fd:
        stored(bundle, fd, SEAL, raw)
    return dict(kind="familySealed", sealSha256=sha(raw))


def release_inputs(folder, context):
    with directory(folder) as fd:
        manifest = read_at(fd, "release-manifest.json", 4096)
        names = read_at(fd, "release.sha256", 2048)
        blobs = {n: read_at(fd, n, BUILD_LIMIT) for n in BUILD}
    require(sha(manifest) == context["releaseManifestSha256"], "Independent Release manifest pin mismatch.")
    meta = strict_json(manifest)
    require(fields(meta, "schemaVersion kind protocol gitCommit gitTree sourceInputsSha256 toolchainSha256 "
                         "sdk runtime platform releaseSha256 members syntheticOnly deployed") and
            canonical(meta) == manifest and integer(meta["schemaVersion"], 1, 1) and
            meta["kind"] == "reproducibleSyntheticPaperRelease" and meta["protocol"] == RELEASE_PROTOCOL and
            meta["gitCommit"] == context["sourceCommit"] and meta["gitTree"] == context["sourceTree"] and
            pin(meta["sourceInputsSha256"], 64) and pin(meta["toolchainSha256"], 64) and
            meta["sdk"] == SDK and meta["runtime"] == RUNTIME and meta["platform"] == "linux-x64-little-endian" and
            integer(meta["members"], len(BUILD), len(BUILD)) and meta["syntheticOnly"] is True and meta["deployed"] is False)
    expected = "".join(f"{sha(blobs[n])}  {n}\n" for n in BUILD).encode("ascii")
    require(names == expected and sha(names) == context["releaseSha256"] == meta["releaseSha256"],
            "Independent four-member Release digest mismatch.")
    return blobs


def ready_runtime(host, context):
    require(host.is_absolute() and host.resolve(strict=True) == host, "Use the vetted physical absolute .NET host.")
    runtime_host(host, context["runtimeHostSha256"])
    require((host.parent / "host" / "fxr" / RUNTIME).is_dir()
            and (host.parent / "shared" / "Microsoft.NETCore.App" / RUNTIME).is_dir()
            and runtime_inventory(host) == context["runtimeInventorySha256"],
            "Physical runtime inventory differs from sealed inputs.")


def verified_prefix(session):
    decision = session["decision"]
    require(sha(json_compact_observations(decision["observations"])) == decision["observationSha256"])
    rows = []
    previous = -1
    for x in decision["observations"]:
        require(fields(x, "receiptOffsetTicks ready bidCents") and
                integer(x["receiptOffsetTicks"], 0, CUTOFF - 1) and x["receiptOffsetTicks"] >= previous and
                type(x["ready"]) is bool and
                (integer(x["bidCents"], 1, (1 << 31) - 1) if x["ready"] else x["bidCents"] is None))
        previous = x["receiptOffsetTicks"]
        rows.append((previous, x["ready"], x["bidCents"]))
    return tuple(rows)


def json_compact_observations(rows):
    # Native v1 hashes exactly this field order and does not append LF.
    shaped = [{"receiptOffsetTicks": r["receiptOffsetTicks"], "ready": r["ready"], "bidCents": r["bidCents"]}
              for r in rows]
    return json.dumps(shaped, separators=(",", ":"), allow_nan=False).encode("ascii")


def route(prefix, threshold, lower):
    # Only timestamp/ready/bid, in physical order. No session label or outcome.
    if len(prefix) < 2 or not prefix[-2][1] or not prefix[-1][1]:
        return "noTrade"
    delta = prefix[-1][2] - prefix[-2][2]
    return "noTrade" if delta < 0 else "trailingBid" if delta >= threshold else lower


def money(amount):
    return None if amount is None else format(amount, ".2f")


def outcomes(report, threshold, lower):
    rows = []
    for s in report["sessions"]:
        arms = {c["constantArm"]: c["outcome"] for c in s["controls"]}
        require(set(arms) == {"noTrade", "fixedEntry", "trailingBid"} and len(s["controls"]) == 3
                and all(a["arm"] == k for k, a in arms.items()))
        chosen = route(verified_prefix(s), threshold, lower)
        if (threshold, lower) == (1, "fixedEntry"):
            require(chosen == s["decision"]["selectedArm"] and arms[chosen] == s["outcome"],
                    "Family legacy recipe differs from the pinned native selector.")
        a = arms[chosen]
        net = a["resolvedNet"]
        comparisons = {}
        for k in BASENAMES:
            baseline = arms[k]["resolvedNet"]
            comparisons[k] = None if net is None or baseline is None else Decimal(net) - Decimal(baseline)
        rows.append(dict(sessionId=s["id"], split=s["split"], selectedArm=chosen, abstained=chosen == "noTrade",
                         attempted=a["intent"] is not None, fills=a["fillCount"], feesPaid=money(a["feesPaid"]),
                         slippagePaid=money(a["slippagePaid"]), cashMovement=money(a["cashMovement"]),
                         remainingUnits=a["remainingUnits"], resolvedNet=money(net), comparisons=comparisons))
    splits = []
    for name in ("dev", "eval"):
        selected = [r for r in rows if r["split"] == name]
        comparisons = {}
        for k in BASENAMES:
            paired = [r["comparisons"][k] for r in selected if r["comparisons"][k] is not None]
            sub = sum(paired, Decimal(0)) if paired else None
            comparisons[k] = dict(total=len(selected), bothResolved=len(paired),
                                  unresolvedSessionIds=[r["sessionId"] for r in selected if r["comparisons"][k] is None],
                                  matchedResolvedOnlySubtotal=money(sub),
                                  completeMatchedNet=money(sub) if len(paired) == len(selected) else None)
        splits.append(dict(split=name, sessions=len(selected), abstentions=sum(r["abstained"] for r in selected),
                           unresolvedSelectedSessions=sum(r["resolvedNet"] is None for r in selected),
                           comparisons=comparisons))
    for r in rows:
        r["comparisons"] = {k: money(v) for k, v in r["comparisons"].items()}
    return dict(sessions=rows, splits=splits, observedChoiceSequenceSha256=identity(
        "observed-choice-sequence", [[r["sessionId"], r["selectedArm"]] for r in rows]))


def reserved(sealed, pin_value):
    return canonical(dict(schemaVersion=1, profile=PROFILE, kind="evaluationReserved",
                          sealSha256=pin_value, plannedNativeChildren=int(sealed["admitted"] != 0)))


def result(sealed, pin_value, reservation_pin, report_raw):
    require(bool(sealed["admitted"]) == (report_raw is not None))
    native = checked_report(sealed["context"]["case"], report_raw) if report_raw is not None else None
    attempts = []
    for row in sealed["attempts"]:
        scored = row["versionSha256"] is not None
        data = outcomes(native, row["thresholdCents"], row["belowThresholdArm"]) if scored else None
        attempts.append(row | dict(status="evaluated" if scored else "rejected", outcome=data,
                                   evaluationId=identity("evaluation", pin_value, row["attemptId"],
                                                         row["versionSha256"], sha(report_raw)) if scored else None))
    return canonical(dict(schemaVersion=1, profile=PROFILE, kind="evaluationTerminal", sealSha256=pin_value,
                          reservationSha256=reservation_pin, selectorReportSha256=sha(report_raw) if native else None,
                          syntheticOnly=True, blindHoldout=False, rankingsComputed=False, promotionAllowed=False,
                          verifiedNativeChildren=int(native is not None), attempts=attempts))


def child_report(host, stage, exact_size):
    environment = ENV | dict(HOME=str(stage), DOTNET_CLI_HOME=str(stage), DOTNET_ROOT=str(host.parent),
                             DOTNET_ROLL_FORWARD="Disable", PATH="/usr/bin:/bin")
    deadline = time.monotonic() + 10

    def remaining():
        delay = deadline - time.monotonic()
        require(delay > 0, "Bounded native selector timed out.")
        return delay

    with subprocess.Popen([host, "exec", "--fx-version", RUNTIME, stage / "Egm.Replay.dll",
                           "strategy-selector-report", stage / INPUT],
                          cwd=stage, env=environment, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        try:
            output = bytearray()
            with selectors.DefaultSelector() as sel:
                sel.register(child.stdout, selectors.EVENT_READ)
                sel.register(child.stderr, selectors.EVENT_READ)
                while sel.get_map():
                    for key, _ in sel.select(remaining()):
                        if key.fileobj is child.stderr:
                            require(not os.read(key.fd, 1), "Native selector wrote diagnostics.")
                            sel.unregister(key.fileobj)
                            continue
                        chunk = os.read(key.fd, min(8192, exact_size - len(output) + 1))
                        if not chunk:
                            sel.unregister(key.fileobj)
                            continue
                        output.extend(chunk)
                        require(len(output) <= exact_size, "Native selector output exceeds the sealed bound.")
            require(child.wait(timeout=remaining()) == 0 and len(output) == exact_size)
            return bytes(output)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()


def evaluate(seal_dir, expected, release, host, bundle):
    with directory(seal_dir) as fd:
        safe_dir(seal_dir, fd)
        require(set(os.listdir(fd)) == {SEAL})
        raw = read_at(fd, SEAL, SEAL_LIMIT)
    s = checked_seal(raw, expected)
    context = s["context"]
    with new_bundle(bundle) as fd:
        stored(bundle, fd, SEAL, raw)
        intent = reserved(s, expected)
        stored(bundle, fd, RESERVED, intent)
        report_raw = None
        if s["admitted"]:
            build = release_inputs(release, context)
            fixture = capture(ROOT / "fixtures" / FIXTURES[context["case"]], context["fixtureBytes"])
            require(len(fixture) == context["fixtureBytes"] and sha(fixture) == context["fixtureSha256"],
                    "Fixed synthetic fixture differs.")
            ready_runtime(host, context)
            with TemporaryDirectory(prefix=".egm-family-") as temp:
                stage = Path(temp)
                for name, data in build.items():
                    (stage / name).write_bytes(data)
                (stage / INPUT).write_bytes(fixture)
                report_raw = child_report(host, stage, context["selectorReportBytes"])
            ready_runtime(host, context)
        receipt = result(s, expected, sha(intent), report_raw)
        require(len(receipt) <= RECEIPT_LIMIT)
        if report_raw is not None:
            stored(bundle, fd, REPORT, report_raw)
        stored(bundle, fd, TERMINAL, receipt)
    return dict(kind="familyEvaluationStored", sealSha256=expected, terminalSha256=sha(receipt))


def inspect(bundle, expected, terminal_pin):
    with directory(bundle) as fd:
        safe_dir(bundle, fd)
        raw = read_at(fd, SEAL, SEAL_LIMIT)
        s = checked_seal(raw, expected)
        names = set(os.listdir(fd))
        allowed = {SEAL, RESERVED, REPORT, TERMINAL} if s["admitted"] else {SEAL, RESERVED, TERMINAL}
        require(all(n in allowed or n.startswith(".new-") for n in names))
        if RESERVED not in names:
            require(not ({REPORT, TERMINAL} & names) and terminal_pin is None)
            state = "sealedNoReservationObserved"
        else:
            intent = read_at(fd, RESERVED, 1024)
            require(intent == reserved(s, expected))
            if terminal_pin is not None:
                require(names == allowed and pin(terminal_pin, 64))
                terminal = read_at(fd, TERMINAL, RECEIPT_LIMIT)
                require(sha(terminal) == terminal_pin, "Independent terminal pin mismatch.")
                report = read_at(fd, REPORT, s["context"]["selectorReportBytes"]) if s["admitted"] else None
                require(terminal == result(s, expected, sha(intent), report),
                        "Terminal does not match the pinned native outcomes and sealed roster.")
                return strict_json(terminal)
            state = "terminalUnverified" if TERMINAL in names else "evaluationReservedOutcomeUnknown"
        return dict(kind="familyStatus", sealSha256=expected, status=state, admitted=s["admitted"],
                    physicalChildStartVerified=False, completionVerified=False)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="mode", required=True)
    sub.add_parser("wrapper-pin")
    a = sub.add_parser("seal")
    a.add_argument("plan", type=Path)
    a.add_argument("plan_sha")
    a.add_argument("bundle", type=Path)
    a = sub.add_parser("evaluate")
    a.add_argument("seal_dir", type=Path)
    a.add_argument("seal_sha")
    a.add_argument("release", type=Path)
    a.add_argument("dotnet", type=Path)
    a.add_argument("bundle", type=Path)
    a = sub.add_parser("inspect")
    a.add_argument("bundle", type=Path)
    a.add_argument("seal_sha")
    a.add_argument("--terminal-sha")
    args = cli.parse_args()
    os.umask(0o077)
    try:
        if args.mode == "wrapper-pin":
            answer = dict(kind="localFamilyWrapperPin", wrapperSha256=wrapper_pin())
        elif args.mode == "seal":
            answer = seal(args.plan, args.plan_sha, args.bundle)
        elif args.mode == "evaluate":
            answer = evaluate(args.seal_dir, args.seal_sha, args.release, args.dotnet, args.bundle)
        else:
            answer = inspect(args.bundle, args.seal_sha, args.terminal_sha)
        sys.stdout.buffer.write(canonical(answer))
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, UnicodeError, RecursionError,
            subprocess.TimeoutExpired):
        print(ISSUE, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
