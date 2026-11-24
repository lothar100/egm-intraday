"""Exercise real TLS records and a strict HTTP profile with no TCP socket, DNS or listener."""
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
import threading
import time
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ops"), str(ROOT / "tests/support")]
from inspect_robinhood_quote_fixture import LIMIT, inspect_quote_body
from robinhood_quote_pilot import SignedQuoteRequest
import robinhood_tls_fixture as fixture

# Synthetic auth-shaped values. This test never uses or generates trading credentials.
API_KEY = b"rh-api-00000000-0000-4000-8000-000000000000"
TIMESTAMP = 1767623400
SIGNATURE = b"\xf6" * 64
REQUEST = SignedQuoteRequest(API_KEY, SIGNATURE, TIMESTAMP)
CANARY = b"do-not-print-wire-content"
BODY = (b'{"results":[{"symbol":"BTC-USD","price":10.15,"bid_inclusive_of_sell_spread":10.10,'
        b'"sell_spread":0.001,"ask_inclusive_of_buy_spread":10.20,"buy_spread":0.001}]}')
EXPECTED_REQUEST = (
    b"GET /api/v1/crypto/marketdata/best_bid_ask/?symbol=BTC-USD HTTP/1.1\r\n"
    b"Host: egm-quote-fixture.invalid\r\nConnection: close\r\nAccept: application/json\r\n"
    b"Accept-Encoding: identity\r\nx-api-key: " + API_KEY +
    b"\r\nx-timestamp: 1767623400\r\nx-signature: " + b64encode(SIGNATURE) + b"\r\n\r\n"
)


def check(ok, reason):
    if not ok:
        raise AssertionError(reason)


def cert_base(subject, issuer, use_key):
    now = datetime.now(timezone.utc)
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(use_key)
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(hours=2))
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(use_key), critical=False))


def issuing_ca(common_name):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    ca = (cert_base(name, name, key.public_key())
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .sign(key, hashes.SHA256()))
    return key, ca


def server_context(temp, issuer, hostname):
    issuer_key, issuer_cert = issuer
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    cert = (cert_base(name, issuer_cert.subject, key.public_key())
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(issuer_key, hashes.SHA256()))
    # OpenSSL needs a file to load test-only PEM. The CA key stays in memory; no files survive the fixture.
    path = temp / (hostname + ".pem")
    path.touch(mode=0o600, exist_ok=False)
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM) +
                     key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(path)
    path.unlink()
    return context


def response(body=BODY, *, status=b"200 OK", fields=(), length=None):
    length = len(body) if length is None else length
    return (b"HTTP/1.1 " + status + b"\r\nContent-Type: application/json\r\nContent-Length: " +
            str(length).encode("ascii") + b"\r\n" + b"".join(field + b"\r\n" for field in fields) + b"\r\n" + body)


def conduct(context, ca_pem, fragments, *, timeout_ns=1_000_000_000, stall_handshake=False, wait_between=0,
            abrupt=False):
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    stop = threading.Event()
    trace = dict(requests=0, wireMatches=False, bodyFragments=0, extraRequest=False)
    def serve():
        with right:
            if stall_handshake:
                stop.wait(1)
                return
            right.settimeout(1.5)
            try:
                with context.wrap_socket(right, server_side=True) as tls:
                    request = bytearray()
                    while b"\r\n\r\n" not in request and len(request) < 1024:
                        data = tls.recv(1024 - len(request))
                        if not data:
                            return
                        request.extend(data)
                    trace.update(requests=1, wireMatches=bytes(request) == EXPECTED_REQUEST)
                    # Try SSL recv, not pending(): a second record may still be encrypted in the OS buffer.
                    tls.setblocking(False)
                    try:
                        trace["extraRequest"] = bool(tls.recv(1))
                    except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                        pass
                    finally:
                        tls.settimeout(1.5)
                    for index, part in enumerate(fragments):
                        if index and wait_between and stop.wait(wait_between):
                            return
                        tls.sendall(part)
                        trace["bodyFragments"] += 1
                    if abrupt:
                        # detach/close is deliberately not TLS close_notify.
                        raw = socket.socket(fileno=tls.detach())
                        raw.close()
                    else:
                        with tls.unwrap():
                            pass
            except ssl.SSLError as err:
                if err.reason == "APPLICATION_DATA_AFTER_CLOSE_NOTIFY":
                    trace["extraRequest"] = True
            except (OSError, ValueError):
                # Handshake failures, rejected replies and the early-close tests are expected.
                pass

    thread = threading.Thread(target=serve, daemon=True)
    with left:
        thread.start()
        start = time.monotonic_ns()
        try:
            data = fixture.exchange(left, ca_pem, REQUEST, start + timeout_ns)
            result = ("observed", data)
        except fixture.FixtureFailure as err:
            result = (str(err), None)
        finally:
            stop.set()
            thread.join(2)
    check(not thread.is_alive(), "Fixture thread did not shut down")
    check(not trace["extraRequest"], "Second request detected")
    check(CANARY.decode() not in result[0], "Wire content escaped as a reason")
    return result, trace


def rejected(result, reason, count=1):
    outcome, trace = result
    check(outcome == (reason, None) and trace["requests"] == count and
          trace["wireMatches"] is bool(count), "Unexpected rejection or request count: " + outcome[0])


def verify():
    issuer = issuing_ca("ephemeral egm tls root")
    untrusted = issuing_ca("untrusted egm tls root")
    pem = issuer[1].public_bytes(serialization.Encoding.PEM).decode("ascii")
    other_pem = untrusted[1].public_bytes(serialization.Encoding.PEM).decode("ascii")
    with TemporaryDirectory(prefix="egm-local-tls-") as path:
        good = server_context(Path(path), issuer, fixture.FIXTURE_HOST)
        wrong_host = server_context(Path(path), issuer, "wrong-fixture.invalid")
        with TemporaryDirectory(prefix="egm-tls-keylog-") as state, patch.dict(
                "os.environ", {"HTTPS_PROXY": "https://unapproved.invalid", "SSLKEYLOGFILE": state + "/keylog"}), patch.object(
                socket, "getaddrinfo", side_effect=AssertionError("DNS is prohibited")), patch.object(
                socket, "create_connection", side_effect=AssertionError("Dialing is prohibited")):
            outcome, trace = conduct(good, pem, [response()])
            check(outcome == ("observed", BODY) and trace["requests"] == 1 and trace["wireMatches"],
                  "One anonymous stream must deliver an exact GET and complete response")
            quote = inspect_quote_body(outcome[1], "v1", "BTC-USD")
            check((quote["bid"], quote["ask"], quote["providerTimestampBasis"]) ==
                  ("10.10", "10.20", "missingV1QuoteTimestamp"), "Fixture quote diagnostics drift")
            rejected(conduct(wrong_host, pem, []), "tlsVerificationRejected", 0)
            rejected(conduct(good, other_pem, []), "tlsVerificationRejected", 0)
            rejected(conduct(good, pem, [response(status=b"307 Temporary Redirect", fields=(
                b"Location: https://redirect.invalid/" + CANARY,))]), "redirect")
            rejected(conduct(good, pem, [response(fields=(b"Location: " + CANARY,))]), "redirect")
            for status in (b"401 Unauthorized", b"429 Too Many Requests", b"503 Unavailable"):
                rejected(conduct(good, pem, [response(status=status)]), "httpNot200")
            rejected(conduct(good, pem, [b"HTTP/1.1 200 OK\r\nX-Debug:" + CANARY]), "headersTruncated")
            rejected(conduct(good, pem, [b"HTTP/1.1 200 OK\r\nX-Debug:" + b"x" * fixture.HEAD_LIMIT]), "headersTooLarge")
            rejected(conduct(good, pem, [response(fields=(b"content-length: 42",))]), "duplicateHeader")
            rejected(conduct(good, pem, [response(fields=(b"Transfer-Encoding: chunked",))]), "unsupportedFraming")
            rejected(conduct(good, pem, [b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"]),
                     "unsupportedFraming")
            rejected(conduct(good, pem, [response(fields=(b" prior continuation",))]), "invalidHeader")
            rejected(conduct(good, pem, [response(fields=(b"Content-Encoding: gzip",))]), "unsupportedEncoding")
            rejected(conduct(good, pem, [response(b"", length=LIMIT+1)]), "bodyTooLarge")
            full = BODY.ljust(LIMIT)
            check(conduct(good, pem, [response(full)])[0] == ("observed", full), "Exact response cap failed")
            rejected(conduct(good, pem, [response(BODY[:-1], length=len(BODY))]), "bodyTruncated")
            rejected(conduct(good, pem, [response(), CANARY]), "trailingData")
            rejected(conduct(good, pem, [response()], abrupt=True), "tlsOrIoFailure")
            rejected(conduct(good, pem, [], timeout_ns=160_000_000, stall_handshake=True), "deadline", 0)
            header = response(b"", length=len(BODY))
            trickle = conduct(good, pem, [header, *[bytes([v]) for v in BODY[:24]]],
                               timeout_ns=280_000_000, wait_between=0.035)
            rejected(trickle, "deadline")
            check(trickle[1]["bodyFragments"] > 2, "Deadline test did not observe progressing fragments")
            oversized_headers = b"HTTP/1.1 200 OK\r\nX-Blob:" + b"X" * 1024
            rejected(conduct(good, pem, [oversized_headers, b"X", b"X", b"X", b"X", b"X", b"X"],
                             timeout_ns=175_000_000, wait_between=0.040), "deadline")
            rejected(conduct(good, pem, [response(), CANARY], timeout_ns=175_000_000,
                             wait_between=0.4), "deadline")
            check(not Path(state, "keylog").exists(), "Ambient TLS keylog variable was honored")
    # No socket() call is needed even for admission negatives.
    unconnected, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    unconnected.close()
    with peer:
        try:
            fixture.exchange(unconnected, pem, REQUEST, time.monotonic_ns() + 1_000_000_000)
        except fixture.FixtureFailure as err:
            check(str(err) == "notAnonymousLocalStream", "Unexpected socket-admission result")
        else:
            raise AssertionError("Unconnected socket was admitted")
    print("PASS: one actual private TLS stream, verified trust/hostname, exact GET and bounded fail-closed framing")
    print("PASS: absolute deadline across stalled handshake/header and progressing body; no network or raw audit")


if __name__ == "__main__":
    verify()
