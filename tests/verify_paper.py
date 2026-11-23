"""Black-box acceptance checks for the offline paper replay CLI."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys


QUOTE_DIGEST = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"
QUOTE_AUDIT_DIGEST = "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755"
MAX_UNITS = 2_147_483_647
MAX_BYTES = 1024 * 1024
MAX_RECORDS = 1000
ACTION_KEYS = "schemaVersion kind index line quoteResult type id orderId side units outcome reason originalIndex fill order position".split()
FILL_KEYS = "id orderId side units price".split()
ORDER_KEYS = "orderId side original filled canceled outstanding lifecycle cancelPending".split()
COMPLETE_KEYS = "schemaVersion kind index quoteSha256 maxQuoteAgeMs quoteCount actionCount fillCount position workingOrderId orders".split()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def decode(raw):
    def unique_object(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "Ledger object has duplicate keys")
        return result

    require(raw.endswith(b"\n") and b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf"),
            "Expected UTF-8 JSONL without BOM and with LF after every ledger row")
    return [json.loads(line, parse_float=Decimal, object_pairs_hook=unique_object) for line in raw.splitlines()]


def action(line, kind, action_id, order, **details):
    return dict(line=line, type=kind, id=action_id, orderId=order, **details)


def submit(line, action_id, order, units, side="buy"):
    return action(line, "submit", action_id, order, side=side, units=units)


def fill(line, action_id, order, units):
    return action(line, "fill", action_id, order, units=units)


def request_cancel(line, action_id, order):
    return action(line, "requestCancel", action_id, order)


def confirm_cancel(line, action_id, order):
    return action(line, "confirmCancel", action_id, order)


ACCEPT = ("accepted", None, None)


def reject(reason):
    return "rejected", reason, None


def duplicate(first_index):
    return "duplicate", "duplicateId", first_index


def conflict(first_index):
    return "conflict", "conflictingId", first_index


@dataclass
class FoldedOrder:
    order_id: str
    side: str
    quantity: int
    filled: int = 0
    canceled: int = 0
    pending: bool = False

    def snapshot(self):
        outstanding = self.quantity - self.filled - self.canceled
        lifecycle = "open"
        if self.canceled:
            lifecycle = "canceled"
        elif not outstanding:
            lifecycle = "filled"
        elif self.filled:
            lifecycle = "partial"
        return dict(orderId=self.order_id, side=self.side, original=self.quantity, filled=self.filled,
                    canceled=self.canceled, outstanding=outstanding, lifecycle=lifecycle,
                    cancelPending=self.pending)


def verify_ledger(raw, actions, quote_audit, expected_outcomes, *, completed=True):
    """Fold accepted facts separately from comparing the specified decisions."""
    ledger = decode(raw)
    rows = ledger[:-1] if completed else ledger
    require(len(rows) == len(expected_outcomes) <= len(actions), f"Wrong number of action rows: {len(rows)}")
    orders = {}
    position = 0
    executions = set()
    for index, (row, received, expected) in enumerate(zip(rows, actions, expected_outcomes), 1):
        context = f"Ledger row {index} ({received['id']})"
        require(list(row) == ACTION_KEYS and row["kind"] == "action" and row["schemaVersion"] == 1,
                f"{context}: unexpected action schema or field order")
        require(row["index"] == index, f"{context}: wrong index")
        for key in ("line", "type", "id", "orderId", "side", "units"):
            require(row[key] == received.get(key), f"{context}: wrong echoed {key}")
        anchor = quote_audit[received["line"] - 1]
        require(row["quoteResult"] == anchor["result"], f"{context}: wrong anchored quote result")
        require((row["outcome"], row["reason"], row["originalIndex"]) == expected,
                f"{context}: expected {expected}, got {(row['outcome'], row['reason'], row['originalIndex'])}")

        order_id = received["orderId"]
        order = orders.get(order_id)
        fill_fact = row["fill"]
        if expected == ACCEPT and received["type"] == "fill":
            require(isinstance(fill_fact, dict) and list(fill_fact) == FILL_KEYS and order is not None,
                    f"{context}: missing or invalid fill object")
            quote_price = anchor["quote"]["ask" if order.side == "buy" else "bid"]
            require(fill_fact == dict(id=received["id"], orderId=order_id, side=order.side,
                                     units=received["units"], price=quote_price),
                    f"{context}: fill disagrees with the action or anchored quote price")
            require(fill_fact["id"] not in executions, f"{context}: repeated effective fill")
            executions.add(fill_fact["id"])
            order.filled += fill_fact["units"]
            position += fill_fact["units"] if fill_fact["side"] == "buy" else -fill_fact["units"]
            if order.filled == order.quantity:
                order.pending = False
        else:
            require(fill_fact is None, f"{context}: unexpected fill")
            if expected == ACCEPT:
                if received["type"] == "submit":
                    require(order is None, f"{context}: replaced an existing order")
                    order = FoldedOrder(order_id, received["side"], received["units"])
                    orders[order_id] = order
                elif received["type"] == "requestCancel":
                    require(order is not None, f"{context}: no order to cancel")
                    order.pending = True
                elif received["type"] == "confirmCancel":
                    require(order is not None and order.pending, f"{context}: no pending cancellation")
                    order.canceled = order.quantity - order.filled
                    order.pending = False

        snapshot = order.snapshot() if order else None
        if snapshot is not None:
            require(snapshot["outstanding"] >= 0, f"{context}: position fold overfilled the order")
            require(isinstance(row["order"], dict) and list(row["order"]) == ORDER_KEYS,
                    f"{context}: wrong order snapshot schema or order")
        require(row["order"] == snapshot, f"{context}: order snapshot disagrees with the fold")
        require(type(row["position"]) is int and row["position"] == position and 0 <= position <= MAX_UNITS,
                f"{context}: position disagrees with the fold")
        require(sum(o.snapshot()["outstanding"] > 0 for o in orders.values()) <= 1,
                f"{context}: multiple working orders in the fold")

    if completed:
        summary = ledger[-1]
        require(list(summary) == COMPLETE_KEYS, "Unexpected completion schema or field order")
        snapshots = [orders[key].snapshot() for key in sorted(orders)]
        working = next((o["orderId"] for o in snapshots if o["outstanding"]), None)
        require(summary == dict(schemaVersion=1, kind="complete", index=len(rows) + 1,
                                quoteSha256=QUOTE_DIGEST, maxQuoteAgeMs=250,
                                quoteCount=len(quote_audit), actionCount=len(rows),
                                fillCount=len(executions), position=position, workingOrderId=working,
                                orders=snapshots), "Completion summary disagrees with the fold")
        require(all(list(item) == ORDER_KEYS for item in summary["orders"]), "Wrong final order key order")
    return ledger


class Replay:
    def __init__(self, dll, directory):
        self.dll = dll
        self.directory = directory
        project = Path(__file__).resolve().parents[1]
        self.quotes = project / "fixtures/synthetic-quotes.jsonl"
        self.template = json.loads((project / "fixtures/synthetic-paper-scenario.json").read_text(encoding="utf-8"))
        require(digest(self.quotes.read_bytes()) == QUOTE_DIGEST, "Quote fixture digest changed")
        require(self.template["quoteSha256"] == QUOTE_DIGEST, "Paper fixture does not pin the quote input")
        audit = self.execute(self.quotes, "--max-quote-age-ms", 250)
        require(audit.returncode == 0 and audit.stderr == b"", f"Quote-only baseline failed: {audit.stderr!r}")
        require(digest(audit.stdout) == QUOTE_AUDIT_DIGEST, "Quote-only audit changed")
        self.quote_audit = decode(audit.stdout)

    def execute(self, *args, **kwargs):
        return subprocess.run(["dotnet", str(self.dll), *map(str, args)], capture_output=True,
                              env=dict(os.environ, TZ="UTC", LANG="C"), **kwargs)

    def scenario(self, actions, quote_digest=QUOTE_DIGEST):
        return dict(schemaVersion=1, quoteSha256=quote_digest, actions=actions)

    def paper(self, name, body, quotes=None):
        scenario_file = self.directory / f"{name}.json"
        if isinstance(body, bytes):
            scenario_file.write_bytes(body)
        else:
            scenario_file.write_text(json.dumps(body), encoding="utf-8")
        return self.execute("paper", quotes or self.quotes, "--scenario", scenario_file, "--max-quote-age-ms", 250)

    def completed(self, name, actions, outcomes):
        run = self.paper(name, self.scenario(actions))
        require(run.returncode == 0 and run.stderr == b"", f"{name}: unexpected failure: {run.stderr!r}")
        return verify_ledger(run.stdout, actions, self.quote_audit, outcomes)


def verify_base(replay, audit_path):
    actions = replay.template["actions"]
    raw = audit_path.read_bytes()
    ledger = verify_ledger(raw, actions, replay.quote_audit, [ACCEPT] * 7)
    require([row["position"] for row in ledger[:-1]] == [0, 2, 2, 3, 3, 3, 0], "Unexpected base position path")
    actual_fills = [(row["fill"]["id"], row["fill"]["units"], row["fill"]["price"])
                    for row in ledger if row.get("fill") is not None]
    require(actual_fills == [("F1", 2, Decimal("100.03")), ("F2", 1, Decimal("100.05")),
                             ("F3", 3, Decimal("100.09"))], "Base fill facts disagree with the oracle")
    require(ledger[4]["order"]["filled"] == 3 and ledger[4]["order"]["canceled"] == 2,
            "Cancellation did not leave three filled units and cancel two")
    for before, after in ((b'"price":100.03', b'"price":101.03'), (b'"units":2,"price":100.03', b'"units":1,"price":100.03')):
        altered = raw.replace(before, after, 1)
        require(altered != raw, "Could not construct corrupted ledger probe")
        try:
            verify_ledger(altered, actions, replay.quote_audit, [ACCEPT] * 7)
        except ValueError as error:
            require("fill disagrees" in str(error), f"Wrong corrupted-ledger diagnostic: {error}")
        else:
            raise ValueError("Checker accepted a ledger with an altered fill price or quantity")

    help_result = replay.execute("--help")
    require(help_result.returncode == 0 and help_result.stderr == b"" and
            help_result.stdout == b"Usage: Egm.Replay <quotes.jsonl> --max-quote-age-ms <positive integer>\n",
            "Legacy help changed")
    quote_named_paper = replay.directory / "paper"
    quote_named_paper.write_bytes(replay.quotes.read_bytes())
    run = replay.execute("paper", "--max-quote-age-ms", 250, cwd=replay.directory)
    require(run.returncode == 0 and run.stderr == b"" and digest(run.stdout) == QUOTE_AUDIT_DIGEST,
            "A quote file named paper must still use the legacy three-argument mode")
    bad_usage = replay.execute("paper", replay.quotes, "--scenario", "missing.json")
    require(bad_usage.returncode == 2 and not bad_usage.stdout, "Invalid paper invocation must exit 2 without ledger output")
    print("PASS: worked lifecycle, independent fold, tamper detection and legacy dispatch")


def verify_market_gate(replay):
    blocked = [4, 8, 11, 14, 15]  # Duplicate, gap, halt, stale and crossed quote.
    submits = [submit(line, f"C{line}", f"B{line}", 1) for line in blocked]
    replay.completed("blocked-submits", submits, [reject("quoteNotReady")] * len(submits))

    blocked_fills = [fill(line, f"F{line}", "B", 1) for line in blocked]
    replay.completed("blocked-fills", [submit(2, "C1", "B", 2), *blocked_fills, fill(18, "F18", "B", 1)],
                     [ACCEPT, *([reject("quoteNotReady")] * len(blocked_fills)), ACCEPT])
    replay.completed("cancel-on-bad-quote", [submit(2, "C1", "B", 2), request_cancel(4, "C2", "B"),
                                           confirm_cancel(8, "A1", "B")], [ACCEPT] * 3)

    replay.completed("business-failures", [
        submit(2, "C1", "B", 2), submit(2, "C2", "OTHER", 1), submit(2, "C3", "B", 1),
        fill(2, "F0", "UNKNOWN", 1), fill(3, "F1", "B", 3), confirm_cancel(3, "A1", "B"),
        request_cancel(3, "C4", "B"), request_cancel(3, "C5", "B"), confirm_cancel(4, "A2", "B"),
        fill(7, "F2", "B", 1), submit(7, "C6", "SHORT", 1, "sell"),
    ], [ACCEPT, reject("workingOrderExists"), reject("orderIdUsed"), reject("unknownOrder"),
        reject("overfill"), reject("cancelNotPending"), ACCEPT, reject("alreadyPending"), ACCEPT,
        reject("terminalOrder"), reject("insufficientPosition")])

    replay.completed("fill-finishes-pending-order", [submit(2, "C1", "B", 2), request_cancel(2, "C2", "B"),
                  fill(3, "F1", "B", 2), confirm_cancel(4, "A1", "B")], [ACCEPT] * 3 + [reject("terminalOrder")])
    open_ledger = replay.completed("open-position-at-eof", [submit(2, "C1", "B", 5), fill(3, "F1", "B", 2)], [ACCEPT] * 2)
    require(open_ledger[-1]["workingOrderId"] == "B" and open_ledger[-1]["position"] == 2 and
            open_ledger[-1]["orders"][0]["outstanding"] == 3, "Completion masked remaining exposure")
    print("PASS: quote gating, business rejections, cancel races and EOF exposure")


def verify_identity(replay):
    replay.completed("retries", [
        submit(1, "Rejected", "EARLY", 1), submit(2, "Rejected", "EARLY", 1),
        submit(2, "Same", "B", 5), submit(2, "Same", "B", 5), fill(3, "Same", "B", 2),
        fill(3, "Same", "B", 2), request_cancel(4, "C2", "B"), confirm_cancel(8, "A1", "B"),
        fill(14, "Same", "B", 2), submit(15, "Same", "B", 5),
    ], [reject("quoteNotReady"), duplicate(1), ACCEPT, duplicate(3), ACCEPT, duplicate(5), ACCEPT, ACCEPT,
        duplicate(5), duplicate(3)])

    variants = (
        ("changed-quantity", [submit(2, "C1", "B", 2), submit(3, "C1", "B", 3)], [ACCEPT, conflict(1)]),
        ("changed-type", [submit(2, "C1", "B", 2), request_cancel(3, "C1", "B")], [ACCEPT, conflict(1)]),
        ("changed-order", [submit(2, "C1", "B", 1), fill(3, "F1", "B", 1), submit(7, "C2", "OPEN", 1),
                           submit(8, "C1", "OPEN", 1)], [ACCEPT, ACCEPT, ACCEPT, conflict(1)]),
        ("conflict-unknown-order", [submit(2, "C1", "B", 2), submit(3, "C1", "UNKNOWN", 2)],
         [ACCEPT, conflict(1)]),
        ("changed-execution", [submit(2, "C1", "B", 5), fill(3, "F1", "B", 2), fill(7, "F1", "B", 1)],
         [ACCEPT, ACCEPT, conflict(2)]),
    )
    for name, actions, expected in variants:
        run = replay.paper(name, replay.scenario(actions))
        require(run.returncode == 1 and run.stderr, f"{name}: expected a conflict with exit 1")
        verify_ledger(run.stdout, actions, replay.quote_audit, expected, completed=False)
    print("PASS: same-ID retries, separate namespaces and immutable conflicts")


def require_preflight(run, name, marker=None):
    require(run.returncode == 1 and not run.stdout and run.stderr,
            f"{name}: expected preflight exit 1 and empty stdout: {run.stderr!r}")
    if marker is not None:
        require(marker in run.stderr.decode(), f"{name}: missing diagnostic {marker}: {run.stderr!r}")


def verify_inputs(replay):
    replay.completed("no-actions", [], [])
    replay.completed("tie-order", [submit(2, "C1", "B", 2), fill(2, "F1", "B", 1),
                                   request_cancel(2, "C2", "B"), confirm_cancel(2, "A1", "B")], [ACCEPT] * 4)
    first = submit(2, "C1", "B", 5)
    base = replay.scenario([first])
    invalid = (
        ("reversed-anchors", replay.scenario([first, fill(1, "F1", "B", 1)])),
        ("bad-version", dict(base, schemaVersion=2)),
        ("unknown-root-field", dict(base, unexpected=True)),
        ("unknown-field", replay.scenario([dict(first, unexpected=True)])),
        ("repeated-key", json.dumps(base).replace('"schemaVersion": 1', '"schemaVersion": 1, "schemaVersion": 1').encode()),
        ("wrong-digest", dict(base, quoteSha256="0" * 64)),
        ("uppercase-digest", dict(base, quoteSha256=QUOTE_DIGEST.upper())),
        ("zero-units", replay.scenario([dict(first, units=0)])),
        ("fractional-units", replay.scenario([dict(first, units=1.5)])),
        ("string-units", replay.scenario([dict(first, units="2")])),
        ("overflow-units", replay.scenario([dict(first, units=MAX_UNITS + 1)])),
        ("overflow-anchor", replay.scenario([dict(first, line=2**63)])),
        ("null-id", replay.scenario([dict(first, id=None)])),
        ("invalid-id", replay.scenario([dict(first, id="has space")])),
        ("bad-side", replay.scenario([dict(first, side="short")])),
        ("bad-kind", replay.scenario([dict(first, type="trade")])),
    )
    for name, body in invalid:
        require_preflight(replay.paper(name, body), name)

    actions = [first, fill(24, "F-EOF", "B", 1)]
    run = replay.paper("anchor-past-eof", replay.scenario(actions))
    require(run.returncode == 1 and b"F-EOF" in run.stderr and b"anchor 24" in run.stderr,
            f"Unresolved anchor should identify the action and line: {run.stderr!r}")
    verify_ledger(run.stdout, actions, replay.quote_audit, [ACCEPT], completed=False)

    quote_lines = replay.quotes.read_bytes().splitlines(keepends=True)
    quote_lines[3] = b'{"malformed":\n'
    broken = replay.directory / "broken-quotes.jsonl"
    broken.write_bytes(b"".join(quote_lines))
    run = replay.paper("malformed-quote-after-last-action", replay.scenario([first], digest(broken.read_bytes())), broken)
    require(run.returncode == 1 and b"line 4" in run.stderr, f"Expected quote line 4 error: {run.stderr!r}")
    verify_ledger(run.stdout, [first], replay.quote_audit, [ACCEPT], completed=False)

    replay.completed("large-position", [submit(2, "C1", "B", MAX_UNITS), fill(3, "F1", "B", MAX_UNITS - 1),
                     fill(7, "F2", "B", 1), submit(13, "C2", "OVERFLOW", 1)],
                     [ACCEPT, ACCEPT, ACCEPT, reject("positionCapacity")])
    print("PASS: input shapes, exact failure prefixes, tied anchors and integer boundaries")


def verify_limits(replay):
    ordinary = replay.quotes.read_bytes()
    padded = replay.directory / "large-quotes.jsonl"
    padded.write_bytes(ordinary + b" " * (MAX_BYTES - len(ordinary) + 1))
    run = replay.paper("quote-byte-over", replay.scenario([], digest(padded.read_bytes())), padded)
    require_preflight(run, "quote-byte-over", "quoteByteLimit")

    # Pad the last JSON record, not the line count.
    padded.write_bytes(ordinary[:-1] + b" " * (MAX_BYTES - len(ordinary)) + ordinary[-1:])
    run = replay.paper("quote-byte-exact", replay.scenario([], digest(padded.read_bytes())), padded)
    require(run.returncode == 0 and decode(run.stdout)[-1]["quoteCount"] == 23,
            f"Exact quote byte limit must pass: {run.stderr!r}")

    raw_scenario = json.dumps(replay.scenario([])).encode()
    scenario_limit = raw_scenario + b" " * (MAX_BYTES - len(raw_scenario))
    require_preflight(replay.paper("scenario-byte-over", scenario_limit + b" "),
                      "scenario-byte-over", "scenarioByteLimit")
    run = replay.paper("scenario-byte-exact", scenario_limit)
    require(run.returncode == 0 and decode(run.stdout)[-1]["actionCount"] == 0,
            f"Exact scenario byte limit must pass: {run.stderr!r}")

    sample = json.loads(ordinary.splitlines()[1])
    quote_rows = [json.dumps(dict(sample, sequence=i, kind="snapshot" if i == 1 else "update"))
                  for i in range(1, MAX_RECORDS + 2)]
    many = replay.directory / "many-quotes.jsonl"
    many.write_text("\n".join(quote_rows) + "\n", encoding="utf-8")
    run = replay.paper("quote-count-over", replay.scenario([], digest(many.read_bytes())), many)
    require_preflight(run, "quote-count-over", "quoteCountLimit")
    many.write_text("\n".join(quote_rows[:-1]) + "\n", encoding="utf-8")
    run = replay.paper("quote-count-exact", replay.scenario([], digest(many.read_bytes())), many)
    require(run.returncode == 0 and decode(run.stdout)[-1]["quoteCount"] == MAX_RECORDS,
            f"Exact quote count limit must pass: {run.stderr!r}")

    many_actions = [request_cancel(2, f"C{i}", "MISSING") for i in range(MAX_RECORDS + 1)]
    require_preflight(replay.paper("action-count-over", replay.scenario(many_actions)),
                      "action-count-over", "actionCountLimit")
    ledger = replay.completed("action-count-exact", many_actions[:-1], [reject("unknownOrder")] * MAX_RECORDS)
    require(ledger[-1]["actionCount"] == MAX_RECORDS, "Exact action count limit must pass")
    print("PASS: equality and one-over rejection for both byte and both count limits")


def main():
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python3 tests/verify_paper.py <release-dll> <base-paper-audit.jsonl>")
    dll, audit_path = (Path(value).resolve(strict=True) for value in sys.argv[1:])
    with TemporaryDirectory(prefix="egm-paper-verify-") as directory:
        replay = Replay(dll, Path(directory))
        verify_base(replay, audit_path)
        verify_market_gate(replay)
        verify_identity(replay)
        verify_inputs(replay)
        verify_limits(replay)


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        raise SystemExit(f"FAIL: {error}") from error
