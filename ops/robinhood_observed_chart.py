"""Pure adapter for an independently enrolled fictional price-observation cohort.

Not a launcher, poller, signer, receipt authority or provider status adapter.
Caller admits each exact fixture byte image and the authored elapsed schedule.
"""
from hashlib import sha256
import json
import re

from inspect_robinhood_quote_fixture import inspect

PROFILE = "robinhoodCryptoFixtureShape"
BASES = {"v1": "v1MarketMakerSpreadIncluded", "v2": "v2PartnerExchangeBeforeFees"}
ROW_LIMIT = 96
WIRE_LIMIT = 32_768
TIME_LIMIT_MS = 1_000_000
EPOCH = re.compile(r"[a-z][a-z0-9]{0,23}")


def digest(raw):
    return sha256(raw).hexdigest()


def wire(value):
    return (json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def normalize(version, symbol, epoch, end_ms, attempts):
    """Build one canonical test-only frame; no partial publication."""
    if (type(version) is not str or version not in BASES or type(symbol) is not str or symbol != "BTC-USD" or
            type(epoch) is not str or not EPOCH.fullmatch(epoch) or type(end_ms) is not int or
            not 1 <= end_ms <= TIME_LIMIT_MS or type(attempts) is not tuple or not 1 <= len(attempts) <= ROW_LIMIT):
        raise ValueError("Unsupported fictional observation cohort.")
    last = -1
    rows = []
    for slot, item in enumerate(attempts, 1):
        if type(item) is not tuple or len(item) != 3:
            raise ValueError("Invalid fictional attempt shape.")
        elapsed, raw, raw_pin = item
        if type(elapsed) is not int or not last < elapsed < end_ms:
            raise ValueError("Invalid fictional attempt order.")
        last = elapsed
        price = None
        if raw is None:
            if raw_pin is not None:
                raise ValueError("No sample cannot carry a body pin.")
        else:
            if type(raw) is not bytes or type(raw_pin) is not str or digest(raw) != raw_pin:
                raise ValueError("Unbound fictional quote bytes.")
            # Single existing provider-shape decoder. The full exact old-form output
            # has its own hash; the C# observer consumes only this normalized role.
            known = inspect(raw)
            if (known["apiVersion"], known["symbol"], known["priceBasis"]) != (version, symbol, BASES[version]):
                raise ValueError("Foreign fictional quote scope.")
            price = dict(rawSha256=raw_pin, inspectionSha256=digest(wire(known)),
                         bid=known["bid"], ask=known["ask"], unverifiedTimestamp=known["providerTimestampRaw"])
        rows.append(dict(slot=slot, elapsedMs=elapsed, price=price))
    payload = wire(dict(schemaVersion=1, profile=PROFILE, version=version, symbol=symbol, epoch=epoch,
                        priceBasis=BASES[version], terminalMs=end_ms, attempts=rows))
    if len(payload) > WIRE_LIMIT:
        raise ValueError("Fictional observation envelope exceeds its cap.")
    return payload
