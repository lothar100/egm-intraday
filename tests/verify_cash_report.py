"""Run the offline cash reporter against real paper ledgers and corrupt inputs."""

from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys


QUOTE_DIGEST = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"
QUOTE_AUDIT = "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755"
PAPER_AUDIT = "6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b"
MAX_UNITS = 2_147_483_647
MAX_BYTES = 8 * 1024 * 1024


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return sha256(raw).hexdigest()


def encode_rows(rows):
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def submit(line, units, order_id="B"):
    return dict(line=line, type="submit", id="C1", orderId=order_id, side="buy", units=units)


def fill(line, units, order_id="B", execution_id="F1"):
    return dict(line=line, type="fill", id=execution_id, orderId=order_id, units=units)


class CaseRunner:
    def __init__(self, dll, directory):
        project = Path(__file__).resolve().parents[1]
        self.dll = dll
        self.directory = directory
        self.quotes = project / "fixtures/synthetic-quotes.jsonl"
        self.scenario = project / "fixtures/synthetic-paper-scenario.json"
        self.quote_bytes = self.quotes.read_bytes()
        check(digest(self.quote_bytes) == QUOTE_DIGEST, "The reference quote input changed")

    def run(self, *args, timezone="UTC", cwd=None):
        return subprocess.run(["dotnet", str(self.dll), *map(str, args)], capture_output=True,
                              env=dict(os.environ, TZ=timezone, LANG="C"), cwd=cwd)

    def make_paper(self, name, actions, quotes=None, *, expected_exit=0):
        quotes = quotes or self.quotes
        scenario = self.directory / f"{name}.json"
        scenario.write_text(json.dumps(dict(schemaVersion=1, quoteSha256=digest(quotes.read_bytes()),
                                            actions=actions)), encoding="utf-8")
        result = self.run("paper", quotes, "--scenario", scenario, "--max-quote-age-ms", 250)
        check(result.returncode == expected_exit, f"{name}: unexpected paper replay exit: {result.stderr!r}")
        return result.stdout

    def cash(self, name, ledger, *, timezone="UTC"):
        path = self.directory / f"{name}.jsonl"
        path.write_bytes(ledger)
        return self.run("cash-report", path, timezone=timezone)

    def compare(self, name, ledger, *, buy, sell, net, position, working, actions, fills,
                quote_digest=QUOTE_DIGEST, timezone="UTC"):
        result = self.cash(name, ledger, timezone=timezone)
        check(result.returncode == 0 and not result.stderr, f"{name}: {result.stderr!r}")
        check(result.stdout.endswith(b"\n") and len(result.stdout.splitlines()) == 1 and
              b"\r" not in result.stdout and not result.stdout.startswith(b"\xef\xbb\xbf"),
              f"{name}: wrong report encoding or row count")
        expected = dict(schemaVersion=1, kind="paperCashMovement", quoteSha256=quote_digest,
                        actionCount=actions, fillCount=fills, grossBuyCost=buy, grossSellProceeds=sell,
                        netCashMovement=net, positionUnits=position, workingOrderId=working)
        actual = json.loads(result.stdout)
        check(actual == expected and list(actual) == list(expected), f"{name}: wrong report: {actual!r}")
        return result.stdout

    def reject(self, name, ledger, line=None):
        result = self.cash(name, ledger)
        check(result.returncode == 1 and not result.stdout and result.stderr,
              f"{name}: expected exit 1, empty stdout and a diagnostic: {result.stderr!r}")
        if line is not None:
            check(f"line {line}" in result.stderr.decode().lower(), f"{name}: wrong diagnostic line: {result.stderr!r}")


def reference_cases(runner):
    args = ("paper", runner.quotes, "--scenario", runner.scenario, "--max-quote-age-ms", 250)
    paper = runner.run(*args)
    alternate = runner.run(*args, timezone="America/New_York")
    check(paper.returncode == alternate.returncode == 0 and paper.stdout == alternate.stdout and
          digest(paper.stdout) == PAPER_AUDIT, "The published paper ledger changed")
    kwargs = dict(buy="300.11", sell="300.27", net="0.16", position=0, working=None, actions=7, fills=3)
    utc = runner.compare("sample-utc", paper.stdout, **kwargs)
    eastern = runner.compare("sample-eastern", paper.stdout, timezone="America/New_York", **kwargs)
    check(utc == eastern, "Cash report bytes differ across timezones")
    reordered = [dict(reversed(list(json.loads(line).items()))) for line in paper.stdout.splitlines()]
    check(runner.compare("reordered-fields", encode_rows(reordered), **kwargs) == utc,
          "Input object-member order affected the report")
    substituted = paper.stdout.replace(b'"price":100.03', b'"price":100.04', 1)
    runner.compare("consistent-substituted-price", substituted, **dict(kwargs, buy="300.13", net="0.14"))

    extra = [submit(2, 5), fill(3, 2), fill(4, 2),
             dict(line=4, type="requestCancel", id="C2", orderId="B"), fill(7, 4, execution_id="Over")]
    pending = runner.make_paper("open-buy-order", extra)
    runner.compare("open-position", pending, buy="200.06", sell="0", net="-200.06", position=2,
                   working="B", actions=5, fills=1)
    empty = runner.make_paper("empty-scenario", [])
    runner.compare("zero-movement", empty, buy="0", sell="0", net="0", position=0, working=None, actions=0, fills=0)

    filename = runner.directory / "cash-report"
    filename.write_bytes(runner.quote_bytes)
    legacy = runner.run("cash-report", "--max-quote-age-ms", 250, cwd=runner.directory)
    check(legacy.returncode == 0 and digest(legacy.stdout) == QUOTE_AUDIT,
          "A legacy quote path named cash-report was misrouted")
    usage = runner.run("cash-report", "too", "many")
    check(usage.returncode == 2 and not usage.stdout, "Invalid cash-report call must exit 2 and emit no stdout")
    print("PASS: reference amounts, open orders, duplicate and rejected fills, zero movement, CLI compatibility")
    return paper.stdout, utc


def exact_decimal_cases(runner):
    default = json.loads(runner.quote_bytes.splitlines()[1])
    quote = json.dumps(dict(default, bid=0, ask=0))
    path = runner.directory / "extreme-quotes.jsonl"
    for index, price in enumerate(("79228162514264337593543950335", "0.0000000000000000000000000001")):
        row = quote.replace('"bid": 0', f'"bid": {price}').replace('"ask": 0', f'"ask": {price}')
        path.write_text(row + "\n", encoding="utf-8")
        with localcontext() as ctx:
            ctx.prec = 64
            amount = format(MAX_UNITS * Decimal(price), "f")
        paper = runner.make_paper(f"extreme-{index}", [submit(1, MAX_UNITS), fill(1, MAX_UNITS)], path)
        runner.compare(f"exact-amount-{index}", paper, buy=amount, sell="0", net=f"-{amount}", position=MAX_UNITS,
                       working=None, actions=2, fills=1, quote_digest=digest(path.read_bytes()))
    print("PASS: exact arithmetic at maximal magnitude and scale")


def same_anchor_cases(runner):
    actions = [
        submit(2, 3), fill(2, 1),
        dict(line=2, type="requestCancel", id="C2", orderId="B"),
        fill(2, 1, execution_id="F2"),
        dict(line=2, type="confirmCancel", id="A1", orderId="B"),
        dict(line=2, type="submit", id="C3", orderId="S", side="sell", units=2),
        fill(2, 2, order_id="S", execution_id="F3"),
    ]
    raw = runner.make_paper("one-quote-several-fills", actions)
    runner.compare("same-anchor-report", raw, buy="200.04", sell="200", net="-0.04", position=0,
                   working=None, actions=7, fills=3)
    for name, row_index, change in (
        ("same-quote-conflicting-result", 2, lambda row: row.update(quoteResult="sequenceGap")),
        ("same-quote-mismatched-ask", 3, lambda row: row["fill"].update(price=100.05)),
        ("same-quote-crossed-book", 6, lambda row: row["fill"].update(price=100.03)),
    ):
        rows = [json.loads(line) for line in raw.splitlines()]
        change(rows[row_index])
        runner.reject(name, encode_rows(rows), row_index + 1)
    print("PASS: one quote's actions agree on readiness, ask and bid")


def bad_ledgers(runner, reference):
    original = reference.splitlines(keepends=True)
    def replace_row(index, mutation):
        altered = list(original)
        row = json.loads(altered[index])
        mutation(row)
        altered[index] = encode_rows([row])
        return b"".join(altered)

    for name, i, mutation in (
        ("position", 1, lambda row: row.update(position=1)),
        ("order-snapshot", 1, lambda row: row["order"].update(outstanding=4)),
        ("fill-id", 1, lambda row: row["fill"].update(id="other")),
        ("fill-units", 1, lambda row: row["fill"].update(units=3)),
        ("order-id", 1, lambda row: row.update(orderId="other")),
        ("numeric-type", 1, lambda row: row.update(units="2")),
        ("fractional-position-token", 1, lambda row: row.update(position=2.0)),
        ("unknown-action-key", 1, lambda row: row.update(note="extra")),
        ("missing-action-key", 1, lambda row: row.pop("side")),
        ("unsupported-action-schema", 1, lambda row: row.update(schemaVersion=2)),
        ("invalid-quote-result", 1, lambda row: row.update(quoteResult="other")),
        ("reversed-anchor", 2, lambda row: row.update(line=1)),
        ("summary-action-count", 7, lambda row: row.update(actionCount=8)),
        ("fractional-count-token", 7, lambda row: row.update(actionCount=7.0)),
        ("summary-fill-count", 7, lambda row: row.update(fillCount=4)),
        ("summary-quote-count", 7, lambda row: row.update(quoteCount=17)),
        ("summary-working-slot", 7, lambda row: row.update(workingOrderId="B")),
        ("summary-position", 7, lambda row: row.update(position=1)),
        ("summary-order-order", 7, lambda row: row["orders"].reverse()),
        ("nonpositive-age", 7, lambda row: row.update(maxQuoteAgeMs=0)),
        ("invalid-digest", 7, lambda row: row.update(quoteSha256=QUOTE_DIGEST.upper())),
    ):
        runner.reject(name, replace_row(i, mutation), i + 1)

    for name, raw in (
        ("missing-summary", b"".join(original[:-1])),
        ("blank-line", original[0] + b"\n" + b"".join(original[1:])),
        ("malformed-json", original[0] + b"{\n" + b"".join(original[2:])),
        ("after-summary", reference + original[0]),
        ("duplicate-json-key", reference.replace(b'"schemaVersion":1', b'"schemaVersion":1,"schemaVersion":1', 1)),
        ("rounded-price", reference.replace(b'"price":100.03', b'"price":1.00000000000000000000000000001', 1)),
        ("exponent-price", reference.replace(b'"price":100.03', b'"price":1.0003e2', 1)),
        ("price-overflow", reference.replace(b'"price":100.03', b'"price":79228162514264337593543950336', 1)),
        ("nonpositive-price", reference.replace(b'"price":100.03', b'"price":0', 1)),
    ):
        check(raw != reference, f"Could not construct {name} input")
        runner.reject(name, raw)

    conflicting = [submit(2, 2), submit(3, 3)]
    prefix = runner.make_paper("conflicted-paper", conflicting, expected_exit=1)
    runner.reject("forged-summary-after-conflict", prefix + original[-1], 2)

    # This is a legitimate blocked submit at the first quote. Each mutation needs
    # a previous quote, even though the resulting rejection would be the same.
    at_first = runner.make_paper("first-anchor", [submit(1, 1)])
    for impossible in ("outOfOrder", "duplicate", "sequenceConflict", "sequenceGap", "sourceTimeRegression"):
        rows = [json.loads(line) for line in at_first.splitlines()]
        rows[0]["quoteResult"] = impossible
        runner.reject(f"first-quote-{impossible}", encode_rows(rows), 1)
    print("PASS: 36 malformed, incomplete, conflicting or contradictory ledgers rejected without a report")


def bounds(runner, reference, report):
    exactly = reference[:-1] + b" " * (MAX_BYTES - len(reference)) + reference[-1:]
    result = runner.cash("exact-byte-limit", exactly)
    check(result.returncode == 0 and result.stdout == report, f"Exact byte ceiling failed: {result.stderr!r}")
    runner.reject("byte-limit-plus-one", exactly[:-1] + b" " + exactly[-1:])
    actions = [dict(line=2, type="requestCancel", id=f"C{i}", orderId="Unknown") for i in range(1000)]
    at_limit = runner.make_paper("action-ceiling", actions)
    runner.compare("exact-action-count", at_limit, buy="0", sell="0", net="0", position=0,
                   working=None, actions=1000, fills=0)
    rows = [json.loads(line) for line in at_limit.splitlines()]
    extra = dict(rows[-2], index=1001, id="Additional")
    rows[-1].update(index=1002, actionCount=1001)
    rows.insert(-1, extra)
    runner.reject("action-limit-plus-one", encode_rows(rows), 1001)
    print("PASS: exact resource ceilings and one-over rejection")


def precise_round_trip(runner):
    # Tiny net movement must survive subtracting two large opposing totals.
    rows = runner.quote_bytes.splitlines()[1:3]
    quotes = runner.directory / "precision-round-trip-quotes.jsonl"
    prices = ("1", "1.0000000000000000000000000001")
    exact = []
    for row, price in zip(rows, prices, strict=True):
        raw = json.dumps(dict(json.loads(row), bid=0, ask=0))
        exact.append(raw.replace('"bid": 0', f'"bid": {price}').replace('"ask": 0', f'"ask": {price}'))
    quotes.write_bytes(("\n".join(exact) + "\n").encode("ascii"))
    actions = [submit(1, MAX_UNITS, "Buy"), fill(1, MAX_UNITS, "Buy", "BuyFill"),
               dict(submit(2, MAX_UNITS, "Sell"), id="C2", side="sell"),
               fill(2, MAX_UNITS, "Sell", "SellFill")]
    ledger = runner.make_paper("precision-round-trip", actions, quotes=quotes)
    runner.compare("precision-round-trip-cash", ledger, buy="2147483647",
                   sell="2147483647.0000000000000000002147483647",
                   net="0.0000000000000000002147483647", position=0,
                   working=None, actions=4, fills=2, quote_digest=digest(quotes.read_bytes()))
    print("PASS: two opposing maximum-unit fills retain the exact net difference")


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 tests/verify_cash_report.py <release-dll>")
    dll = Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory(prefix="egm-cash-verify-") as directory:
        runner = CaseRunner(dll, Path(directory))
        reference, report = reference_cases(runner)
        exact_decimal_cases(runner)
        precise_round_trip(runner)
        same_anchor_cases(runner)
        bad_ledgers(runner, reference)
        bounds(runner, reference, report)
        print(f"Reference cash report SHA-256: {digest(report)}")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        raise SystemExit(f"FAIL: {error}") from error
