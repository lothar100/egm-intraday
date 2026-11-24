"""Validate the closed pilot contract; optionally exercise installed Ed25519 using public vectors."""
from base64 import b64decode
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import robinhood_quote_pilot as pilot

# RFC 8032 §7.1 public test values only; never provider secrets.
SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
RfcEmptySig = bytes.fromhex("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
                            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
API_KEY = b"rh-api-00000000-0000-4000-8000-000000000000"
SECONDS = 1767623400
TARGET = "/api/v1/crypto/marketdata/best_bid_ask/?symbol=BTC-USD"
MESSAGE = b"rh-api-00000000-0000-4000-8000-0000000000001767623400/api/v1/crypto/marketdata/best_bid_ask/?symbol=BTC-USDGET"
# Computed independently with the system OpenSSL EVP primitive, using the public seed above.
BASE64_SIG = "ug+aOR8AOnoQRnnXc3FsWVhMLvLhoPKF/0vKlracy3h0OBf+12wq4Vu8BaVZw3WYLEBjsQns2Xoo1pzGXopvCA=="
SIG = b64decode(BASE64_SIG)
CANARY = "synthetic-auth-and-response-canary"
BODY = (b'{"results":[{"symbol":"BTC-USD","price":101.0250,"bid_inclusive_of_sell_spread":101.012345678901234567,'
        b'"sell_spread":0.0125,"ask_inclusive_of_buy_spread":101.0400,"buy_spread":0.0150,'
        b'"timestamp":"2026-01-05T14:30:00.000000123Z"}]}')
REPLY = pilot.QuoteReply(200, "https://trading.robinhood.com" + TARGET, False, "application/json", None, BODY)


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def canary(_=None):
    raise RuntimeError(CANARY)


def run(*, api_key=API_KEY, signer=None, exchange=None, ticks=(0, 3, 7), wall=SECONDS * 10**9 + 999_999_999,
        signed=SIG, reply=REPLY, expected_sign=1, expected_send=1):
    tick = iter(ticks)
    calls = [0, 0]

    def default_sign(data):
        calls[0] += 1
        check(data == MESSAGE, "Incorrect signing transcript")
        return signed

    def default_send(req, remaining):
        calls[1] += 1
        check((req.host, req.target, req.method, req.body) ==
              ("trading.robinhood.com", TARGET, "GET", None), "Incorrect request target/body")
        check(req.headers() == (("x-api-key", API_KEY.decode()), ("x-timestamp", str(SECONDS)),
                                ("x-signature", BASE64_SIG)), "Incorrect auth headers")
        check(all(s not in repr(req) for s in (API_KEY.decode(), BASE64_SIG, CANARY)), "Leaking request repr")
        check(0 < remaining <= pilot.BUDGET_NS and remaining == pilot.BUDGET_NS - (ticks[1] - ticks[0]),
              "Transport budget did not include signing")
        return reply

    audit = pilot.one_attempt(api_key, signer=default_sign if signer is None else signer,
                              exchange=default_send if exchange is None else exchange,
                              tick_ns=lambda: next(tick), wall_ns=lambda: wall)
    check(calls == [expected_sign, expected_send], ("Actual call count", calls))
    encoded = json.dumps(audit)
    check(all(s not in encoded for s in (API_KEY.decode(), BASE64_SIG, CANARY, "x-api-key", "results",
                                          "trading.robinhood.com")), "Secret/raw data in audit")
    check(all(audit[k] is None for k in ("sourceEventAtUtc", "receivedAtUtc", "quoteAgeMs", "strategyResult")) and
          all(audit[k] is False for k in ("readinessVerified", "sizeVerified", "replayEligible", "orderable")) and
          audit["marketStatus"] == "unknown", "Unsupported readiness")
    return audit


def closed(audit, reason, count):
    check((audit["outcome"], audit["reason"], audit["injectedExchangeAttempts"], audit["quote"]) ==
          ("closed", reason, count, None), audit)


def verify_contract(evidence):
    check(pilot.signing_message(API_KEY, SECONDS) == MESSAGE, "Path/query/timestamp transcript")
    # No network object is needed even when passing the complete official transcript and one response.
    with patch.object(socket, "socket", side_effect=AssertionError("Unexpected network socket")):
        observed = run()
        check(observed["outcome"] == "quoteShapeObserved" and observed["reason"] == "diagnosticsOnly" and
              observed["injectedExchangeAttempts"] == 1 and
              observed["quote"] == dict(priceBasis="v1MarketMakerSpreadIncluded", bid="101.012345678901234567",
                       ask="101.0400", locked=False, providerTimestampRaw="2026-01-05T14:30:00.000000123Z",
                       providerTimestampBasis="payloadTimestampSemanticsUnverified"), observed)
        for config in (None, API_KEY.decode(), b"", API_KEY + b"\r\n", CANARY.encode()):
            closed(run(api_key=config, expected_sign=0, expected_send=0), "missingOrInvalidConfiguration", 0)
        closed(run(signer=canary, expected_sign=0, expected_send=0), "preflightFailed", 0)
        closed(run(signed=SIG[:-1], expected_send=0), "signingRejected", 0)
        closed(run(wall=0, expected_sign=0, expected_send=0), "clockRejected", 0)
        closed(run(ticks=(6, 5), expected_send=0), "clockRejected", 0)
        closed(run(ticks=(0, pilot.BUDGET_NS), expected_send=0), "deadline", 0)
        last = run(ticks=(0, pilot.BUDGET_NS-1, pilot.BUDGET_NS-1))
        check(last["quote"] == observed["quote"], "Rejected the final in-budget tick")
        with patch.object(pilot, "inspect_quote_body", side_effect=AssertionError("Rejected reply decoded")):
            closed(run(ticks=(0, 3, pilot.BUDGET_NS)), "deadline", 1)
            closed(run(ticks=(0, 3, pilot.BUDGET_NS+1)), "deadline", 1)
            closed(run(ticks=(0, 4, 3)), "clockRejected", 1)
            def timeout(req, remaining):
                raise TimeoutError(CANARY)
            closed(run(exchange=timeout, expected_send=0), "deadline", 1)
            def broken(req, remaining):
                raise RuntimeError(CANARY)
            closed(run(exchange=broken, expected_send=0), "transportFailed", 1)
            for reply in (replace(REPLY, status=307), replace(REPLY, location_present=True),
                          replace(REPLY, url="https://" + CANARY + ".invalid" + TARGET),
                          replace(REPLY, url=REPLY.url + "&symbol=ETH-USD")):
                closed(run(reply=reply), "redirectOrDestinationRejected", 1)
            for status in (201, 401, 403, 429, 503):
                closed(run(reply=replace(REPLY, status=status)), "httpNot200", 1)
            closed(run(reply=replace(REPLY, status=True)), "transportMetadataRejected", 1)
            for reply in (replace(REPLY, content_encoding="gzip"), replace(REPLY, content_encoding=CANARY),
                          replace(REPLY, media_type=CANARY)):
                closed(run(reply=reply), "responseEncodingRejected", 1)
            for body in (b"", BODY.ljust(16_385), CANARY):
                closed(run(reply=replace(REPLY, body=body)), "responseSizeRejected", 1)
        for body in (b'{"account_number":"' + CANARY.encode() + b'"}',
                     BODY.replace(b"BTC-USD", b"ETH-USD"), BODY.replace(b"101.0400", b"98.01"),
                     BODY.replace(b'"price":', b'"price":103.1,"price":'),
                     BODY.replace(b'2026-01-05T14:30:00.000000123Z', b'2026-01-05T14:30:00+01:00'), b"\xff"):
            closed(run(reply=replace(REPLY, body=body)), "quoteShapeRejected", 1)
        missing = BODY.replace(b',"timestamp":"2026-01-05T14:30:00.000000123Z"', b"")
        check(run(reply=replace(REPLY, body=missing))["quote"]["providerTimestampBasis"] ==
              "missingV1QuoteTimestamp", "Missing quote clock substituted")
    for args, reason in (([], "trustedLauncherUnavailable"), ([CANARY], "argumentsNotSupported")):
        p = subprocess.run([sys.executable, "-B", pilot.__file__, *args], capture_output=True, timeout=5,
                           env=dict(os.environ, ROBINHOOD_API_KEY=CANARY, ROBINHOOD_PRIVATE_KEY=CANARY),
                           input=CANARY.encode())
        check(p.returncode == 2 and p.stderr == b"" and CANARY.encode() not in p.stdout, "CLI was not closed")
        closed(json.loads(p.stdout), reason, 0)
    if evidence:
        data = (json.dumps(dict(origin="syntheticTestTranscript", observation=observed),
                           separators=(",", ":")) + "\n").encode()
        with (evidence / "robinhood-quote-pilot-contract.json").open("xb") as stream:
            stream.write(data)
        print("Synthetic pilot transcript SHA-256", sha256(data).hexdigest())
    print("PASS: closed launcher and exact one-attempt BTC-USD quote request/diagnostic contract")


def verify_public_vectors():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature

    check(pilot.sign_ed25519(SEED, b"") == RfcEmptySig, "RFC 8032 empty input vector")
    seed2 = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
    sig2 = bytes.fromhex("92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
                         "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")
    check(pilot.sign_ed25519(seed2, b"r") == sig2, "RFC 8032 one byte vector")
    transcript_sig = pilot.sign_ed25519(SEED, pilot.signing_message(API_KEY, SECONDS))
    check(transcript_sig == SIG, "Mismatch with independent OpenSSL EVP test signature")
    public = Ed25519PublicKey.from_public_bytes(
        bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"))
    public.verify(transcript_sig, MESSAGE)
    for altered in (MESSAGE.replace(b"?symbol=BTC-USD", b""), MESSAGE.replace(b"GET", b"POST"),
                    MESSAGE.replace(str(SECONDS).encode(), str(SECONDS+1).encode()), MESSAGE + b"{}"):
        try:
            public.verify(transcript_sig, altered)
        except InvalidSignature:
            continue
        raise AssertionError("Accepted an altered request transcript")
    print("PASS: Ed25519 library matches RFC 8032 and independently computed synthetic quote transcript")


if __name__ == "__main__":
    if sys.argv[1:] == ["--public-ed25519"]:
        verify_public_vectors()
    elif len(sys.argv) <= 2:
        verify_contract(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
    else:
        raise SystemExit("Expected a new evidence directory or --public-ed25519.")
