"""A test-only TLS/HTTP profile over an already connected, anonymous Unix stream."""
import re
import select
import socket
import ssl
import time

from robinhood_quote_pilot import HOST, LIMIT, METHOD, TARGET, SignedQuoteRequest


FIXTURE_HOST = "egm-quote-fixture.invalid"
HEAD_LIMIT = 4096
HEADER = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):[ \t]*([\x20-\x7e]*)")
STATUS = re.compile(rb"HTTP/1\.1 ([1-5][0-9]{2}) [\x20-\x7e]{0,128}")
CONTENT_LENGTH = re.compile(rb"(?:[1-9][0-9]{0,4})")


class FixtureFailure(Exception):
    """Static reason codes only. No diagnostics from the wire."""


def remaining(deadline):
    ns = deadline - time.monotonic_ns()
    if ns <= 0:
        raise FixtureFailure("deadline")
    return ns / 1_000_000_000


def io(tls, deadline, op, *args):
    # Try SSL first: decrypted data may already be buffered even when select would block.
    while True:
        remaining(deadline)
        try:
            value = op(*args)
        except ssl.SSLWantReadError:
            readable, _, _ = select.select([tls], [], [], remaining(deadline))
            if not readable:
                raise FixtureFailure("deadline") from None
        except ssl.SSLWantWriteError:
            _, writable, _ = select.select([], [tls], [], remaining(deadline))
            if not writable:
                raise FixtureFailure("deadline") from None
        else:
            remaining(deadline)
            return value


def request_bytes(request):
    if (type(request) is not SignedQuoteRequest or
            (request.host, request.method, request.target, request.body) != (HOST, METHOD, TARGET, None)):
        raise FixtureFailure("requestRejected")
    # Preserve the signed target and auth-shaped fields. Host and SNI intentionally name the fixture.
    fields = request.headers()
    if any(not re.fullmatch(r"[A-Za-z0-9+/=\-]{1,88}", val) for _, val in fields):
        raise FixtureFailure("requestRejected")
    lines = [f"{METHOD} {TARGET} HTTP/1.1", f"Host: {FIXTURE_HOST}", "Connection: close",
             "Accept: application/json", "Accept-Encoding: identity"]
    lines.extend(f"{key}: {val}" for key, val in fields)
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def read_reply(tls, deadline):
    header = bytearray()
    while b"\r\n\r\n" not in header:
        if len(header) == HEAD_LIMIT:
            raise FixtureFailure("headersTooLarge")
        data = io(tls, deadline, tls.recv, HEAD_LIMIT - len(header))
        if not data:
            raise FixtureFailure("headersTruncated")
        header.extend(data)
    block, body = bytes(header).split(b"\r\n\r\n", 1)
    status_line, *lines = block.split(b"\r\n")
    status = STATUS.fullmatch(status_line)
    if status is None:
        raise FixtureFailure("invalidStatus")
    fields = {}
    for line in lines:
        field = HEADER.fullmatch(line)
        if field is None:
            raise FixtureFailure("invalidHeader")
        key, value = field.group(1).lower(), field.group(2).rstrip(b" ")
        if key in fields:
            raise FixtureFailure("duplicateHeader")
        fields[key] = value
    code = int(status.group(1))
    if 300 <= code <= 399 or b"location" in fields:
        raise FixtureFailure("redirect")
    if code != 200:
        raise FixtureFailure("httpNot200")
    if b"transfer-encoding" in fields:
        raise FixtureFailure("unsupportedFraming")
    if (fields.get(b"content-encoding", b"identity") != b"identity" or
            fields.get(b"content-type") not in (b"application/json", b"application/json; charset=utf-8")):
        raise FixtureFailure("unsupportedEncoding")
    length = fields.get(b"content-length", b"")
    if not CONTENT_LENGTH.fullmatch(length):
        raise FixtureFailure("unsupportedFraming")
    length = int(length)
    if length > LIMIT:
        raise FixtureFailure("bodyTooLarge")
    data = bytearray(body)
    while len(data) < length:
        part = io(tls, deadline, tls.recv, length - len(data))
        if not part:
            raise FixtureFailure("bodyTruncated")
        data.extend(part)
    # In this fixture profile the server must end the TLS stream after its one response.
    if len(data) != length or io(tls, deadline, tls.recv, 1):
        raise FixtureFailure("trailingData")
    remaining(deadline)
    return bytes(data)


def exchange(connected, root_pem, request, deadline):
    """Return fixture bytes; never dial or claim a connection to the official request host."""
    if type(connected) is not socket.socket or connected.family != socket.AF_UNIX or connected.type != socket.SOCK_STREAM:
        raise FixtureFailure("notAnonymousLocalStream")
    try:
        names = connected.getsockname(), connected.getpeername()
    except OSError:
        raise FixtureFailure("notAnonymousLocalStream") from None
    if any(name not in ("", b"") for name in names):
        raise FixtureFailure("notAnonymousLocalStream")
    try:
        encoded = request_bytes(request)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        # Explicit fixture trust only. No default CA paths, proxy, or SSLKEYLOGFILE helper.
        context.load_verify_locations(cadata=root_pem)
        with context.wrap_socket(connected, server_hostname=FIXTURE_HOST, do_handshake_on_connect=False,
                                 suppress_ragged_eofs=False) as tls:
            tls.setblocking(False)
            io(tls, deadline, tls.do_handshake)
            pending = memoryview(encoded)
            while pending:
                n = io(tls, deadline, tls.send, pending)
                if n <= 0:
                    raise FixtureFailure("requestTruncated")
                pending = pending[n:]
            return read_reply(tls, deadline)
    except ssl.SSLCertVerificationError:
        raise FixtureFailure("tlsVerificationRejected") from None
    except (OSError, ValueError):
        raise FixtureFailure("tlsOrIoFailure") from None
