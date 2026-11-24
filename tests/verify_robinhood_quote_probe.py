"""Verify fake probe admission, one-attempt deadlines, clock provenance and audit output."""
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import rehearse_robinhood_quote_probe as probe


PAIR = "BTC-USD"
CANARY = "never-return-this-synthetic-material"
RAW = {v: (ROOT / "fixtures" / f"synthetic-robinhood-crypto-quote-{v}.json").read_bytes() for v in ("v1", "v2")}
KEYS = set(("schemaVersion kind origin apiVersion symbol outcome reason fakeSignerCalls fakeTransportCalls "
            "dispatchAtModelNs modelSettledAtNs modelDeadlineNs payloadClockObservation payloadClockOffsetNs "
            "receivedAtUtc quoteAgeMs sourceEventAtUtc readinessVerified replayEligible orderable networkRequested "
            "signedRequest strategyResults marketStatus sizeVerified tradabilityVerified").split())


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def sealed(report):
    check(report.keys() == KEYS and report["kind"] == "robinhoodCryptoQuoteProbeRehearsal" and
          report["origin"] == "syntheticFixture" and report["schemaVersion"] == 1 and report["symbol"] == PAIR and
          report["marketStatus"] == "unknown" and report["modelDeadlineNs"] == 250_000_000, report)
    check(all(report[k] is False for k in ("readinessVerified", "replayEligible", "orderable", "networkRequested",
                                           "signedRequest", "sizeVerified", "tradabilityVerified")), report)
    check(all(report[k] is None for k in ("receivedAtUtc", "quoteAgeMs", "sourceEventAtUtc", "strategyResults")),
          report)
    encoded = json.dumps(report)
    check(all(term not in encoded for term in (CANARY, "https://", "101.0123", "99.9987", "Authorization")), encoded)
    return report


def run(version="v2", *, target=None, dest=None, sign_ns=1_000_000, exchange_ns=2_000_000,
        status=200, location=None, raw=None, bad_ticket=False, signer_fail=False, no_response=False):
    expected = probe.model_target(version, PAIR)
    marker = object()
    signer = probe.FakeSigner(sign_ns, marker if not bad_ticket else object(), signer_fail)
    reply = (None if no_response else probe.Reply(status, expected if dest is None else dest,
                                                  RAW[version] if raw is None else raw, location))
    transport = probe.FakeTransport(exchange_ns, marker, reply)
    # Observe actual invocation counts separately; a reported count alone cannot establish no dispatch.
    with patch.object(probe.FakeSigner, "mint", autospec=True, side_effect=probe.FakeSigner.mint) as minted:
        with patch.object(probe.FakeTransport, "exchange", autospec=True,
                          side_effect=probe.FakeTransport.exchange) as sent:
            result = sealed(probe.rehearse(version, PAIR, expected if target is None else target, signer, transport))
            check(result["fakeSignerCalls"] == minted.call_count <= 1 and
                  result["fakeTransportCalls"] == sent.call_count <= 1, result)
            if minted.called:
                check(minted.call_args.args == (signer, expected), minted.call_args)
            if sent.called:
                obj, actual, ticket = sent.call_args.args
                check(obj is transport and actual == expected and ticket.marker is marker and
                      ticket.target == expected and ticket.minted_at_ns == sign_ns, sent.call_args)
    return result


def reason(report, why, calls, settled):
    check((report["reason"], report["fakeSignerCalls"], report["fakeTransportCalls"],
           report["modelSettledAtNs"]) == (why, *calls, settled), report)
    check(report["outcome"] == ("shapeObserved" if why == "shapeOnlyNoReadiness" else "rejected"), report)
    if calls[1] == 0:
        check(report["dispatchAtModelNs"] is None, report)


def clock(report, observation, offset):
    check((report["payloadClockObservation"], report["payloadClockOffsetNs"]) == (observation, offset), report)


def verify(evidence):
    v2 = probe.model_target("v2", PAIR)
    check(v2 == probe.Target("GET", "https://robinhood-crypto-quote.invalid",
                             "/api/v2/crypto/marketdata/best_bid_ask/", "symbol=BTC-USD"), v2)
    for target in (
        replace(v2, method="POST"), replace(v2, method="get"), replace(v2, method="HEAD"),
        replace(v2, origin="https://trading.robinhood.com"), replace(v2, origin=v2.origin + ":443"),
        replace(v2, origin=v2.origin + "@" + CANARY + ".invalid"), replace(v2, path=v2.path + "/"),
        replace(v2, path="/api/v2/crypto/trading/orders/"), replace(v2, path="/api/v2/crypto/trading/accounts/"),
        replace(v2, query="symbol=BTC-USD&symbol=ETH-USD"), replace(v2, query="symbol=BTC-USD#" + CANARY),
        replace(v2, query="symbol=BTC%2DUSD"), replace(v2, query="symbol=ETH-USD"),
        {"method": "GET", "origin": v2.origin, "path": v2.path, "query": v2.query},
    ):
        reason(run(target=target), "requestTargetRejected", (0, 0), 0)
    for version, pair in (("v3", PAIR), ("v1", "BTC-USD&symbol=ETH-USD")):
        try:
            probe.rehearse(version, pair, v2, object(), object())
        except ValueError:
            pass
        else:
            raise AssertionError("Selected an unsupported version or pair")
    reason(run(sign_ns=True), "invalidTestDouble", (0, 0), 0)
    reason(run(exchange_ns=-1), "invalidTestDouble", (0, 0), 0)
    reason(run(signer_fail=True), "signerNoBoundTicket", (1, 0), 1_000_000)
    reason(run(bad_ticket=True), "signerNoBoundTicket", (1, 0), 1_000_000)
    deadline = probe.DEADLINE_NS
    reason(run(sign_ns=deadline), "signerDeadline", (1, 0), deadline)
    reason(run(sign_ns=deadline+1), "signerDeadline", (1, 0), deadline)
    on_time = run(sign_ns=deadline-1, exchange_ns=0)
    reason(on_time, "shapeOnlyNoReadiness", (1, 1), deadline-1)
    check(on_time["dispatchAtModelNs"] == deadline-1, on_time)
    # Check the actual decoder was not called: even a valid late body must never be published.
    with patch.object(probe, "inspect", side_effect=AssertionError("Ineligible body decoded")):
        for options in (dict(exchange_ns=deadline-1_000_000), dict(exchange_ns=deadline+1), dict(no_response=True)):
            result = run(**options)
            reason(result, "transportDeadline", (1, 1), deadline)
            clock(result, "notExamined", None)
        for options in (dict(status=302), dict(status=307, location="https://" + CANARY + ".invalid"),
                        dict(location="https://" + CANARY + ".invalid"), dict(dest=replace(v2, origin=CANARY)),
                        dict(dest=replace(v2, path=probe.model_target("v1", PAIR).path))):
            reason(run(**options), "redirectOrDestinationRejected", (1, 1), 3_000_000)
        for status in (201, 401, 403, 429, 503):
            reason(run(status=status), "httpNot200", (1, 1), 3_000_000)
        reason(run(status=True), "invalidMockResponse", (1, 1), 3_000_000)
    reason(run(raw=RAW["v1"]), "responseIdentityRejected", (1, 1), 3_000_000)
    reason(run(raw=RAW["v2"].replace(b"BTC-USD", b"ETH-USD")), "responseIdentityRejected", (1, 1), 3_000_000)
    for raw in (b"{" + CANARY.encode(), RAW["v2"].ljust(16_385),
                RAW["v2"].replace(b"99.998700", b"111.22"),  # Crossed quote.
                RAW["v2"].replace(b'"ask":', b'"timestamp":"2026-01-05T14:30:00Z","ask":')):
        reason(run(raw=raw), "quoteShapeRejected", (1, 1), 3_000_000)
    shape = run()
    reason(shape, "shapeOnlyNoReadiness", (1, 1), 3_000_000)
    clock(shape, "notInDocumentedV2BestPriceShape", None)
    missing = RAW["v1"].replace(b',\n        "timestamp": "2026-01-05T14:30:00.000000123Z"', b"")
    clock(run("v1", raw=missing), "missingV1QuoteTimestamp", None)
    for stamp, observation, offset in (
        (b"2026-01-05T14:30:00.000000123Z", "withinModelWindowSemanticsUnverified", -2_999_877),
        (b"2026-01-05T14:29:59.003000000Z", "withinModelWindowSemanticsUnverified", -1_000_000_000),
        (b"2026-01-05T14:29:59.002999999Z", "staleRelativeToModel", -1_000_000_001),
        (b"2026-01-05T14:30:00.003000000+00:00", "withinModelWindowSemanticsUnverified", 0),
        (b"2026-01-05T14:30:00.003000001Z", "futureRelativeToModel", 1),
        (b"2026-01-05T14:30:00.003000000+01:00", "notExamined", None),
    ):
        timed = run("v1", raw=RAW["v1"].replace(b"2026-01-05T14:30:00.000000123Z", stamp))
        clock(timed, observation, offset)
        expected = ("shapeOnlyNoReadiness" if observation.startswith("within") else
                    "quoteShapeRejected" if observation == "notExamined" else "payloadClockOutsideModelWindow")
        reason(timed, expected, (1, 1), 3_000_000)
    for version in ("v1", "v2"):
        outputs = []
        for timezone in ("UTC", "America/New_York"):
            process = subprocess.run([sys.executable, "-B", probe.__file__, version], capture_output=True, timeout=10,
                                     env=dict(os.environ, TZ=timezone, ROBINHOOD_API_KEY=CANARY, HTTPS_PROXY=CANARY))
            check(process.returncode == 0 and not process.stderr and process.stdout.count(b"\n") == 1, process)
            check(sealed(json.loads(process.stdout)) == run(version), process)
            outputs.append(process.stdout)
        check(outputs[0] == outputs[1], "Machine timezone changed logical timing")
        if evidence:
            with (evidence / f"robinhood-quote-probe-{version}.json").open("xb") as file:
                file.write(outputs[0])
        print(f"{version} probe audit SHA-256 {sha256(outputs[0]).hexdigest()}")
    rejected = subprocess.run([sys.executable, "-B", probe.__file__, CANARY], capture_output=True, timeout=10)
    check(rejected.returncode == 2 and not rejected.stdout and CANARY.encode() not in rejected.stderr, rejected)
    print("PASS: fake one-shot Robinhood scope, deadline/late-result and sanitized timing diagnostics only")


if __name__ == "__main__":
    verify(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
