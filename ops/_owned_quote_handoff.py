"""Internal response encoder. No producer, polling, clock, account, or transport."""
import re
from robinhood_quote_pilot import _AcceptedQuote

BASIS = "v1MarketMakerSpreadIncluded"
NONCE = re.compile(r"[0-9a-f]{32}")


def encode(nonce, accepted):
    if type(nonce) is not str or NONCE.fullmatch(nonce) is None:
        raise ValueError("Invalid owned quote nonce.")
    tail = ""
    tag = "N"
    if accepted is not None:
        if type(accepted) is not _AcceptedQuote or accepted.price_basis != BASIS:
            raise ValueError("Invalid owned quote scope.")
        tag = "P"
        tail = f"|{accepted.body_sha256}|{accepted.bid}|{accepted.ask}"
    payload = f"{tag}|v1|BTC-USD|{BASIS}|{nonce}{tail}\n".encode("ascii")
    if not 1 <= len(payload) <= 505:
        raise ValueError("Owned quote frame too large.")
    return b"EGPQ1" + len(payload).to_bytes(2, "big") + payload
