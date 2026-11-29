"""Seal and reproduce fixed reports from a retained synthetic offline run."""
import argparse
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import platform
import re
import secrets
import sys
from tempfile import TemporaryDirectory

# In isolated CLI mode Python does not add the script directory to sys.path.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from omarchy_paced_stream import emit
from paper_evaluation_queue import DIRECTORY, directory
from paper_operational_envelope import ENV, capture, measure_child, observed_signals, read_at, runtime_host
from portable_paper_checkpoint import PublicationUncertain, canonical, pin, sha, strict_json


ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = "focused-native-fixture-reports-v1"
BUILD_LIST = "focus-build.sha256"
REPORT_LIST = "reports.sha256"
SEAL_LIMIT = 16 << 10
MANIFEST_LIMIT = 64 << 10
ROLL = "Egm.RollingBarVariation"
OWNER = "Egm.PaperOwnerEvidence"
REPLAY = "Egm.Replay"
SHARED = {"Egm.Replay.dll": 2 << 20, "Egm.Snapshot.dll": 128 << 10}
APPS = {app: {f"{app}.dll": 128 << 10, f"{app}.deps.json": 16 << 10,
              f"{app}.runtimeconfig.json": 16 << 10} for app in (ROLL, OWNER)}
BUILD = {app: files for app, files in ((REPLAY, SHARED), *APPS.items())}
FIXTURES = {
    "bars": ("synthetic-rolling-bar-variation-v1.json", 2562, "b6e824b708ca98ea8b72ca7100afece7b8c8455fadc78ffc54f40fca253eb6da"),
    "joinPlan": ("synthetic-quote-bar-entry-plan-v1.json", 867, "21a855bd8d0e27b4c355371f298703eeb632b0df55a2200376910570d89210b9"),
    "joinQuotes": ("synthetic-quote-bar-entry-quotes-v1.jsonl", 1460, "baa6ae8d81de868aca30fc964b46281951b22d63c97bd63aa523bbb980489e6b"),
    "joinScenario": ("synthetic-quote-bar-entry-scenario-v1.json", 195, "90b8706c8487d691f194a3633549957a2fdba91661675b617bdee1e98d6f1a18"),
    "ownerPlan": ("synthetic-paper-owner-plan-v1.json", 416, "b98179a4e2fc67f005e1651b95766818eae1f1bf0cf83e49a1fb6b5427fd757a"),
    "ownerQuotes": ("synthetic-paper-marked-loss-quotes-v1.jsonl", 2355, "16642d1cd6b3d3ffed054b6690298306bbe4da59048f035a270543088782fee2"),
    "ownerScenario": ("synthetic-paper-owner-scenario-v1.json", 1254, "4ddc9ba33f832ff6f0248e4998eb1a3ef6ea42f9c8ed4d6e83f13b522c2c27a9"),
    "ownerRoster": ("synthetic-paper-owner-roster-v1.json", 2324, "e27c11e0ae47016d1c2c805253fbb6dbbcc5eef10fdf47481365b096b2976cb5"),
}
# IDs, paths, arguments and expected results come only from this trusted program.
RECIPES = {
    "bar-variation": (ROLL, "compute", ("bars",), ("52", "4", "3"),
                      "native-bar-variation.json", 1857, "5c65fdee7696623ce259fe7ec67f960de4ca17f0f1ef0b93cacb784a03faf45b"),
    "quote-bar-entry": (ROLL, "rehearse-entry", ("joinPlan", "bars", "joinQuotes", "joinScenario"), (),
                        "native-quote-bar-entry.json", 3551, "0cfb933764cb09af2c7b8e9826cab89f4bcde1cd762c3dafc5857029bca071b9"),
    "owner-sells": (OWNER, "rehearse", ("ownerPlan", "ownerQuotes", "ownerScenario", "ownerRoster"), (),
                    "native-paper-owner.json", 20637, "0709ebf403b66db6843b4d367d1e14e302321a32bc3e509a26131181f49d20c5"),
}
SUITE_MARKER = re.compile(rb"PASS: [1-9][0-9]{0,3} synthetic suites; no real-market, brokerage, service or desktop verification\.\n")
REPORT_LINE = re.compile(rb"([0-9a-f]{64})  ([a-z0-9][a-z0-9._-]{0,118}\.jsonl?)\n")
ISSUE = b"Focused offline evidence refused or unavailable.\n"


def require(ok):
    if not ok:
        raise ValueError("Invalid or unavailable focused native fixture evidence")


def descriptor(raw):
    return {"byteCount": len(raw), "sha256": sha(raw)}


def expected(size, digest):
    return {"byteCount": size, "sha256": digest}


def absolute(path):
    p = path if path.is_absolute() else Path.cwd() / path
    require(".." not in p.parts)
    # Linux resolves exactly two leading slashes as the same root, while
    # pathlib preserves a distinct "//" anchor for lexical containment.
    return Path("/").joinpath(*p.parts[1:])


@contextmanager
def beneath(parent, *parts):
    with ExitStack() as fds:
        fd = parent
        for name in parts:
            fd = os.open(name, DIRECTORY, dir_fd=fd)
            fds.callback(os.close, fd)
        yield fd


def identity(fd):
    stat = os.fstat(fd)
    return stat.st_dev, stat.st_ino


def validate_publication(output, parent, excluded, check):
    check()
    # Reject already moved/replaced names, including linked ancestors, and
    # verify that the actual bound output directory is outside the bound inputs.
    for path, fd in ((output.parent, parent), *excluded):
        with directory(path) as reopened:
            require(identity(reopened) == identity(fd))
    blocked = {identity(fd) for _, fd in excluded}
    walk = os.dup(parent)
    try:
        for _ in range(128):
            current = identity(walk)
            require(current not in blocked)
            with beneath(walk, "..") as above:
                if identity(above) == current:
                    return
                step = os.dup(above)
                os.close(walk)
                walk = step
        require(False)
    finally:
        os.close(walk)


def publish(output, parent, excluded, data, check):
    validate_publication(output, parent, excluded, check)
    pending = ".egm-focus-seal-" + secrets.token_hex(16)
    fd = os.open(pending, os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        validate_publication(output, parent, excluded, check)
        os.link(pending, output.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
        try:
            os.unlink(pending, dir_fd=parent)
            os.fsync(parent)
        except OSError as exc:
            # Once linked, never remove the completed final name on a sync failure.
            raise PublicationUncertain("focused seal") from exc
        check()
    finally:
        try:
            os.unlink(pending, dir_fd=parent)
        except OSError:
            pass


def fixed(relative_app, name):
    return f"bin/{relative_app}/release/{name}"


def guarded_build(root, apps, *, check_copies=False):
    with directory(root) as fd:
        return build_from_fd(fd, apps, check_copies=check_copies)


def build_from_fd(root, apps, *, check_copies=False):
    contents = {}
    for app in (REPLAY, *APPS):
        if app not in apps and app != REPLAY:
            continue
        with beneath(root, "bin", app, "release") as fd:
            names = BUILD[app]
            for name, limit in names.items():
                contents[fixed(app, name)] = read_at(fd, name, limit)
            if check_copies and app != REPLAY:
                for name, limit in SHARED.items():
                    require(read_at(fd, name, limit) == contents[fixed(REPLAY, name)])
    return contents


def build_inventory(contents):
    return "".join(f"{sha(raw)}  {path}\n" for path, raw in contents.items()).encode("ascii")


def captured_fixtures(root, identifiers):
    with directory(root) as folder:
        return fixtures_from_fd(folder, identifiers)


def fixtures_from_fd(folder, identifiers):
    result = {}
    for key, (name, length, digest) in FIXTURES.items():
        if key in identifiers:
            content = read_at(folder, name, length)
            require(descriptor(content) == expected(length, digest))
            result[key] = content
    return result


def bindings():
    fixtures = {k: expected(size, digest) for k, (_, size, digest) in FIXTURES.items()}
    recipes = {k: {"fixtures": list(inputs), "report": name, **expected(size, digest)}
               for k, (_, _, inputs, _, name, size, digest) in RECIPES.items()}
    return fixtures, recipes


def seal_doc(commit, tree, build_list, report_list, marker, build_shapes):
    fixtures, recipes = bindings()
    return dict(schemaVersion=1, protocol=PROTOCOL, kind="focusedFixtureEvidenceSeal", syntheticOnly=True,
                declaredSourceCommit=commit, declaredSourceTree=tree, retainedBuildListSha256=build_list,
                retainedReportListSha256=report_list, retainedRunMarkerSha256=marker,
                build=build_shapes, fixtures=fixtures, recipes=recipes)


def report_inventory(raw):
    matched = {}
    ordered = []
    for line in raw.splitlines(keepends=True):
        match = REPORT_LINE.fullmatch(line)
        require(match is not None)
        digest, name = (value.decode("ascii") for value in match.groups())
        require(name not in matched and len(ordered) < 512)
        matched[name] = digest
        ordered.append(name)
    require(ordered == sorted(ordered, key=lambda n: (n.endswith(".jsonl"), n)))
    return matched


def seal(evidence, fixture_root, build_pin, report_pin, commit, tree, output, check):
    require(pin(build_pin, 64) and pin(report_pin, 64) and pin(commit, 40) and pin(tree, 40))
    evidence, fixture_root, output = map(absolute, (evidence, fixture_root, output))
    roots = (evidence, fixture_root, ROOT)
    require(output.name and all(not output.is_relative_to(root) for root in roots))
    with ExitStack() as stack:
        evidence_fd, fixture_fd, root_fd = [stack.enter_context(directory(root)) for root in roots]
        output_fd = stack.enter_context(directory(output.parent))
        excluded = tuple(zip(roots, (evidence_fd, fixture_fd, root_fd), strict=True))
        builds = read_at(evidence_fd, BUILD_LIST, MANIFEST_LIMIT)
        reports = read_at(evidence_fd, REPORT_LIST, MANIFEST_LIMIT)
        marker = read_at(evidence_fd, "PASS", 256)
        require(sha(builds) == build_pin and sha(reports) == report_pin and SUITE_MARKER.fullmatch(marker))
        listed = report_inventory(reports)
        with beneath(evidence_fd, "reports") as fd:
            for _, _, _, _, name, length, digest in RECIPES.values():
                require(listed.get(name) == digest)
                require(descriptor(read_at(fd, name, length)) == expected(length, digest))
        with beneath(evidence_fd, "build") as fd:
            checked = build_from_fd(fd, APPS, check_copies=True)
        require(build_inventory(checked) == builds)
        fixtures_from_fd(fixture_fd, FIXTURES)
        result = canonical(seal_doc(commit, tree, build_pin, report_pin, sha(marker),
                                    {path: descriptor(raw) for path, raw in checked.items()}))
        require(len(result) <= SEAL_LIMIT)
        publish(output, output_fd, excluded, result, check)
    return canonical(dict(schemaVersion=1, kind="focusedFixtureEvidenceSealed", syntheticOnly=True,
                          evidenceSealSha256=sha(result), byteCount=len(result), fullSuiteVerified=False))


def load_seal(path, wanted, build_sha):
    require(pin(wanted, 64) and pin(build_sha, 64))
    raw = capture(absolute(path), SEAL_LIMIT)
    require(sha(raw) == wanted)
    obj = strict_json(raw)
    require(type(obj) is dict)
    commit, tree = obj.get("declaredSourceCommit"), obj.get("declaredSourceTree")
    manifests = (obj.get("retainedBuildListSha256"), obj.get("retainedReportListSha256"),
                 obj.get("retainedRunMarkerSha256"))
    require(pin(commit, 40) and pin(tree, 40) and all(pin(h, 64) for h in manifests) and manifests[0] == build_sha)
    shapes = obj.get("build")
    limits = {fixed(app, name): limit for app, files in BUILD.items() for name, limit in files.items()}
    require(type(shapes) is dict and set(shapes) == set(limits))
    for path, info in shapes.items():
        require(type(info) is dict and set(info) == {"byteCount", "sha256"} and type(info["byteCount"]) is int
                and 0 < info["byteCount"] <= limits[path] and pin(info["sha256"], 64))
    # Reconstruct the original build list; do not trust cross-fields even with an outer seal pin.
    raw_list = "".join(f"{shapes[path]['sha256']}  {path}\n" for path in limits).encode("ascii")
    require(sha(raw_list) == manifests[0] and raw == canonical(seal_doc(commit, tree, *manifests, shapes)))
    return obj


def run(selection, seal_path, seal_sha, build_sha, root, fixture_root, dotnet, host_sha, raw_result, stopped):
    require(sys.platform.startswith("linux") and platform.machine() == "x86_64")
    require(selection in (*RECIPES, "all") and (not raw_result or selection != "all"))
    full = load_seal(seal_path, seal_sha, build_sha)
    order = tuple(RECIPES) if selection == "all" else (selection,)
    wanted = [RECIPES[k] for k in order]
    require(pin(host_sha, 64))
    runtime_host(dotnet, host_sha)
    build = guarded_build(absolute(root), {row[0] for row in wanted})
    require(all(descriptor(value) == full["build"][slot] for slot, value in build.items()))
    inputs = captured_fixtures(absolute(fixture_root), {key for row in wanted for key in row[2]})
    require(stopped() is None)
    reports = []
    # Staged files are fresh private regular files. No original input is opened again by us or any child.
    with TemporaryDirectory(prefix="egm-focus-") as scratch:
        work = Path(scratch)
        for slot, data in build.items():
            (work / Path(slot).name).write_bytes(data)
        for key, data in inputs.items():
            (work / FIXTURES[key][0]).write_bytes(data)
        environment = ENV | dict(HOME=scratch, TMPDIR=scratch, DOTNET_CLI_HOME=scratch,
                                 DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1")
        for name, (app, verb, used, tail, report, length, digest) in zip(order, wanted, strict=True):
            require(stopped() is None)
            argv = [str(dotnet), "exec", str(work / f"{app}.dll"), verb]
            for key in used:
                filename, _, fixture_sha = FIXTURES[key]
                argv.extend((str(work / filename), fixture_sha))
            argv.extend(tail)
            limit = dict(childWallMs=15_000, stdoutBytes=length, stderrBytes=1024,
                         combinedStreamBytes=length + 1024)
            child = measure_child(argv, work, environment, limit, stopped)
            require(child.stop is None and child.exit_code == 0 and not child.stderr and
                    descriptor(child.stdout) == expected(length, digest))
            reports.append((name, report, child.stdout))
    require(stopped() is None)
    if raw_result:
        return reports[0][2]
    return canonical(dict(schemaVersion=1, kind="focusedFixtureReproduced", protocol=PROTOCOL, syntheticOnly=True,
                          fullSuiteVerified=False, evidenceSealSha256=seal_sha,
                          reports=[dict(recipe=k, role=report, **descriptor(raw)) for k, report, raw in reports]))


class Interrupted(Exception):
    pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    ls = sub.add_parser("build-list", help="fingerprint fixed build slots (used by the full offline runner)")
    ls.add_argument("build", type=Path)
    record = sub.add_parser("seal", help="bind selected guarded reports to retained build inventory")
    record.add_argument("evidence", type=Path)
    record.add_argument("fixtures", type=Path)
    record.add_argument("build_pin")
    record.add_argument("report_pin")
    record.add_argument("declared_commit")
    record.add_argument("declared_tree")
    record.add_argument("new_seal", type=Path)
    check = sub.add_parser("run", help="re-run only one or all fixed selected synthetic fixtures")
    check.add_argument("recipe", choices=(*RECIPES, "all"))
    check.add_argument("seal", type=Path)
    check.add_argument("seal_pin")
    check.add_argument("build_pin")
    check.add_argument("build", type=Path)
    check.add_argument("fixtures", type=Path)
    check.add_argument("dotnet", type=Path)
    check.add_argument("host_pin")
    check.add_argument("--raw", action="store_true", help="return exact verified native bytes (one recipe only)")
    args = parser.parse_args()
    os.umask(0o077)
    with observed_signals() as stopped:
        def pending():
            if stopped() is not None:
                raise Interrupted()

        try:
            require(sys.flags.isolated)
            if args.action == "build-list":
                result = build_inventory(guarded_build(absolute(args.build), APPS, check_copies=True))
            elif args.action == "seal":
                result = seal(args.evidence, args.fixtures, args.build_pin, args.report_pin,
                              args.declared_commit, args.declared_tree, args.new_seal, pending)
            else:
                result = run(args.recipe, args.seal, args.seal_pin, args.build_pin, args.build, args.fixtures,
                             args.dotnet, args.host_pin, args.raw, stopped)
            pending()
            emit(1, result, pending)
            pending()
            return 0
        except (OSError, ValueError, TypeError, RecursionError, PublicationUncertain, Interrupted):
            if stopped() is None:
                try:
                    emit(2, ISSUE, pending)
                except (OSError, ValueError, Interrupted):
                    pass
            return 128 + stopped() if stopped() is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
