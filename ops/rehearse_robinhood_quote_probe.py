"""Rehearse one in-memory quote attempt using only a fake signer and fake transport."""
import argparse
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path

from inspect_robinhood_quote_fixture import describe_quote_request, inspect, load_bytes


# Intentionally not a Robinhood endpoint. This model cannot perform an exchange.
ORIGIN = "https://robinhood-crypto-quote.invalid"
DEADLINE_NS = 250_000_000
PAYLOAD_LAG_LIMIT_NS = 1_000_000_000
SECOND_NS = 1_000_000_000
UTC_EPOCH = datetime(1970, 1, 1)
SYNTHETIC_START_WALL = "2026-01-05T14:30:00Z"


@dataclass(frozen=True)
class Target:
    method: str
    origin: str
    path: str
    query: str


@dataclass(frozen=True)
class ClockedTicket:
    target: Target
    marker: object
    minted_at_ns: int


@dataclass(frozen=True)
class Reply:
    status: int
    destination: Target
    envelope: bytes
    location: str | None = None


@dataclass(frozen=True)
class FakeSigner:
    delay_ns: int
    marker: object
    fail: bool = False

    def mint(self, target):
        if self.fail:
            return None
        # Identity only; this is not a credential, header, signature or provider algorithm.
        return ClockedTicket(target, self.marker, self.delay_ns)


@dataclass(frozen=True)
class FakeTransport:
    delay_ns: int
    marker: object
    reply: Reply | None

    def exchange(self, target, ticket):
        if ticket.target != target or ticket.marker is not self.marker:
            return None
        return self.reply


def model_target(version, pair):
    descriptor = describe_quote_request(version, pair)
    return Target(descriptor["method"], ORIGIN, descriptor["path"], "symbol=" + descriptor["query"]["symbol"])


def matches(target, expected):
    return (type(target) is Target and all(type(value) is str for value in
            (target.method, target.origin, target.path, target.query)) and target == expected)


def utc_ns(text):
    # Input is fixed or validated by the decoder. Keep all nine digits (nothing goes through float).
    core = text.removesuffix("Z").removesuffix("+00:00")
    seconds, _, fraction = core.partition(".")
    span = datetime.strptime(seconds, "%Y-%m-%dT%H:%M:%S") - UTC_EPOCH
    return (span.days * 86_400 + span.seconds) * SECOND_NS + int(fraction.ljust(9, "0"))


def rehearse(version, pair, candidate, signer, transport):
    expected = model_target(version, pair)
    report = dict(schemaVersion=1, kind="robinhoodCryptoQuoteProbeRehearsal", origin="syntheticFixture",
                  apiVersion=version, symbol=pair, outcome="rejected", reason=None, fakeSignerCalls=0,
                  fakeTransportCalls=0, dispatchAtModelNs=None, modelSettledAtNs=0, modelDeadlineNs=DEADLINE_NS,
                  payloadClockObservation="notExamined", payloadClockOffsetNs=None,
                  receivedAtUtc=None, quoteAgeMs=None, sourceEventAtUtc=None, readinessVerified=False,
                  replayEligible=False, orderable=False, networkRequested=False, signedRequest=False,
                  strategyResults=None, marketStatus="unknown", sizeVerified=False, tradabilityVerified=False)

    def done(reason, *, outcome="rejected"):
        report.update(reason=reason, outcome=outcome)
        return report

    def valid_delay(value):
        return type(value) is int and 0 <= value <= 10 * SECOND_NS

    if not matches(candidate, expected):
        return done("requestTargetRejected")
    # No open-ended implementation or callback can be supplied at this seam.
    if (type(signer) is not FakeSigner or type(transport) is not FakeTransport or
            not valid_delay(signer.delay_ns) or not valid_delay(transport.delay_ns) or type(signer.fail) is not bool):
        return done("invalidTestDouble")
    report["fakeSignerCalls"] = 1
    ticket = signer.mint(expected)
    if signer.delay_ns >= DEADLINE_NS:
        report["modelSettledAtNs"] = DEADLINE_NS
        return done("signerDeadline")
    report["modelSettledAtNs"] = signer.delay_ns
    if (ticket is None or not matches(ticket.target, expected) or type(ticket.marker) is not object or
            ticket.marker is not transport.marker or ticket.minted_at_ns != signer.delay_ns):
        return done("signerNoBoundTicket")
    report["fakeTransportCalls"] = 1
    report["dispatchAtModelNs"] = signer.delay_ns
    reply = transport.exchange(expected, ticket)
    completion = signer.delay_ns + transport.delay_ns
    if reply is None or completion >= DEADLINE_NS:
        report["modelSettledAtNs"] = DEADLINE_NS
        return done("transportDeadline")
    report["modelSettledAtNs"] = completion
    if type(reply) is not Reply or type(reply.status) is not int or not 100 <= reply.status <= 599:
        return done("invalidMockResponse")
    if (300 <= reply.status < 400 or reply.location is not None or not matches(reply.destination, expected)):
        return done("redirectOrDestinationRejected")
    if reply.status != 200:
        return done("httpNot200")
    try:
        quote = inspect(reply.envelope)
    except (ValueError, RecursionError):
        return done("quoteShapeRejected")
    if (quote["apiVersion"], quote["symbol"]) != (version, pair):
        return done("responseIdentityRejected")

    stamp = quote["providerTimestampRaw"]
    if stamp is None:
        report["payloadClockObservation"] = quote["providerTimestampBasis"]
    else:
        offset = utc_ns(stamp) - (utc_ns(SYNTHETIC_START_WALL) + completion)
        report["payloadClockOffsetNs"] = offset
        if offset > 0:
            report["payloadClockObservation"] = "futureRelativeToModel"
            return done("payloadClockOutsideModelWindow")
        if offset < -PAYLOAD_LAG_LIMIT_NS:
            report["payloadClockObservation"] = "staleRelativeToModel"
            return done("payloadClockOutsideModelWindow")
        report["payloadClockObservation"] = "withinModelWindowSemanticsUnverified"
    return done("shapeOnlyNoReadiness", outcome="shapeObserved")


def main():
    class ProbeArguments(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "Expected exactly one synthetic API version: v1 or v2.\n")

    cli = ProbeArguments(description=__doc__)
    cli.add_argument("version", choices=("v1", "v2"))
    version = cli.parse_args().version
    pair = "BTC-USD"
    source = Path(__file__).resolve().parents[1] / "fixtures" / f"synthetic-robinhood-crypto-quote-{version}.json"
    target, marker = model_target(version, pair), object()
    try:
        raw = load_bytes(source)
    except (ValueError, OSError):
        cli.exit(1, "Synthetic probe fixture unavailable.\n")
    audit = rehearse(version, pair, target, FakeSigner(1_000_000, marker),
                     FakeTransport(2_000_000, marker, Reply(200, target, raw)))
    print(json.dumps(audit, separators=(",", ":"), ensure_ascii=True))
    return 0 if audit["outcome"] == "shapeObserved" else 1


if __name__ == "__main__":
    raise SystemExit(main())
