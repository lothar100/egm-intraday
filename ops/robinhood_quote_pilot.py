"""One v1 BTC-USD quote request contract. There is no live launcher or HTTP adapter here."""
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import sys
import time

from inspect_robinhood_quote_fixture import LIMIT, inspect_quote_body


HOST = "trading.robinhood.com"
METHOD = "GET"
TARGET = "/api/v1/crypto/marketdata/best_bid_ask/?symbol=BTC-USD"
URL = "https://" + HOST + TARGET
KEY_SHAPE = re.compile(rb"rh-api-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
SECOND_NS = 1_000_000_000
BUDGET_NS = 5 * SECOND_NS


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class SignedQuoteRequest:
    # Auth inputs are not represented or logged. The trusted future adapter needs the headers in memory.
    _api_key: bytes
    _signature: bytes
    _unix_seconds: int

    @property
    def host(self):
        return HOST

    @property
    def target(self):
        return TARGET

    @property
    def method(self):
        return METHOD

    @property
    def body(self):
        return None

    def headers(self):
        return (("x-api-key", self._api_key.decode("ascii")),
                ("x-timestamp", str(self._unix_seconds)),
                ("x-signature", b64encode(self._signature).decode("ascii")))


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class QuoteReply:
    status: int
    url: str
    location_present: bool
    media_type: str
    content_encoding: str | None
    body: bytes


def valid_key(api_key):
    # Only keys in the current documented issuance format are in this pilot.
    return type(api_key) is bytes and KEY_SHAPE.fullmatch(api_key) is not None


def signing_message(api_key, unix_seconds):
    if not valid_key(api_key) or type(unix_seconds) is not int or not 0 < unix_seconds < 2**53:
        raise ValueError("Invalid signing inputs.")
    # All fields in this pinned profile are ASCII (also exact UTF-8). Full target includes the query.
    return api_key + str(unix_seconds).encode("ascii") + TARGET.encode("ascii") + b"GET"


def sign_ed25519(seed, message):
    """Library-backed primitive for the offline public-vector check; no key loading."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    if type(seed) is not bytes or len(seed) != 32 or type(message) is not bytes:
        raise ValueError("Invalid Ed25519 inputs.")
    return Ed25519PrivateKey.from_private_bytes(seed).sign(message)


@dataclass(frozen=True)
class _AcceptedQuote:
    body_sha256: str
    price_basis: str
    bid: str
    ask: str


def one_attempt(api_key=None, *, signer=None, exchange=None, wall_ns=time.time_ns, tick_ns=time.monotonic_ns):
    """Execute the contract against an injected trusted adapter only. No adapter is provisioned here.

    The future runner must enforce its own absolute deadline, including DNS, and one direct TLS GET.
    Exchange return values are observations from that adapter, not broker authenticity assertions.
    """
    out, _ = _owned_attempt(api_key, signer=signer, exchange=exchange, wall_ns=wall_ns, tick_ns=tick_ns)
    return out


def _owned_attempt(api_key, *, signer, exchange, wall_ns, tick_ns, retain_accepted=False):
    """One shared admission; the private result exists only after strict acceptance."""
    attempts = 0
    def result(reason, quote=None):
        return (dict(schemaVersion=1, kind="robinhoodQuotePilotContract", apiVersion="v1", symbol="BTC-USD",
                     outcome="quoteShapeObserved" if quote else "closed", reason=reason,
                     injectedExchangeAttempts=attempts, quote=quote, sourceEventAtUtc=None, receivedAtUtc=None,
                     quoteAgeMs=None, sizeVerified=False, marketStatus="unknown", readinessVerified=False,
                     replayEligible=False, orderable=False, strategyResult=None), None)

    if not callable(signer) or not callable(exchange):
        return result("trustedLauncherUnavailable")
    if not valid_key(api_key):
        return result("missingOrInvalidConfiguration")
    try:
        start = tick_ns()
        wall = wall_ns()
        if type(start) is not int or start < 0 or type(wall) is not int:
            return result("clockRejected")
        timestamp = wall // SECOND_NS
        if not 0 < timestamp < 2**53:
            return result("clockRejected")
        signature = signer(signing_message(api_key, timestamp))
        if type(signature) is not bytes or len(signature) != 64:
            return result("signingRejected")
        ready = tick_ns()
    except Exception:
        # Neither diagnostics from clock/signer nor auth inputs leave this boundary.
        return result("preflightFailed")
    if type(ready) is not int or ready < start:
        return result("clockRejected")
    if ready - start >= BUDGET_NS:
        return result("deadline")

    attempts = 1
    try:
        request = SignedQuoteRequest(api_key, signature, timestamp)
        reply = exchange(request, BUDGET_NS - (ready - start))
        finished = tick_ns()
    except TimeoutError:
        return result("deadline")
    except Exception:
        return result("transportFailed")
    if type(finished) is not int or finished < ready:
        return result("clockRejected")
    if finished - start >= BUDGET_NS:
        return result("deadline")
    if type(reply) is not QuoteReply or type(reply.status) is not int or not 100 <= reply.status <= 599:
        return result("transportMetadataRejected")
    if (type(reply.url) is not str or reply.url != URL or reply.location_present is not False or
            300 <= reply.status <= 399):
        return result("redirectOrDestinationRejected")
    if reply.status != 200:
        return result("httpNot200")
    if (type(reply.media_type) is not str or reply.media_type not in ("application/json", "application/json; charset=utf-8")
            or (reply.content_encoding is not None and
                (type(reply.content_encoding) is not str or reply.content_encoding != "identity"))):
        return result("responseEncodingRejected")
    if type(reply.body) is not bytes or not 0 < len(reply.body) <= LIMIT:
        return result("responseSizeRejected")
    try:
        quote = inspect_quote_body(reply.body, "v1", "BTC-USD")
    except (ValueError, RecursionError):
        return result("quoteShapeRejected")
    # A fixed subset of strict numbers and timestamp provenance; not the raw reply or header data.
    audit, _ = result("diagnosticsOnly", {k: quote[k] for k in
                      ("priceBasis", "bid", "ask", "locked", "providerTimestampRaw", "providerTimestampBasis")})
    accepted = (_AcceptedQuote(sha256(reply.body).hexdigest(), quote["priceBasis"], quote["bid"], quote["ask"])
                if retain_accepted else None)
    return audit, accepted


if __name__ == "__main__":
    # This command accepts no credentials, command options, environment or file-based fallback.
    audit = one_attempt()
    if len(sys.argv) != 1:
        audit["reason"] = "argumentsNotSupported"
    print(json.dumps(audit, separators=(",", ":"), ensure_ascii=True))
    raise SystemExit(2)
