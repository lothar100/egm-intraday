"""Seal and verify a finite candidate cohort against pinned synthetic .NET evaluations."""
import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from dot_restart_rehearsal import BUILD, bounded, require, sha, strict_json, sync_dir
from evaluation_packet import FIXTURES, GOLDEN, INPUT, PROTOCOL_SHA, ROOT, run_report
from record_paper_session import write_synced

SEAL, LEDGER, REPORT = "batch-seal.json", "evaluation-ledger.json", "selector-report.json"
SEAL_LIMIT, LEDGER_LIMIT, PROPOSAL_LIMIT = 160 << 10, 256 << 10, 32 << 10
REPORT_PINS = {"frozen": (21561, "90c3cc7678df7d30521a384fd55c60937c51df6881ee4db6215637559447282f"),
               "stress": (32110, "87c017bda1d04ffd340c00996b14992c6232174deaa0548b5b59f60f1e5c6666")}
ROUTER = "two-ready-bids-v1"
ROUTER_PIN = "5639e09f9e61c77654edb0ab2a76162ce3d77a7b6cd9f3f5da9462b35a4b9b2b"
RECIPES = (ROUTER, "fixedEntry", "trailingBid", "noTrade")
ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")


def wire(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode() + b"\n"


def identity(domain, *values):
    return sha(wire([domain, *values]))


def keys(value, names):
    require(type(value) is dict and set(value) == set(names.split()), "Unexpected fields in batch input")


def tag(value):
    return type(value) is str and bool(ID.fullmatch(value))


def hexpin(value):
    return type(value) is str and bool(HASH.fullmatch(value))


def limits(n, low, high):
    return type(n) is int and low <= n <= high


def validate_proposals(obj):
    keys(obj, "schemaVersion batchId maxAttempts maxAdmissions proposals")
    require(type(obj["schemaVersion"]) is int and obj["schemaVersion"] == 1 and tag(obj["batchId"]), "Invalid batch header")
    require(limits(obj["maxAttempts"], 0, 32) and limits(obj["maxAdmissions"], 0, 4), "Invalid batch caps")
    rows = obj["proposals"]
    require(type(rows) is list and 1 <= len(rows) <= 32, "Expected 1 to 32 physical proposals")
    for r in rows:
        keys(r, "alias parentAlias recipe hypothesis disposition")
        require(tag(r["alias"]) and (r["parentAlias"] is None or tag(r["parentAlias"])) and tag(r["recipe"])
                and type(r["hypothesis"]) is str and r["hypothesis"].isascii() and r["hypothesis"].isprintable()
                and 1 <= len(r["hypothesis"]) <= 120 and r["disposition"] in ("evaluate", "skip"),
                "Invalid proposal wire shape")
    return obj


def context(case, build):
    require(type(case) is str and case in REPORT_PINS, "Unknown synthetic case")
    require(type(build) is dict and set(build) == set(BUILD) and all(hexpin(v) for v in build.values()),
            "Invalid sealed build")
    return dict(case=case, fixtureSha256=GOLDEN[case][INPUT][1], selectorReportSha256=REPORT_PINS[case][1],
                releaseSha256=build, protocolSha256=PROTOCOL_SHA, routerPolicySha256=ROUTER_PIN,
                inputSchema="v1-receiptOffsetTicks-ready-bidCents-before-20000000", mapper="exact-selector-arm-v1",
                benchmark="constant-noTrade", metric="matched-resolved-net-after-both-costs",
                look="one-predeclared-descriptive-dev-and-eval-projection-per-admission",
                feePerFill="0.01", slippagePerFill="0.01", model=None, blindedHoldout=False, rankingsComputed=False)


def compile_seal(proposals, ctx):
    """Pure admission: no scorer, filesystem or report bytes. Bind all attempts before evaluation."""
    validate_proposals(proposals)
    aliases, recipes, seen, attempts = {}, {}, set(), []
    batch_key = identity("egm.batch.v1", ctx, proposals)
    for ordinal, r in enumerate(proposals["proposals"], 1):
        alias, parent, recipe = r["alias"], r["parentAlias"], r["recipe"]
        # Deduplicate executable behavior, never cosmetic alias/hypothesis or declared genealogy.
        recipe_key = identity("egm.recipe.v1", recipe) if recipe in RECIPES else None
        reason = ("attemptBudget" if ordinal > proposals["maxAttempts"] else "aliasAlreadySubmitted" if alias in seen
                  else "unsupportedRecipe" if recipe_key is None else "parentNotAdmitted" if parent is not None and
                  parent not in aliases else "duplicateRecipe" if recipe in recipes
                  else "admissionCap" if len(aliases) >= proposals["maxAdmissions"] else None)
        seen.add(alias)
        parent_key = aliases.get(parent)
        version = None
        if reason is None:
            version = identity("egm.strategy-version.v1", ctx, recipe_key, parent_key, r["hypothesis"])
            aliases[alias] = recipes[recipe] = version
        attempts.append(dict(ordinal=ordinal, attemptId=identity("egm.attempt.v1", batch_key, ordinal), proposal=r,
                             recipeSha256=recipe_key, parentVersionSha256=parent_key, versionSha256=version,
                             admission="admitted" if reason is None else "rejected", rejection=reason,
                             duplicateOf=recipes[recipe] if reason == "duplicateRecipe" else None))
    return dict(schemaVersion=1, kind="sealedSyntheticStrategyBatch", syntheticOnly=True, batchSha256=batch_key,
                context=ctx, proposals=proposals, attempts=attempts)


def check_dir(path, names):
    require(stat.S_ISDIR(path.lstat().st_mode), "Expected private artifact directory")
    require({p.name for p in path.iterdir()} == names, "Missing or unexpected artifact member")


def new_target(path):
    require(path.name not in ("", ".", ".."), "Choose a new artifact directory")
    path = path.parent.resolve(strict=True) / path.name
    require(not path.is_relative_to(ROOT) and not path.exists() and not path.is_symlink(),
            "Choose a new artifact directory outside the checkout")
    return path


def publish(target, members, marker, raw):
    target.mkdir(mode=0o700)
    for name, data in members.items():
        write_synced(target/name, data)
    pending = target/("." + marker + ".pending")
    write_synced(pending, raw)
    pending.rename(target/marker)
    sync_dir(target)
    sync_dir(target.parent)


def build_bytes(release):
    return {name: bounded(release/name, 5 << 20) for name in BUILD}


def pinned_fixture(case):
    size, expected = GOLDEN[case][INPUT]
    raw = bounded(ROOT/"fixtures"/FIXTURES[case], size)
    require(len(raw) == size and sha(raw) == expected, "Fixed synthetic fixture mismatch")
    return raw


def seal(path, case, release, dest):
    dest = new_target(dest)
    proposals = strict_json(bounded(path, PROPOSAL_LIMIT))
    pinned_fixture(case)
    ctx = context(case, {name: sha(raw) for name, raw in build_bytes(release).items()})
    obj = compile_seal(proposals, ctx)
    data = wire(obj)
    require(len(data) <= SEAL_LIMIT, "Seal too large")
    publish(dest, {}, SEAL, data)
    return dict(kind="batchSealed", sealSha256=sha(data), attempts=len(obj["attempts"]),
                admissions=sum(a["admission"] == "admitted" for a in obj["attempts"]))


def recover(raw, pin):
    require(hexpin(pin) and sha(raw) == pin, "External batch seal digest mismatch")
    obj = strict_json(raw)
    ctx = obj["context"]
    trusted = compile_seal(obj["proposals"], context(ctx["case"], ctx["releaseSha256"]))
    require(raw == wire(trusted), "Sealed proposal/admission/context mismatch")
    return trusted


def scheduled(batch):
    return [a for a in batch["attempts"] if a["admission"] == "admitted" and a["proposal"]["disposition"] == "evaluate"]


def money(v):
    return None if v is None else format(v, ".2f")


def checked_report(case, raw):
    size, expected = REPORT_PINS[case]
    require(len(raw) == size and sha(raw) == expected, "Fixed selector report mismatch")
    report = json.loads(raw, parse_float=Decimal)
    require(report["kind"] == "syntheticStrategySelectorReport" and report["syntheticOnly"] is True and
            report["inputSha256"] == GOLDEN[case][INPUT][1] and report["protocolSha256"] == PROTOCOL_SHA and
            report["policySha256"] == ROUTER_PIN, "Wrong selector report provenance")
    return report


def scores(report, recipe):
    rows = []
    for session in report["sessions"]:
        arms = {c["constantArm"]: c["outcome"] for c in session["controls"]}
        arm = session["outcome"] if recipe == ROUTER else arms[recipe]
        net, ref = arm["resolvedNet"], arms["noTrade"]["resolvedNet"]
        rows.append(dict(sessionId=session["id"], split=session["split"], selectedArm=arm["arm"],
                         attempted=arm["intent"] is not None, fills=arm["fillCount"], remainingUnits=arm["remainingUnits"],
                         feesPaid=money(arm["feesPaid"]), slippagePaid=money(arm["slippagePaid"]),
                         cashMovement=money(arm["cashMovement"]), resolvedNet=money(net),
                         matchedNetMinusNoTrade=None if net is None or ref is None else money(net-ref)))
    splits = []
    for split in ["dev", "eval"]:
        rs = [r for r in rows if r["split"] == split]
        resolved = [Decimal(r["matchedNetMinusNoTrade"]) for r in rs if r["matchedNetMinusNoTrade"] is not None]
        splits.append(dict(split=split, sessions=len(rs), bothResolved=len(resolved),
                           unresolvedSessionIds=[r["sessionId"] for r in rs if r["matchedNetMinusNoTrade"] is None],
                           matchedResolvedOnlySubtotal=money(sum(resolved)), completeMatchedNet=money(sum(resolved))
                           if len(rs) == len(resolved) else None))
    return dict(sessions=rows, splits=splits)


def ledger(batch, pin, report_data):
    active = scheduled(batch)
    require(bool(active) == (report_data is not None), "Report presence contradicts sealed cohort")
    report = checked_report(batch["context"]["case"], report_data) if report_data is not None else None
    rows = []
    for a in batch["attempts"]:
        status = ("rejected" if a["admission"] == "rejected" else
                  "skippedAsSealed" if a["proposal"]["disposition"] == "skip" else "evaluated")
        evaluated = status == "evaluated"
        rows.append(dict(attempt=a, status=status, evaluationId=identity("egm.evaluation.v1", pin, a["attemptId"],
                         a["versionSha256"], sha(report_data)) if evaluated else None,
                         result=scores(report, a["proposal"]["recipe"]) if evaluated else None))
    return dict(schemaVersion=1, kind="syntheticStrategyBatchLedger", syntheticOnly=True, sealSha256=pin,
                batchSha256=batch["batchSha256"], selectorReportSha256=sha(report_data) if report_data is not None else None,
                scorerInvocations=int(bool(active)), evaluatedVersions=len(active), attempts=rows)


def evaluate(src, pin, release, dest):
    dest = new_target(dest)
    check_dir(src, {SEAL})
    raw = bounded(src/SEAL, SEAL_LIMIT)
    batch = recover(raw, pin)
    ctx = batch["context"]
    fixture = pinned_fixture(ctx["case"])
    build = build_bytes(release)
    require({name: sha(v) for name, v in build.items()} == ctx["releaseSha256"], "Release differs from seal")
    result, report = evaluate_captured(batch, pin, fixture, build)
    publish(dest, {SEAL: raw, **({REPORT: report} if report is not None else {})}, LEDGER, result)
    return dict(kind="batchEvaluated", sealSha256=pin, ledgerSha256=sha(result))


def evaluate_captured(batch, pin, fixture, build, *, executable="dotnet", environment=None):
    """Evaluate staged, previously validated in-memory inputs, with the same canonical result as the CLI."""
    ctx = batch["context"]
    report = None
    if scheduled(batch):
        with TemporaryDirectory(prefix="egm-batch-") as temp:
            stage = Path(temp)
            for name, data in build.items():
                write_synced(stage/name, data)
            write_synced(stage/INPUT, fixture)
            report = run_report(stage/BUILD[0], "strategy-selector-report", stage/INPUT, REPORT_PINS[ctx["case"]][0],
                                executable=executable, environment=environment)
    result = wire(ledger(batch, pin, report))
    require(len(result) <= LEDGER_LIMIT, "Ledger too large")
    return result, report


def verify_captured(seal_bytes, ledger_bytes, report_bytes, ledger_pin, seal_pin):
    """Return the reconstructed records for the very same bounded bytes used as evidence."""
    require(hexpin(ledger_pin) and sha(ledger_bytes) == ledger_pin, "External ledger digest mismatch")
    batch = recover(seal_bytes, seal_pin)
    expected = ledger(batch, seal_pin, report_bytes)
    require(ledger_bytes == wire(expected), "Ledger diverges from sealed admissions or verified scorer rows")
    return batch, expected


def capture_and_verify(src, ledger_pin, seal_pin):
    require(stat.S_ISDIR(src.lstat().st_mode), "Expected ledger directory")
    ledger_bytes = bounded(src/LEDGER, LEDGER_LIMIT)
    require(hexpin(ledger_pin) and sha(ledger_bytes) == ledger_pin, "External ledger digest mismatch")
    seal_bytes = bounded(src/SEAL, SEAL_LIMIT)
    context = recover(seal_bytes, seal_pin)
    use_report = bool(scheduled(context))
    check_dir(src, {LEDGER, SEAL} | ({REPORT} if use_report else set()))
    report_bytes = bounded(src/REPORT, REPORT_PINS[context["context"]["case"]][0]) if use_report else None
    batch, expected = verify_captured(seal_bytes, ledger_bytes, report_bytes, ledger_pin, seal_pin)
    return batch, expected, seal_bytes, ledger_bytes, report_bytes


def verify(src, ledger_pin, seal_pin):
    batch, expected, _, _, _ = capture_and_verify(src, ledger_pin, seal_pin)
    return dict(kind="batchLedgerVerified", case=batch["context"]["case"], sealSha256=seal_pin, ledgerSha256=ledger_pin,
                attempts=len(expected["attempts"]), evaluatedVersions=expected["evaluatedVersions"],
                scorerInvocations=expected["scorerInvocations"], syntheticOnly=True, rankingsComputed=False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="mode", required=True)
    se = commands.add_parser("seal")
    se.add_argument("proposals", type=Path)
    se.add_argument("case", choices=FIXTURES)
    se.add_argument("release_dir", type=Path)
    se.add_argument("new_seal_dir", type=Path)
    ev = commands.add_parser("evaluate")
    ev.add_argument("seal_dir", type=Path)
    ev.add_argument("expected_seal_sha256")
    ev.add_argument("release_dir", type=Path)
    ev.add_argument("new_ledger_dir", type=Path)
    ve = commands.add_parser("verify")
    ve.add_argument("ledger_dir", type=Path)
    ve.add_argument("expected_ledger_sha256")
    ve.add_argument("expected_seal_sha256")
    args = cli.parse_args()
    os.umask(0o077)
    try:
        if args.mode == "seal":
            result = seal(args.proposals, args.case, args.release_dir, args.new_seal_dir)
        elif args.mode == "evaluate":
            result = evaluate(args.seal_dir, args.expected_seal_sha256, args.release_dir, args.new_ledger_dir)
        else:
            result = verify(args.ledger_dir, args.expected_ledger_sha256, args.expected_seal_sha256)
        sys.stdout.buffer.write(wire(result))
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.TimeoutExpired) as error:
        print(f"Strategy batch failed: {error}", file=sys.stderr)
        raise SystemExit(1)
