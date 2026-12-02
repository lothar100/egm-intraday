"""Closed no-network owner fixture, not an application or quote launcher."""
from hashlib import sha256
from pathlib import Path
import os
import sys

ROLE_NONCE = dict(zip(("complete", "none", "superseded", "deadline", "unclean", "structural"),
                      ("01", "02", "03", "04", "05", "06"), strict=True))
if len(sys.argv) != 3 or ROLE_NONCE.get(sys.argv[1], "") * 16 != sys.argv[2] or sys.argv[1] not in ROLE_NONCE:
    raise SystemExit(8)
role, nonce = sys.argv[1:]
root = Path(__file__).resolve(strict=True).parents[2]
sys.path.insert(0, str(root / "ops"))
import robinhood_quote_pilot as pilot
from _owned_quote_handoff import encode

BODY = (b'{"results":[{"symbol":"BTC-USD","price":101.0250,"bid_inclusive_of_sell_spread":101.012345678901234567,'
        b'"sell_spread":0.0125,"ask_inclusive_of_buy_spread":101.0400,"buy_spread":0.0150,'
        b'"timestamp":"2026-01-05T14:30:00.000000123Z"}]}')
if len(BODY) != 230 or sha256(BODY).hexdigest() != "5ee69c0619279d33fb5c6d8c665d02ba76ceba6d8fbbf33257bff929c4338e20":
    raise SystemExit(8)
calls = [0, 0, 0]
parse = pilot.inspect_quote_body


def count_parser(*args):
    calls[2] += 1
    return parse(*args)


def canned_signer(_):
    calls[0] += 1
    return b"x" * 64


def canned_exchange(request, _):
    calls[1] += 1
    if request.method != "GET" or request.body is not None:
        raise RuntimeError("Unexpected fixture request.")
    return pilot.QuoteReply(503 if role == "none" else 200, pilot.URL, False, "application/json", None, BODY)


pilot.inspect_quote_body = count_parser
ticks = iter((0, 3, 7))
audit, accepted = pilot._owned_attempt(
    b"rh-api-00000000-0000-4000-8000-000000000000",
    signer=canned_signer, exchange=canned_exchange, wall_ns=lambda: 1767623400 * 10**9,
    tick_ns=lambda: next(ticks), retain_accepted=True)
if role == "none":
    if calls != [1, 1, 0] or accepted is not None or audit["reason"] != "httpNot200":
        raise SystemExit(8)
elif calls != [1, 1, 1] or accepted is None or audit["reason"] != "diagnosticsOnly":
    raise SystemExit(8)
frame = encode(nonce, accepted)


def write(raw):
    if os.write(1, raw) != len(raw):
        raise SystemExit(8)


def barrier(token):
    if os.read(0, 1) != token:
        os._exit(8)


if role == "complete":
    write(frame[:3])
    barrier(b"A")
    write(frame[3:])
    barrier(b"B")
    os.close(1)
    barrier(b"C")
    os.close(2)
    barrier(b"D")
    os._exit(0)
write(frame + (b"X" if role == "structural" else b""))
raise SystemExit(7 if role == "unclean" else 0)
