"""Verify provenance joins and exact fill-marker geometry for ended paper archives."""
from copy import deepcopy
from decimal import Decimal, localcontext
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from verify_whole_paper_archive import (LEDGER, MANIFEST, OPEN, QUOTES, RECAP, RECEIPT, build_test_archive,
    check, failed, good, pack, record, relink_ledger, rewrite_archive, run, sha)
from verify_recorded_quote_chart import CHART_SHA, RECEIPT_SHA

PLAN = "--native-archived-quote-chart-plan"
GTK = "--gtk-archived-quote-chart"
EVIDENCE_SHA = "254dd41d67accc154ccd6b3596ca4072dbf5583bf2836fe3581820cb880a60b6"


def verify(engine, preview, trace, work):
    tape = work / "quotes-receipt.json"
    output = run(engine, "recorded-quote-receipt", QUOTES, "--max-quote-age-ms", "250")
    receipt = good(output)
    check(sha(output.stdout) == RECEIPT_SHA, "The original quote receipt changed")
    tape.write_bytes(output.stdout)

    def call(directory, mpin, quote=tape, qpin=RECEIPT_SHA, mode=PLAN, **kwargs):
        return run(preview, mode, directory, "--manifest-sha256", mpin,
                   quote, "--receipt-sha256", qpin, **kwargs)

    def archive(directory, pin, mode="--paper-archive"):
        return run(preview, mode, directory, "--manifest-sha256", pin)

    chart_only = run(preview, "--native-recorded-quotes-plan", trace, tape, "--sha256", RECEIPT_SHA)
    reference = good(chart_only)["initialWindows"][-1]
    check(sha(chart_only.stdout) == CHART_SHA and "archiveMarkers" not in reference["recordedQuotes"],
          "Existing unflagged chart now displays archive evidence")

    summary = {}
    cases = {}
    for case, expected, forecast in (
        ("open", [(3, 3, 100.03, [2], 1, 0)], 4),
        ("flat", [(3, 3, 100.03, [2], 1, 0), (7, 5, 100.05, [4], 1, 0),
                  (18, 16, 100.09, [7], 0, 1)], 7),
    ):
        directory = work / case
        ack = record(case, engine, directory)
        pin = ack["archiveManifestSha256"]
        cases[case] = (directory, pin)
        old = good(archive(directory, pin))
        spec = good(archive(directory, pin, "--native-paper-archive-plan"))
        result = call(directory, pin)
        overlay = good(result)
        check(result.stdout == call(directory, pin, zone="America/New_York").stdout and
              overlay["schemaVersion"] == 1 and overlay["kind"] == "omarchyArchivedQuoteChartWindowPlan" and
              overlay["status"] == "endedNotCurrent" and overlay["fixtureCase"] == case and
              overlay["readOnly"] and not overlay["controlsAvailable"] and not overlay["liveAvailable"] and
              overlay["archiveManifestSha256"] == pin and
              overlay["ledgerSha256"] == sha((directory/LEDGER).read_bytes()) and
              overlay["quoteReceiptSha256"] == RECEIPT_SHA and overlay["quoteSha256"] == sha(QUOTES.read_bytes()) and
              overlay["maxQuoteAgeMs"] == 250, "Wrong identity, archive or quote provenance or permission")
        windows = overlay["initialWindows"]
        check(windows[:-1] == spec["initialWindows"] and len(windows) == 5 and
              [w["role"] for w in windows] == ["explorer","paper","detail","liveDisabled","recordedQuotes"] and
              len({w["title"] for w in windows}) == 5, "Overlay changed original archive window plans")
        check(windows[2]["scrollable"] and f"Ordered scripted actions ({forecast}):" in windows[2]["body"] and
              pin in windows[-1]["body"] and "not a replay or authentication" in windows[-1]["body"] and
              "HISTORICAL" in windows[-1]["title"] and "Violet diamond" in windows[-1]["body"],
              "Archive timeline missing or UI scope misleading")
        plot = dict(windows[-1]["recordedQuotes"])
        markers = plot.pop("archiveMarkers")
        check(plot == reference["recordedQuotes"], "A marker changed pure quote prices, segments or provenance")
        actions = overlay["actions"]
        check(len(actions) == forecast and [a["action"] for a in actions] == old["timeline"],
              "Recorded diagnostics lost, reordered or inferred")
        for action in actions:
            original = action["action"]
            source = receipt["rows"][action["line"] - 1]
            check((action["line"], action["sequence"], action["quoteGate"]) ==
                  (original["quoteLine"], source["sequence"], source["result"]) and
                  action["quoteGate"] == original["quoteGate"] and
                  action["disposition"] == ("pricedSimulatedFill" if original["simulatedFill"] else "diagnosticOnly") and
                  f"Action {original['actionIndex']}, quote {action['line']}:" in windows[2]["body"],
                  "Action used time, sequence or guessed fill instead of exact physical anchor")
        check([(m["line"],m["sequence"],m["price"],m["actionIndices"],m["buyFills"],m["sellFills"]) for m in markers] == expected,
              "Wrong ready ask/bid price or physical coordinate")
        pure_points = {p["line"]:p for s in plot["segments"] for p in s["points"]}
        for marker in markers:
            point = pure_points[marker["line"]]
            check(marker["x"] == point["x"] and marker["y"] == (point["askY"] if marker["buyFills"] else point["bidY"]) and
                  marker["fillCount"] == len(marker["actionIndices"]), "Chart marker jitter or wrong price-side Y")
        if case == "open":
            check([(a["line"],a["quoteGate"],a["action"]["id"],a["action"]["outcome"],a["action"]["reason"])
                   for a in actions if a["disposition"]=="diagnosticOnly"] ==
                  [(2,"ready","C1","accepted",None),(4,"duplicate","C2","accepted",None),
                   (4,"duplicate","F-rejected","rejected","quoteNotReady")] and
                  all(m["line"] != 4 for m in markers) and "quoteNotReady" in windows[2]["body"],
                  "Gap diagnostic became a fill, clustered wrongly or hid one same-line entry")
        failed(call(directory, pin, mode=GTK), 3, "no GTK initialization")
        summary[case] = dict(ledgerSha256=overlay["ledgerSha256"], actions=actions, markers=markers)

    directory, pin = cases["open"]
    failed(call(directory, "a"*64), 1, "manifest does not match")
    failed(call(directory, pin, qpin="b"*64), 1, "receipt SHA-256 mismatch")
    failed(call(directory/RECAP, pin), 1, "local archive directory")
    failed(run(preview, PLAN, directory, "--manifest-sha256", pin), 2, "Usage")

    variant = work / "variant-receipt.json"
    def variant_reject(new, message, **kwargs):
        raw = pack(new)
        variant.write_bytes(raw)
        new_pin = sha(raw)
        check(good(run(preview, "--native-recorded-quotes-plan", trace, variant, "--sha256", new_pin))["kind"] ==
              "omarchyRecordedQuotesWindowPlan", "Fixture is not independently valid")
        failed(call(directory, pin, variant, new_pin, **kwargs), 1, message)
    variant_reject(dict(receipt, maxQuoteAgeMs=251), "exact quote bytes, age or record count")
    variant_reject(dict(receipt, rows=receipt["rows"][:-1]), "exact quote bytes, age or record count")
    other_tape = work/"other-quotes.jsonl"
    other_tape.write_bytes(QUOTES.read_bytes().replace(b"\n", b" \n", 1))
    alternative = good(run(engine, "recorded-quote-receipt", other_tape, "--max-quote-age-ms", "250"))
    check(alternative["rows"] == receipt["rows"] and alternative["quoteSha256"] != receipt["quoteSha256"],
          "Raw tape mismatch fixture also changed quote decisions")
    variant_reject(alternative, "exact quote bytes, age or record count")

    histogram = deepcopy(receipt)
    histogram["rows"][0]["result"] = "duplicate"
    variant_reject(histogram, "full quote-gate histogram")
    swapped = deepcopy(receipt)
    a,b = swapped["rows"][3],swapped["rows"][13]
    check(a["result"] == "duplicate" and b["result"] == "staleQuote" and a["bid"] is None and b["bid"] is None,
          "Fixture no longer presents two unpriced records to swap")
    a["result"],b["result"] = b["result"],a["result"]
    variant_reject(swapped, "physical quote-gate verdict")
    # An eligible-looking environment still cannot initialize GTK before rejecting bad saved input.
    variant_reject(swapped, "physical quote-gate verdict", mode=GTK, runtime=work, wayland="unused")
    altered_quote = deepcopy(receipt)
    altered_quote["rows"][2]["ask"] = 100.04
    variant_reject(altered_quote, "exact ready bid or ask")

    # Rehash a self-consistent archive, including the recap cash and pins. Its slight
    # price disagreement must not pass through a floating comparison or tolerance.
    forged = work/"forged-paper"
    forged.mkdir()
    manifest = json.loads((directory/MANIFEST).read_bytes())
    original_receipt = (directory/RECEIPT).read_bytes()
    recap = json.loads((directory/RECAP).read_bytes())
    new_price = "100.03000000000000000000000001"
    raw = (directory/LEDGER).read_bytes().replace(b'"price":100.03', b'"price":'+new_price.encode(), 1)
    recap["fills"][0]["price"] = new_price
    with localcontext() as ctx:
        ctx.prec = 70
        cost = str(Decimal(new_price) * recap["fills"][0]["units"])
    recap["bookedCash"].update(grossBuyCost=cost,netCashMovement="-"+cost)
    linked, new_recap = relink_ledger(raw, original_receipt, pack(recap))
    forged_pin = rewrite_archive(forged, manifest, raw, linked, new_recap)
    check(good(archive(forged, forged_pin))["timeline"][1]["simulatedFill"]["price"] == new_price,
          "Forged precise fixture was not accepted by the earlier independent archive-only validator")
    failed(call(forged, forged_pin), 1, "exact ready bid or ask")

    trial = json.loads(OPEN.read_bytes())
    second = dict(trial["actions"][1], id="F2", units=1)
    trial["actions"] = [trial["actions"][0], dict(trial["actions"][1], units=1), second, second.copy()]
    c, cpin = build_test_archive(engine, work, "collision", trial, (directory/MANIFEST).read_bytes())
    col = good(call(c, cpin))
    marker = col["initialWindows"][-1]["recordedQuotes"]["archiveMarkers"][0]
    check(col["initialWindows"][-1]["recordedQuotes"]["archiveMarkers"] == [marker] and
          marker["line"] == 3 and marker["price"] == 100.03 and marker["actionIndices"] == [2,3] and
          marker["fillCount"] == marker["buyFills"] == 2 and marker["sellFills"] == 0 and
          col["actions"][-1]["disposition"] == "diagnosticOnly" and col["actions"][-1]["action"]["outcome"] == "duplicate",
          "Exact coincident fills are not distinctly counted or a duplicate created a marker")
    for idx in (2,3,4):
        check(f"Action {idx}, quote 3:" in col["initialWindows"][2]["body"], "Collocated action lost its own timeline entry")
    trial["actions"] = []
    empty, empty_pin = build_test_archive(engine, work, "empty", trial, (directory/MANIFEST).read_bytes())
    nothing = good(call(empty, empty_pin))
    check(nothing["actions"] == [] and nothing["initialWindows"][-1]["recordedQuotes"]["archiveMarkers"] == [] and
          "None recorded." in nothing["initialWindows"][2]["body"], "No-action archive invented annotations")

    relocated = work/"relocated archive"
    shutil.copytree(directory, relocated)
    check(call(relocated, pin).stdout == call(directory, pin).stdout, "Output depends on artifact location")
    return pack(dict(schemaVersion=1,kind="archivedQuoteChartEvidence", receiptSha256=RECEIPT_SHA,
                     stableCases=summary, collision=marker, rehashedMismatchesRejected=True))


if __name__ == "__main__":
    engine, preview, trace = (Path(p).resolve(strict=True) for p in sys.argv[1:4])
    with TemporaryDirectory() as temp:
        evidence = verify(engine, preview, trace, Path(temp))
    check(sha(evidence) == EVIDENCE_SHA, "Reference archived quote chart evidence changed")
    if len(sys.argv) > 4:
        with Path(sys.argv[4]).open("xb") as f:
            f.write(evidence)
    print("PASS: archived exact physical anchors and ready-side fill marks, gap diagnostics, collision and forged joins; SHA-256",
          sha(evidence))
