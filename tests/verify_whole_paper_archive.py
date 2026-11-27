"""Exercise whole-archive intake using real recorded runs and independently pinned manifests."""
from copy import deepcopy
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
RECORDER = ROOT / "ops/record_paper_session.py"
QUOTES = ROOT / "fixtures/synthetic-quotes.jsonl"
OPEN = ROOT / "fixtures/synthetic-paper-recap-open-scenario.json"
MANIFEST, LEDGER, RECEIPT, RECAP = ("archive-manifest.json", "paper-ledger.jsonl", "ledger-verification.json",
                                    "paper-recap.json")


def check(ok, reason):
    if not ok:
        raise AssertionError(reason)


def sha(raw):
    return sha256(raw).hexdigest()


def pack(doc):
    return (json.dumps(doc, ensure_ascii=True, separators=(",", ":")) + "\n").encode()


def member(raw):
    return dict(byteCount=len(raw), sha256=sha(raw))


def run(dll, *args, zone="UTC", runtime="", wayland=""):
    return subprocess.run(["dotnet", dll, *args], capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
                          env=dict(os.environ, TZ=zone, LANG="C", DISPLAY="", WAYLAND_DISPLAY=wayland,
                                   XDG_RUNTIME_DIR=str(runtime), WAYLAND_SOCKET=""))


def good(p):
    check(p.returncode == 0 and not p.stderr and p.stdout.endswith(b"\n"), (p.returncode, p.stderr))
    return json.loads(p.stdout)


def failed(p, rc, reason):
    check(p.returncode == rc and not p.stdout and reason.encode().lower() in p.stderr.lower(),
          (p.returncode, p.stderr, reason))


def record(case, engine, path):
    return good(subprocess.run([sys.executable, "-B", RECORDER, case, engine.parent, path],
                               capture_output=True, timeout=35))


def rewrite_archive(path, m, ledger, receipt, recap):
    for name, raw in ((LEDGER, ledger), (RECEIPT, receipt), (RECAP, recap)):
        (path / name).write_bytes(raw)
        m["artifacts"][name] = member(raw)
    raw_manifest = pack(m)
    (path / MANIFEST).write_bytes(raw_manifest)
    return sha(raw_manifest)


def relink_ledger(raw, receipt, recap):
    v, r = json.loads(receipt), json.loads(recap)
    v.update(ledgerSha256=sha(raw), byteCount=len(raw))
    r.update(ledgerSha256=sha(raw), ledgerByteCount=len(raw))
    return pack(v), pack(r)


def build_test_archive(engine, tmp, name, input_doc, original_manifest, quotes=QUOTES, max_quote_age_ms=250):
    directory = tmp / name
    directory.mkdir()
    scenario = tmp / f"{name}-scenario.json"
    scenario.write_bytes(pack(input_doc))
    args = ["--scenario", scenario, "--max-quote-age-ms", str(max_quote_age_ms)]
    paper = run(engine, "paper", quotes, *args)
    check(paper.returncode == 0 and not paper.stderr, paper.stderr)
    (directory / LEDGER).write_bytes(paper.stdout)
    args = ["--scenario", scenario, "--ledger", directory / LEDGER, "--max-quote-age-ms", str(max_quote_age_ms)]
    verified = run(engine, "verify-ledger", quotes, *args)
    fresh_recap = run(engine, "paper-recap", quotes, *args)
    good(verified)
    fresh = good(fresh_recap)
    m = json.loads(original_manifest)
    m["quoteSha256"] = fresh["quoteSha256"]
    m["reproductionScenarioSha256"] = fresh["reproductionScenarioSha256"]
    return directory, rewrite_archive(directory, m, paper.stdout, verified.stdout, fresh_recap.stdout)


def verify(engine, client, evidence):
    def open_archive(path, pin, zone="UTC"):
        return run(client, "--paper-archive", path, "--manifest-sha256", pin, zone=zone)

    def native(path, pin, **env):
        return run(client, "--native-paper-archive-plan", path, "--manifest-sha256", pin, **env)

    def gtk(path, pin, **env):
        return run(client, "--gtk-paper-archive", path, "--manifest-sha256", pin, **env)

    with TemporaryDirectory() as root:
        tmp = Path(root)
        no_compositor = tmp / "no-compositor"
        no_compositor.mkdir(mode=0o700)
        fake_display = dict(runtime=no_compositor, wayland="no-wayland-socket")
        tested = {}
        for c in ("flat", "open"):
            directory = tmp / c
            ack = record(c, engine, directory)
            pin = ack["archiveManifestSha256"]
            # A name outside the three member paths must not be interpreted as an archive member.
            (directory / "ignored.txt").write_text("Not part of this archive.\n")
            good_p = open_archive(directory, pin)
            data = good(good_p)
            check(open_archive(directory, pin, "America/New_York").stdout == good_p.stdout and
                  data["archiveManifestSha256"] == pin and data["fixtureCase"] == c and data["readOnly"] and
                  data["status"] == "endedNotCurrent" and not data["liveAvailable"] and not data["controlsAvailable"] and
                  data["artifactCheck"] == "matchedExpectedManifestAndAllThreeMemberDigests",
                  "Archive was stale-unmarked or tied to host settings")
            headless = run(client, "--paper-recap", directory / RECAP, "--sha256", ack["recapSha256"])
            check(data["session"] == good(headless), "Whole archive altered the validated recap view")
            rows = data["timeline"]
            ledger = [json.loads(line) for line in (directory / LEDGER).read_bytes().splitlines()[:-1]]
            check(len(rows) == len(ledger) and all(
                (row["actionIndex"], row["quoteLine"], row["actionType"], row["requestedSide"], row["requestedUnits"],
                 row["outcome"], row["reason"], row["quoteGate"], row["heldUnitsAfter"], row["orderAfter"]) ==
                (a["index"], a["line"], a["type"], a["side"], a["units"], a["outcome"], a["reason"], a["quoteResult"],
                 a["position"], a["order"]) for row, a in zip(rows, ledger)), "Ordered post-action data changed")
            requested = rows[2]
            check(requested["actionType"] == "requestCancel" and requested["outcome"] == "accepted" and
                  requested["quoteGate"] == "duplicate" and requested["orderAfter"]["cancelPending"] and
                  requested["orderAfter"]["outstanding"] == 3, "Cancellation request was lost or depicted as canceled")
            if c == "flat":
                check([r["heldUnitsAfter"] for r in rows] == [0, 2, 2, 3, 3, 3, 0] and
                      rows[3]["simulatedFill"]["units"] == 1 and rows[3]["orderAfter"]["cancelPending"] and
                      rows[4]["actionType"] == "confirmCancel" and rows[4]["orderAfter"]["lifecycle"] == "canceled" and
                      rows[4]["orderAfter"]["outstanding"] == 0 and not rows[4]["orderAfter"]["cancelPending"],
                      "Full lifecycle lost intervening fill or changed cancellation state")
            else:
                check(rows[3]["quoteLine"] == requested["quoteLine"] and rows[3]["quoteGate"] == "duplicate" and
                      rows[3]["outcome"] == "rejected" and rows[3]["reason"] == "quoteNotReady" and
                      rows[3]["simulatedFill"] is None and rows[3]["orderAfter"] == requested["orderAfter"] and
                      data["session"]["paper"]["finalRecordedExposure"]["disposition"] == "unresolvedAtReplayEnd",
                      "Quote-blocked fill changed pending exposure or lost distinct action outcome")
            plan_p = native(directory, pin)
            plan = good(plan_p)
            check(plan_p.stdout == native(directory, pin, zone="America/New_York", **fake_display).stdout and
                  plan["kind"] == "omarchyArchivedPaperLifecycleWindowPlan" and plan["archiveManifestSha256"] == pin and
                  plan["status"] == "endedNotCurrent" and plan["fixtureCase"] == c and plan["readOnly"] and
                  not plan["controlsAvailable"] and not plan["liveAvailable"] and
                  not any(k in plan for k in ("cursor", "selectedRunId", "revision")), "Native plan labels or identity")
            explorer, paper, detail, live = plan["initialWindows"]
            check([x["role"] for x in (explorer, paper, detail, live)] == ["explorer", "paper", "detail", "liveDisabled"] and
                  [x["role"] for x in (explorer, paper, detail, live) if x.get("scrollable")] == ["detail"] and
                  all("Replay ended; this is not current state." in w["body"] for w in plan["initialWindows"]) and
                  pin in explorer["body"] and "all three member digests" in explorer["body"] and
                  "does not rerun the ledger or authenticate its sender" in explorer["body"] and
                  "Cash movement is not profit or loss." in paper["body"] and "Live view unavailable." in live["body"],
                  "Native roles, read-only archive provenance and no live controls")
            blocks = detail["body"].split("\n\n")[2:]
            check(len(blocks) == len(rows) and all(
                block.startswith(f'Action {row["actionIndex"]}, quote {row["quoteLine"]}: ') and
                f'Quote gate: {row["quoteGate"]}.' in block and f'Held units after action: {row["heldUnitsAfter"]}.' in block
                for block, row in zip(blocks, rows)), "Native action count, chronology, gate or exposure drifted")
            check("Request cancellation" in blocks[2] and "Action outcome: accepted. Quote gate: duplicate." in blocks[2] and
                  "3 outstanding, 2 filled, 0 canceled; cancellation pending." in blocks[2],
                  "Native UI depicted a request as a confirmation or lost its quote gate")
            if c == "flat":
                check("Simulated fill: buy 1 at 100.05; fill F2." in blocks[3] and "cancellation pending." in blocks[3] and
                      "Confirm cancellation" in blocks[4] and "0 outstanding, 3 filled, 2 canceled; cancellation not pending." in blocks[4] and
                      "Flat in the recorded replay." in paper["body"], "Native archive lost fill before confirmation")
                check("Simulated fill: sell 3 at 100.09; fill F3." in blocks[-1] and
                      "Target order after action: sell S, filled; 0 outstanding, 3 filled, 0 canceled" in blocks[-1] and
                      blocks[-1].endswith("Held units after action: 0."), "Native archive lost final simulated close")
            else:
                check("Action outcome: rejected (quoteNotReady). Quote gate: duplicate." in blocks[3] and
                      "No simulated fill." in blocks[3] and "cancellation pending." in blocks[3] and
                      "Working buy B: 3 outstanding, cancellation pending." in paper["body"],
                      "Native archive merged same-anchor outcomes or flattened residual exposure")
            if evidence:
                for prefix, output in (("whole-paper-archive", good_p), ("native-whole-paper-archive", plan_p)):
                    with (evidence / f"{prefix}-{c}.json").open("xb") as f:
                        f.write(output.stdout)
            tested[c] = (directory, pin)

        good_dir, pin = tested["open"]
        original = {name: (good_dir / name).read_bytes() for name in (MANIFEST, LEDGER, RECEIPT, RECAP)}
        failed(run(client, "--paper-archive", good_dir), 2, "Usage")
        failed(open_archive(good_dir, "0" * 64), 1, "expected SHA-256")
        failed(run(client, "--native-paper-archive-plan", good_dir), 2, "Usage")
        failed(gtk(good_dir, pin), 3, "no GTK initialization")
        failed(native(good_dir, sha(original[RECAP])), 1, "expected SHA-256")
        failed(gtk(good_dir, "0" * 64, **fake_display), 1, "expected SHA-256")
        failed(gtk(good_dir, "0" * 64), 1, "expected SHA-256")
        interrupted = tmp / "unpublished"
        interrupted.mkdir()
        (interrupted / ".archive-manifest.pending").write_bytes(original[MANIFEST])
        failed(open_archive(interrupted, pin), 1, MANIFEST)
        failed(native(interrupted, pin), 1, MANIFEST)
        failed(gtk(interrupted, pin, **fake_display), 1, MANIFEST)

        bad = tmp / "tampered"
        shutil.copytree(good_dir, bad)
        for name in (LEDGER, RECEIPT, RECAP):
            (bad / name).write_bytes(original[name][:-1] + b" ")
            failed(open_archive(bad, pin), 1, "member digest")
            failed(native(bad, pin), 1, "member digest")
            failed(gtk(bad, pin, **fake_display), 1, "member digest")
            (bad / name).write_bytes(original[name])
        (bad / MANIFEST).write_bytes(original[MANIFEST][:-1] + b" \n")
        failed(open_archive(bad, pin), 1, "expected SHA-256")
        failed(open_archive(bad, sha((bad / MANIFEST).read_bytes())), 1, "canonical")
        new_m = json.loads(original[MANIFEST])
        new_m["artifacts"]["../external.json"] = new_m["artifacts"].pop(RECAP)
        (bad / MANIFEST).write_bytes(pack(new_m))
        failed(open_archive(bad, sha(pack(new_m))), 1, "manifest shape")
        for field in ("buildSha256", "artifacts", "quoteSha256", "reproductionScenarioSha256"):
            manifest = json.loads(original[MANIFEST])
            manifest[field] = None
            raw = pack(manifest)
            (bad / MANIFEST).write_bytes(raw)
            for result in (open_archive(bad, sha(raw)), native(bad, sha(raw)), gtk(bad, sha(raw), **fake_display)):
                failed(result, 1, "manifest shape")
        manifest = json.loads(original[MANIFEST])
        manifest["artifacts"][RECAP]["sha256"] = None
        raw = pack(manifest)
        (bad / MANIFEST).write_bytes(raw)
        failed(open_archive(bad, sha(raw)), 1, "manifest shape")
        (bad / MANIFEST).write_bytes(original[MANIFEST])
        (bad / RECAP).unlink()
        (bad / RECAP).symlink_to(good_dir / RECAP)
        failed(open_archive(bad, pin), 1, "ordinary local archive file")
        (bad / RECAP).unlink()
        os.mkfifo(bad / RECAP, mode=0o600)
        failed(open_archive(bad, pin), 1, "byte count")
        (bad / RECAP).unlink()
        (bad / RECAP).write_bytes(original[RECAP])
        failed(open_archive(bad, pin.upper()), 1, "Expected the manifest SHA-256")

        # Recalculate attacker-controlled test pins to exercise consistency checks after raw byte matching.
        rec = json.loads(original[RECEIPT])
        rec["ledgerSha256"] = "0" * 64
        bad_pin = rewrite_archive(bad, json.loads(original[MANIFEST]), original[LEDGER], pack(rec), original[RECAP])
        failed(open_archive(bad, bad_pin), 1, "receipt does not match")
        failed(native(bad, bad_pin), 1, "receipt does not match")
        failed(gtk(bad, bad_pin, **fake_display), 1, "receipt does not match")
        recap = json.loads(original[RECAP])
        recap["reproductionScenarioSha256"] = "0" * 64
        bad_pin = rewrite_archive(bad, json.loads(original[MANIFEST]), original[LEDGER], original[RECEIPT], pack(recap))
        failed(open_archive(bad, bad_pin), 1, "recap does not match")
        for field in ("quoteGateCounts", "fills", "rejections", "bookedCash", "quoteSha256",
                      "reproductionScenarioSha256", "ledgerSha256"):
            recap = json.loads(original[RECAP])
            recap[field] = None
            bad_pin = rewrite_archive(bad, json.loads(original[MANIFEST]), original[LEDGER], original[RECEIPT], pack(recap))
            for result in (open_archive(bad, bad_pin), native(bad, bad_pin), gtk(bad, bad_pin, **fake_display)):
                failed(result, 1, "paper recap JSON structure")
        # Real CLI evidence at a different age is not interchangeable with the fixed archive contract.
        original_recap = json.loads(original[RECAP])
        age_variant, age_pin = build_test_archive(engine, tmp, "different-age",
            json.loads(OPEN.read_bytes()), original[MANIFEST],
            max_quote_age_ms=251)
        other_recap = json.loads((age_variant / RECAP).read_bytes())
        check(original_recap["maxQuoteAgeMs"] == 250 and other_recap["maxQuoteAgeMs"] == 251 and
              all(original_recap[k] == other_recap[k] for k in ("quoteSha256", "quoteCount")),
              "The two real runs must use the same tape at different age settings")
        manifest = json.loads((age_variant / MANIFEST).read_bytes())
        repinned = pack(dict(manifest, maxQuoteAgeMs=251))
        for present in (open_archive, native, gtk):
            failed(present(age_variant, age_pin), 1, "recap does not match")
        (age_variant / MANIFEST).write_bytes(repinned)
        for present in (open_archive, native, gtk):
            failed(present(age_variant, sha(repinned)), 1, "manifest shape")
        no_end = b"\n".join(original[LEDGER].splitlines()[:-1]) + b"\n"
        v, r = relink_ledger(no_end, original[RECEIPT], original[RECAP])
        failed(open_archive(bad, rewrite_archive(bad, json.loads(original[MANIFEST]), no_end, v, r)), 1, "ledger is incomplete")
        rows = [json.loads(x) for x in original[LEDGER].splitlines()]
        for mutate, reason in (
            (lambda rs: rs[0]["order"].update(cancelPending=True), "did not start clean"),
            (lambda rs: rs[1]["order"].update(filled=3, outstanding=2), "prior order state"),
            (lambda rs: rs[2]["order"].update(cancelPending=False), "did not remain pending"),
            (lambda rs: rs[2].update(index=4), "action order or shape"),
            (lambda rs: rs[3].update(position=0), "position does not match"),
            (lambda rs: rs[-1].update(workingOrderId=None), "working order does not match"),
            (lambda rs: rs[-1].update(orders=None), "terminal ledger shape"),
        ):
            changed = deepcopy(rows)
            mutate(changed)
            raw = b"".join(pack(x) for x in changed)
            v, r = relink_ledger(raw, original[RECEIPT], original[RECAP])
            inconsistent = rewrite_archive(bad, json.loads(original[MANIFEST]), raw, v, r)
            failed(open_archive(bad, inconsistent), 1, reason)
            if reason in ("did not remain pending", "working order does not match"):
                failed(native(bad, inconsistent), 1, reason)
                failed(gtk(bad, inconsistent, **fake_display), 1, reason)

        # The producer only offers the two frozen cases. Use a separately materialized *test* archive
        # from an actual simulator/verification run to exercise a duplicate request's original link.
        input_doc = json.loads(OPEN.read_bytes())
        input_doc["actions"].append(dict(input_doc["actions"][1], line=7))
        trial, trial_pin = build_test_archive(engine, tmp, "duplicate-evidence", input_doc, original[MANIFEST])
        view = good(open_archive(trial, trial_pin))
        last = view["timeline"][-1]
        check(last["outcome"] == "duplicate" and last["originalActionIndex"] == 2 and
              last["reason"] == "duplicateId" and last["simulatedFill"] is None and
              last["heldUnitsAfter"] == 2 and last["orderAfter"]["cancelPending"] and
              view["session"]["paper"]["bookedCash"]["netCashMovement"] == "-200.06",
              "Duplicate action created economic effect or lost its original link")
        duplicate_body = good(native(trial, trial_pin))["initialWindows"][2]["body"].split("\n\n")[-1]
        check("Action 5, quote 7: Fill" in duplicate_body and
              "Action outcome: duplicate (duplicateId); repeats action 2. Quote gate: ready." in duplicate_body and
              "No simulated fill." in duplicate_body, "Native archive lost duplicate link or confused action and quote")

        base = json.loads(OPEN.read_bytes())
        n = 1000 - len(base["actions"])
        base["actions"] += [dict(line=7, type="fill", id=f"D{i}", orderId="unknown", units=1) for i in range(n)]
        dense, dense_pin = build_test_archive(engine, tmp, "dense-evidence", base, original[MANIFEST])
        dense_body = good(native(dense, dense_pin))["initialWindows"][2]["body"]
        check("Ordered scripted actions (1000):" in dense_body and
              list(map(int, re.findall(r"^Action (\d+), quote", dense_body, re.M))) == list(range(1, 1001)) and
              "Action 1000, quote 7: Fill; target order unknown; action ID D995" in dense_body and
              dense_body.endswith("Held units after action: 2."), "Scrollable native archive dropped or truncated rows")
        base["actions"] = []
        empty, empty_pin = build_test_archive(engine, tmp, "empty-evidence", base, original[MANIFEST])
        empty_body = good(native(empty, empty_pin))["initialWindows"][2]["body"]
        check(empty_body.endswith("Ordered scripted actions (0):\n\nNone recorded."), "Native empty archive invented actions")
    archive_probe_p = run(client, "--gtk-paper-archive-probe")
    archive_probe = good(archive_probe_p)
    base_probe = good(run(client, "--gtk-probe"))
    check(not archive_probe["displayInitialized"] and archive_probe["kind"] == "gtk3SymbolProbe" and
          [lib["library"] for lib in base_probe["libraries"]] == [lib["library"] for lib in archive_probe["libraries"]] and
          all(set(old["missingExports"]) <= set(new["missingExports"])
              for old, new in zip(base_probe["libraries"], archive_probe["libraries"])) and
          (archive_probe["exportsAvailable"] == all(lib["loadable"] and not lib["missingExports"]
                                                   for lib in archive_probe["libraries"])),
          "Archive probe invented display behavior or omitted dependencies")
    if evidence:
        with (evidence.parent / "gtk-archive-symbols.json").open("xb") as f:
            f.write(archive_probe_p.stdout)
    print("PASS: whole pinned archive, request vs confirm, corrupt artifacts fail closed, native static lifecycle incl. 1000 actions")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
