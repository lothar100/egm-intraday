"""Exercise whole-archive intake using real recorded runs and independently pinned manifests."""
from copy import deepcopy
from hashlib import sha256
import json
import os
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


def run(dll, *args, zone="UTC"):
    return subprocess.run(["dotnet", dll, *args], capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
                          env=dict(os.environ, TZ=zone, LANG="C", DISPLAY="", WAYLAND_DISPLAY=""))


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


def verify(engine, client, evidence):
    def open_archive(path, pin, zone="UTC"):
        return run(client, "--paper-archive", path, "--manifest-sha256", pin, zone=zone)

    with TemporaryDirectory() as root:
        tmp = Path(root)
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
            if evidence:
                with (evidence / f"whole-paper-archive-{c}.json").open("xb") as f:
                    f.write(good_p.stdout)
            tested[c] = (directory, pin)

        good_dir, pin = tested["open"]
        original = {name: (good_dir / name).read_bytes() for name in (MANIFEST, LEDGER, RECEIPT, RECAP)}
        failed(run(client, "--paper-archive", good_dir), 2, "Usage")
        failed(open_archive(good_dir, "0" * 64), 1, "expected SHA-256")
        interrupted = tmp / "unpublished"
        interrupted.mkdir()
        (interrupted / ".archive-manifest.pending").write_bytes(original[MANIFEST])
        failed(open_archive(interrupted, pin), 1, MANIFEST)

        bad = tmp / "tampered"
        shutil.copytree(good_dir, bad)
        for name in (LEDGER, RECEIPT, RECAP):
            (bad / name).write_bytes(original[name][:-1] + b" ")
            failed(open_archive(bad, pin), 1, "member digest")
            (bad / name).write_bytes(original[name])
        (bad / MANIFEST).write_bytes(original[MANIFEST][:-1] + b" \n")
        failed(open_archive(bad, pin), 1, "expected SHA-256")
        failed(open_archive(bad, sha((bad / MANIFEST).read_bytes())), 1, "canonical")
        new_m = json.loads(original[MANIFEST])
        new_m["artifacts"]["../external.json"] = new_m["artifacts"].pop(RECAP)
        (bad / MANIFEST).write_bytes(pack(new_m))
        failed(open_archive(bad, sha(pack(new_m))), 1, "manifest shape")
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
        recap = json.loads(original[RECAP])
        recap["reproductionScenarioSha256"] = "0" * 64
        bad_pin = rewrite_archive(bad, json.loads(original[MANIFEST]), original[LEDGER], original[RECEIPT], pack(recap))
        failed(open_archive(bad, bad_pin), 1, "recap does not match")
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
        ):
            changed = deepcopy(rows)
            mutate(changed)
            raw = b"".join(pack(x) for x in changed)
            v, r = relink_ledger(raw, original[RECEIPT], original[RECAP])
            failed(open_archive(bad, rewrite_archive(bad, json.loads(original[MANIFEST]), raw, v, r)), 1, reason)

        # The producer only offers the two frozen cases. Use a separately materialized *test* archive
        # from an actual simulator/verification run to exercise a duplicate request's original link.
        trial = tmp / "duplicate-evidence"
        trial.mkdir()
        scenario = tmp / "duplicate-scenario.json"
        input_doc = json.loads(OPEN.read_bytes())
        input_doc["actions"].append(dict(input_doc["actions"][1], line=7))
        scenario.write_bytes(pack(input_doc))
        args = ["--scenario", scenario, "--max-quote-age-ms", "250"]
        paper = run(engine, "paper", QUOTES, *args)
        check(paper.returncode == 0 and not paper.stderr, paper.stderr)
        (trial / LEDGER).write_bytes(paper.stdout)
        args = ["--scenario", scenario, "--ledger", trial / LEDGER, "--max-quote-age-ms", "250"]
        verified = run(engine, "verify-ledger", QUOTES, *args)
        fresh_recap = run(engine, "paper-recap", QUOTES, *args)
        good(verified)
        fresh = good(fresh_recap)
        mm = json.loads(original[MANIFEST])
        mm["reproductionScenarioSha256"] = fresh["reproductionScenarioSha256"]
        trial_pin = rewrite_archive(trial, mm, paper.stdout, verified.stdout, fresh_recap.stdout)
        view = good(open_archive(trial, trial_pin))
        last = view["timeline"][-1]
        check(last["outcome"] == "duplicate" and last["originalActionIndex"] == 2 and
              last["reason"] == "duplicateId" and last["simulatedFill"] is None and
              last["heldUnitsAfter"] == 2 and last["orderAfter"]["cancelPending"] and
              view["session"]["paper"]["bookedCash"]["netCashMovement"] == "-200.06",
              "Duplicate action created economic effect or lost its original link")
    print("PASS: whole pinned archive lifecycle, request vs confirm, member/receipt/terminal corruption fails closed")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
