"""Inspect one invented Robinhood Crypto best-price fixture. No signer or transport."""
import argparse
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys


LIMIT = 16_384
V1_BASE = frozenset(("symbol", "price", "bid_inclusive_of_sell_spread", "sell_spread",
                     "ask_inclusive_of_buy_spread", "buy_spread"))
V2 = frozenset(("symbol", "bid", "ask"))
QUOTE_PATHS = {
    "v1": "/api/v1/crypto/marketdata/best_bid_ask/",
    "v2": "/api/v2/crypto/marketdata/best_bid_ask/",
}
PAIR = re.compile(r"[A-Z0-9]{2,12}-USD")
NUMBER = re.compile(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,18})?")
UTC = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.[0-9]{1,9})?(?:Z|\+00:00)")


class NumberToken(str):
    """Raw JSON number text; distinguish it from a quoted string and never use float."""


def require(ok, why):
    if not ok:
        raise ValueError(why)


def load_bytes(path):
    require(stat.S_ISREG(path.lstat().st_mode), "Expected a regular local fixture file.")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Expected a regular local fixture file.")
        raw = stream.read(LIMIT + 1)
    require(0 < len(raw) <= LIMIT, "Invalid fixture byte count.")
    return raw


def unique_pairs(fields):
    obj = dict(fields)
    require(len(obj) == len(fields), "Duplicate JSON field.")
    return obj


def reject_constant(_):
    raise ValueError("Nonfinite JSON number.")


def price(row, name, *, positive):
    raw = row[name]
    require(type(raw) is NumberToken and NUMBER.fullmatch(raw), f"Expected an exact decimal number at {name}.")
    value = Decimal(raw)
    require(value > 0 if positive else value >= 0, f"Price or spread out of range at {name}.")
    return value, str(raw)


def describe_quote_request(version, pair):
    # This is a pure constraint on a manufactured case, not a transport/signature function.
    require(type(version) is str and version in QUOTE_PATHS, "Unsupported best-price fixture API version.")
    require(type(pair) is str and PAIR.fullmatch(pair), "Expected exactly one uppercase USD pair.")
    return dict(method="GET", path=QUOTE_PATHS[version],
                query=dict(symbol=pair), requiredPermission="Read crypto quotes")


def inspect(raw):
    require(type(raw) is bytes and 0 < len(raw) <= LIMIT, "Invalid fixture byte count.")
    root = _parse_json(raw)
    required = {"schemaVersion", "origin", "apiVersion", "requestedSymbol", "responseStatus", "response"}
    require(isinstance(root, dict) and root.keys() == required and type(root["schemaVersion"]) is NumberToken and
            root["schemaVersion"] == "1" and root["origin"] == "syntheticFixture", "Invalid synthetic fixture envelope.")
    version, pair = root["apiVersion"], root["requestedSymbol"]
    request = describe_quote_request(version, pair)
    require(type(root["responseStatus"]) is NumberToken and root["responseStatus"] == "200",
            "No quote: fixture response status is not successful HTTP 200.")
    fields = _quote_fields(root["response"], version, pair)
    return dict(schemaVersion=1, kind="robinhoodCryptoQuoteFixtureDiagnostics", origin="syntheticFixture",
                fixtureSha256=sha256(raw).hexdigest(), apiVersion=version, requestDescriptor=request, symbol=pair,
                **fields, sourceEventAtUtc=None, receivedAtUtc=None, quoteAgeMs=None, sourceSequence=None,
                marketStatus="unknown", sizeVerified=False, tradabilityVerified=False, replayEligible=False,
                orderable=False, strategyResults=None, networkRequested=False, signedRequest=False)


def _parse_json(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs, parse_int=NumberToken,
                      parse_float=NumberToken, parse_constant=reject_constant)


def inspect_quote_body(raw, version, pair):
    """Validate raw response data without claiming synthetic or live delivery."""
    require(type(raw) is bytes and 0 < len(raw) <= LIMIT, "Invalid response byte count.")
    describe_quote_request(version, pair)
    return _quote_fields(_parse_json(raw), version, pair)


def _quote_fields(body, version, pair):
    require(isinstance(body, dict) and body.keys() == {"results"} and isinstance(body["results"], list) and
            len(body["results"]) == 1 and isinstance(body["results"][0], dict),
            "Expected exactly one best-price response row, not an account, order, or paginated payload.")
    row = body["results"][0]
    keys = frozenset(row)
    require(keys in (V1_BASE, V1_BASE | {"timestamp"}) if version == "v1" else keys == V2,
            "Unexpected documented best-price row shape.")
    require(type(row["symbol"]) is str and row["symbol"] == pair, "Result symbol differs from the selected pair.")
    timestamp, extra = None, None
    if version == "v1":
        bid, bid_raw = price(row, "bid_inclusive_of_sell_spread", positive=True)
        ask, ask_raw = price(row, "ask_inclusive_of_buy_spread", positive=True)
        extra = dict(reportedReferencePrice=price(row, "price", positive=True)[1],
                     reportedSellSpread=price(row, "sell_spread", positive=False)[1],
                     reportedBuySpread=price(row, "buy_spread", positive=False)[1])
        timestamp = row.get("timestamp")
        if "timestamp" in row:
            require(type(timestamp) is str and (match := UTC.fullmatch(timestamp)) is not None,
                    "Fixture timestamp is not in the explicit UTC format.")
            datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S")
        time_basis = "missingV1QuoteTimestamp" if timestamp is None else "payloadTimestampSemanticsUnverified"
        quote_basis = "v1MarketMakerSpreadIncluded"
    else:
        bid, bid_raw = price(row, "bid", positive=True)
        ask, ask_raw = price(row, "ask", positive=True)
        time_basis = "notInDocumentedV2BestPriceShape"
        quote_basis = "v2PartnerExchangeBeforeFees"
    require(bid <= ask, "Crossed bid/ask fixture.")
    return dict(priceBasis=quote_basis, bid=bid_raw, ask=ask_raw, locked=bid == ask, v1DocumentedFields=extra,
                providerTimestampRaw=timestamp, providerTimestampBasis=time_basis)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fixture", type=Path)
    args = ap.parse_args()
    try:
        result = inspect(load_bytes(args.fixture))
    except (OSError, ValueError, UnicodeError, RecursionError) as err:
        print(f"Robinhood fixture rejected: {err}", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(result, separators=(",", ":"), ensure_ascii=True))
