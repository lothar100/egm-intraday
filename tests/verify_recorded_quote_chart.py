"""Check the real replay gate, canonical historical receipt, and GTK's shared quote plot plan."""
from ctypes import CDLL
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_native_projection import PLAN_SHA, check
from verify_paper_unit_cap import MAIN_SHA, COMPETING_SHA, JEV_SHA, PLAN_WITH_CAP_SHA

ROOT = Path(__file__).resolve().parents[1]
QUOTES = ROOT / "fixtures/synthetic-quotes.jsonl"
RECEIPT_SHA = "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c"
CHART_SHA = "d223f536dde882747f5c63cd947c216abe8d481a553f5d01d146b05e4069a733"
LEGACY_SHA = "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755"
GTK_EXTRA = ("gtk_drawing_area_new", "gtk_widget_get_allocated_width", "gtk_widget_get_allocated_height")
CAIRO = ("cairo_save", "cairo_restore", "cairo_set_source_rgb", "cairo_paint", "cairo_set_line_width",
         "cairo_set_dash", "cairo_move_to", "cairo_line_to", "cairo_new_path", "cairo_arc", "cairo_fill", "cairo_stroke")


def digest(data):
    return sha256(data).hexdigest()


def wire(record):
    return json.dumps(record, separators=(",", ":")).encode() + b"\n"


def verify(replay, preview, trace, work):
    env = dict(os.environ, TZ="UTC", LC_ALL="C", XDG_RUNTIME_DIR=str(work))
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        env.pop(key, None)
    eastern = dict(env, TZ="America/New_York")

    def run(exe, *args, environ=env, cwd=None):
        return subprocess.run(["dotnet", exe, *map(str, args)], env=environ, cwd=cwd,
                              capture_output=True, timeout=10)

    def good(exe, *args, environ=env):
        result = run(exe, *args, environ=environ)
        check(result.returncode == 0 and not result.stderr and result.stdout.endswith(b"\n"), result)
        return result.stdout

    def bad(exe, *args, code=1, marker=None, environ=env):
        result = run(exe, *args, environ=environ)
        check(result.returncode == code and not result.stdout and result.stderr and
              (marker is None or marker in result.stderr), (args, result))

    source = QUOTES.read_bytes()
    receipt_args = ("recorded-quote-receipt", QUOTES, "--max-quote-age-ms", 250)
    receipt = good(replay, *receipt_args)
    legacy = good(replay, *receipt_args[1:])
    check(digest(legacy) == LEGACY_SHA and digest(receipt) == RECEIPT_SHA and
          receipt == good(replay, *receipt_args, environ=eastern), "Legacy/canonical digest or timezone changed")

    got = json.loads(receipt)
    check(got["schemaVersion"] == 1 and got["kind"] == "recordedQuoteChartReceipt" and
          got["quoteSha256"] == digest(source) and got["maxQuoteAgeMs"] == 250 and
          got["source"] == "synthetic" and got["instrument"] == "DEMO", "Incorrect source provenance")
    for row, raw_audit in zip(got["rows"], legacy.splitlines(), strict=True):
        audit = json.loads(raw_audit)
        quote = audit["quote"]
        check(set(row) == {"line", "sequence", "receivedAtUtc", "result", "bid", "ask"} and
              (row["line"], row["sequence"], row["result"]) == (audit["line"], quote["sequence"], audit["result"]) and
              datetime.fromisoformat(row["receivedAtUtc"]) == datetime.fromisoformat(quote["receivedAtUtc"]) and
              (row["bid"], row["ask"]) == ((quote["bid"], quote["ask"]) if audit["entryDataReady"] else (None, None)),
              "Chart receipt did not use original audit outcomes and exact physical lines")

    p = work / "receipt.json"
    p.write_bytes(receipt)
    plan_args = ("--native-recorded-quotes-plan", trace, p, "--sha256", RECEIPT_SHA)
    plan = good(preview, *plan_args)
    native = good(preview, "--native-plan", trace)
    check(digest(native) == PLAN_SHA and digest(good(preview, "--native-jev-playback-plan", trace)) == JEV_SHA and
          digest(plan) == CHART_SHA and plan == good(preview, *plan_args, environ=eastern),
          "An existing/default or opt-in plan changed")
    original_plan = json.loads(native)
    model = json.loads(plan)
    windows = model["initialWindows"]
    check(model["kind"] == "omarchyRecordedQuotesWindowPlan" and not model["controlsAvailable"] and
          {k:v for k,v in model.items() if k not in ("kind", "initialWindows")} ==
          {k:v for k,v in original_plan.items() if k not in ("kind", "initialWindows")} and
          windows[:-1] == original_plan["initialWindows"] and len({w["title"] for w in windows}) == 5 and
          [w["role"] for w in windows] == ["explorer", "paper", "detail", "liveDisabled", "recordedQuotes"],
          "Chart role edited, repeated or replaced the default roles")
    w = windows[-1]
    plot = w["recordedQuotes"]
    check(w["menuLabel"] == "Recorded quotes" and "HISTORICAL" in w["title"] and "no connection" in w["body"] and
          "not elapsed time" in w["body"] and "Gaps are not interpolated" in w["body"] and
          "no connection, Jev association or trade controls" in w["body"] and
          got["quoteSha256"] in w["body"] and RECEIPT_SHA in w["body"], "Native chart not clearly historical/offline")
    check(plot["status"] == "historical" and plot["inputQuoteSha256"] == got["quoteSha256"] and
          plot["receiptSha256"] == RECEIPT_SHA and plot["source"] == "synthetic" and plot["instrument"] == "DEMO" and
          plot["maxQuoteAgeMs"] == 250 and plot["rows"] == got["rows"] and plot["readyCount"] == 7 and
          (plot["firstLine"], plot["lastLine"], plot["minPrice"], plot["maxPrice"]) == (1, 23, 100, 100.12) and
          "solid" in plot["bidStyle"] and "filled" in plot["bidStyle"] and "dashed" in plot["askStyle"] and
          "hollow" in plot["askStyle"], "Plot did not use the original receipt or disambiguate series")
    runs = [segment["points"] for segment in plot["segments"]]
    check([[point["line"] for point in run] for run in runs] == [[2, 3], [7], [13], [18, 19], [23]],
          "Chart fabricated continuity or omitted a singleton")
    line13 = runs[2][0]
    check((line13["sequence"], line13["bid"], line13["ask"]) == (11, 100.07, 100.09), "Physical line != quote sequence")
    for point in (p for segment in runs for p in segment):
        row = got["rows"][point["line"]-1]
        check((point["sequence"], point["bid"], point["ask"]) == (row["sequence"], row["bid"], row["ask"]) and
              abs(point["x"] - (point["line"]-1)/22) < 1e-14 and 0 <= point["askY"] <= point["bidY"] <= 1,
              "Chart geometry disagrees with approved immutable points")

    # Probes are symbol-only; existing probe is not made conditional on the chart's Cairo exports.
    native_probe = json.loads(good(preview, "--gtk-probe"))
    chart_probe = json.loads(good(preview, "--gtk-recorded-quotes-probe"))
    check(chart_probe["kind"] == "gtk3RecordedQuotesSymbolProbe" and not chart_probe["displayInitialized"] and
          chart_probe["exportsAvailable"] == all(item["loadable"] and not item["missingExports"] for item in chart_probe["libraries"]) and
          chart_probe["libraries"][1:-1] == native_probe["libraries"][1:] and
          not (set(native_probe["libraries"][0]["missingExports"]) & set(GTK_EXTRA)), "Chart contaminated legacy ABI probe")
    for item, needed in ((chart_probe["libraries"][0], GTK_EXTRA), (chart_probe["libraries"][-1], CAIRO)):
        try:
            lib = CDLL(item["library"])
        except OSError:
            check(not item["loadable"] and set(needed) <= set(item["missingExports"]), item)
        else:
            check(item["loadable"] and set(item["missingExports"]) & set(needed) ==
                  {symbol for symbol in needed if not hasattr(lib, symbol)}, item)

    gtk_args = ("--gtk-recorded-quotes", trace, p, "--sha256", RECEIPT_SHA)
    for no_display in (env, dict(env, DISPLAY="unused.invalid:0"), dict(env, WAYLAND_DISPLAY="../wayland"),
                       dict(env, WAYLAND_DISPLAY="wayland-stub", WAYLAND_SOCKET="42")):
        bad(preview, *gtk_args, code=3, marker=b"no GTK initialization", environ=no_display)
    bad(preview, "--native-recorded-quotes-plan", trace, p, code=2)
    bad(preview, "--gtk", trace, p, "--sha256", RECEIPT_SHA, code=2)
    bad(preview, "--gtk-recorded-quotes-probe", "extra", code=2)

    invalid_path = work / "bad-chart.json"
    def reject(data, pin=None, marker=None):
        invalid_path.write_bytes(data)
        pin = pin or digest(data)
        bad(preview, "--native-recorded-quotes-plan", trace, invalid_path, "--sha256", pin, marker=marker)
    reject(b"{", RECEIPT_SHA, b"SHA-256 mismatch")
    # An eligible-looking Wayland environment still cannot initialize GTK on an invalid receipt.
    bad(preview, "--gtk-recorded-quotes", trace, invalid_path, "--sha256", RECEIPT_SHA,
        environ=dict(env, WAYLAND_DISPLAY="not-a-real-display"), marker=b"SHA-256 mismatch")
    reject(receipt, RECEIPT_SHA.upper(), b"lowercase")
    reject(b"{")
    reject(b"", marker=b"byte limit")
    reject(b"x" * (256 * 1024 + 1), marker=b"byte limit")
    reject(b" " + receipt, marker=b"canonical")
    reject(receipt.replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1', 1))
    reject(receipt.replace(b'"schemaVersion":1', b'"schemaVersion":2', 1), marker=b"provenance")
    reject(receipt.replace(b'"rows":[', b'"mystery":0,"rows":[', 1))
    reject(receipt.replace(b'"bid":null', b'"bid":5', 1), marker=b"row")
    reject(receipt.replace(b'"bid":100.0', b'"bid":null', 1), marker=b"row")
    reject(receipt.replace(b'"line":4', b'"line":3', 1), marker=b"row")
    reject(receipt.replace(b'"result":"duplicate"', b'"result":"madeUp"', 1), marker=b"row")
    reject(receipt.replace(b'"line":3,"sequence":3', b'"line":3,"sequence":2', 1), marker=b"row")
    reject(receipt.replace(b'"rows":[{', b'"rows":[null,{', 1), marker=b"row")
    bad(preview, "--native-recorded-quotes-plan", trace, work/"absent.json", "--sha256", RECEIPT_SHA)

    custom = work / "quotes.jsonl"
    variant_path = work / "variant.json"
    def variant(raw, age=250):
        custom.write_bytes(raw)
        value = good(replay, "recorded-quote-receipt", custom, "--max-quote-age-ms", age)
        variant_path.write_bytes(value)
        projected = good(preview, "--native-recorded-quotes-plan", trace, variant_path, "--sha256", digest(value))
        payload = json.loads(projected, parse_float=Decimal)["initialWindows"][-1]
        return json.loads(value, parse_float=Decimal), payload

    empty_receipt, empty = variant(source, age=1)
    data = empty["recordedQuotes"]
    check(empty_receipt["maxQuoteAgeMs"] == 1 and data["status"] == "noReadyQuotes" and
          data["minPrice"] is None and data["maxPrice"] is None and data["readyCount"] == 0 and data["segments"] == [] and
          len(data["rows"]) == 23 and "No prices to draw" in empty["body"], "No ready data was disguised as a flat quote")

    snapshot = json.loads(source.splitlines()[1])
    one, singleton = variant(wire(dict(snapshot, bid=3, ask=3)))
    only = singleton["recordedQuotes"]
    pt = only["segments"][0]["points"][0]
    check(one["quoteSha256"] != got["quoteSha256"] and
          only["minPrice"] == only["maxPrice"] == pt["bid"] == pt["ask"] == 3 and
          pt["x"] == pt["bidY"] == pt["askY"] == Decimal("0.5"), "Singleton locked market geometry not centered")
    seqs = [1, 4, 5]
    jumped = b"".join(wire(dict(snapshot, sequence=seq, bid=3, ask=3)) for seq in seqs)
    _, with_jump = variant(jumped)
    runs = [s["points"] for s in with_jump["recordedQuotes"]["segments"]]
    check([[p["line"] for p in points] for points in runs] == [[1], [2, 3]] and
          [[p["sequence"] for p in points] for points in runs] == [[1], [4, 5]] and
          all(p["bidY"] == p["askY"] == Decimal("0.5") for points in runs for p in points),
          "Consecutive physical ready snapshots improperly bridged a sequence jump")
    big = wire(dict(snapshot, sequence=1, bid=1, ask=79228162514264337593543950335))
    _, extreme = variant(big)
    p_big = extreme["recordedQuotes"]["segments"][0]["points"][0]
    check(p_big["bidY"] == 1 and p_big["askY"] == 0, "Valid maximal price range overflowed")

    # Existing replay may expose a prefix before one late malformed quote. The new receipt must never do so.
    custom.write_bytes(source + b"{\n")
    late = run(replay, custom, "--max-quote-age-ms", 250)
    check(late.returncode == 1 and late.stdout == legacy, "Legacy audit prefix behavior changed")
    bad(replay, "recorded-quote-receipt", custom, "--max-quote-age-ms", 250, marker=b"receipt failed")
    custom.write_bytes(b"")
    bad(replay, "recorded-quote-receipt", custom, "--max-quote-age-ms", 250, marker=b"at least one quote")
    custom.write_bytes(b"x" * (1024 * 1024 + 1))
    bad(replay, "recorded-quote-receipt", custom, "--max-quote-age-ms", 250, marker=b"InputByteLimit")
    row = wire(snapshot)
    custom.write_bytes(row * 1000)
    check(len(json.loads(good(replay, "recorded-quote-receipt", custom, "--max-quote-age-ms", 250))["rows"]) == 1000,
          "Row bound is not inclusive")
    custom.write_bytes(row * 1001)
    bad(replay, "recorded-quote-receipt", custom, "--max-quote-age-ms", 250, marker=b"RowLimit")
    bad(replay, "recorded-quote-receipt", custom, "--max-quote-age-ms", 0, code=2)

    # Check the exact preexisting cap receipt mode, not just serialization in the unflagged paths.
    risk_quotes = ROOT / "fixtures/synthetic-quotes.jsonl"
    cap_flags = []
    for name, pinned in (("synthetic-risk", MAIN_SHA), ("synthetic-paper-unit-cap-competing", COMPETING_SHA)):
        f = work / (name + ".json")
        cap = good(replay, "paper-unit-cap-receipt", risk_quotes, "--scenario", ROOT/"fixtures"/(name+"-scenario.json"),
                   "--policy", ROOT/"fixtures"/(name+"-policy.json"), "--max-quote-age-ms", 250)
        check(digest(cap) == pinned, "Existing cap receipt changed")
        f.write_bytes(cap)
        cap_flags.extend(("--rule-evidence", f, pinned))
    check(digest(good(preview, "--native-jev-playback-plan", trace, *cap_flags)) == PLAN_WITH_CAP_SHA,
          "Existing Jev+cap pane changed")

    alias = work/"recorded-quote-receipt"
    alias.write_bytes(source)
    old = run(replay, alias.name, "--max-quote-age-ms", 250, cwd=work)
    check(old.returncode == 0 and old.stdout == legacy and not old.stderr, "Legacy command-like filename broken")
    return receipt, plan


if __name__ == "__main__":
    replay, preview, trace = (Path(p).resolve(strict=True) for p in sys.argv[1:4])
    with TemporaryDirectory() as temp:
        receipts = verify(replay, preview, trace, Path(temp))
    if len(sys.argv) > 4:
        for name, content in zip(("recorded-quotes-receipt.json", "recorded-quotes-plan.json"), receipts, strict=True):
            with (Path(sys.argv[4])/name).open("xb") as file:
                file.write(content)
    print("PASS: actual ready-only bid/ask, physical record gaps, chart provenance and symbol guard; SHA-256", digest(receipts[1]))
