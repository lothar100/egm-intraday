"""Exercise the documented-shape decoder and its disabled scope using invented quotes only."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/inspect_robinhood_quote_fixture.py"
FIXTURES = {v: ROOT / "fixtures" / f"synthetic-robinhood-crypto-quote-{v}.json" for v in ("v1", "v2")}
HASHES = {"v1": "17cada593edaf481ee0bd276f47f5696d1a60ab383f0f4208f02c7065154bc22",
          "v2": "cb72ffde7fec319cc36ddd6a99d3804df81a5561ddc6435d801778be354caf98"}


def check(value, detail):
    if not value:
        raise AssertionError(detail)


def sha(data):
    return sha256(data).hexdigest()


def verify(root, evidence=None):
    target = root / "fixture.json"
    def run(path, *, timezone="UTC"):
        return subprocess.run([sys.executable, SCRIPT, path], capture_output=True, timeout=10,
                              env=dict(os.environ, TZ=timezone, LANG="C", ROBINHOOD_API_KEY="unused-fixture-env",
                                       ROBINHOOD_PRIVATE_KEY="unused-fixture-env"))

    def run_bytes(data):
        target.write_bytes(data)
        return run(target)

    def run_json(doc):
        return run_bytes(json.dumps(doc).encode())

    def success(p):
        check(p.returncode == 0 and p.stderr == b"" and p.stdout.endswith(b"\n") and p.stdout.count(b"\n") == 1, p)
        return json.loads(p.stdout)

    def bad(p, name):
        check(p.returncode == 1 and not p.stdout and name.lower().encode() in p.stderr.lower(), (name,p))

    data = {}
    for version, path in FIXTURES.items():
        p = run(path)
        out = success(p)
        check(sha(p.stdout) == HASHES[version] and p.stdout == run(path, timezone="America/New_York").stdout,
              "Fixture report hash or timezone changed")
        check(out["fixtureSha256"] == sha(path.read_bytes()) and out["origin"] == "syntheticFixture" and
              out["apiVersion"] == version and out["requestDescriptor"] ==
              dict(method="GET",path=f"/api/{version}/crypto/marketdata/best_bid_ask/",
                   query=dict(symbol="BTC-USD"),requiredPermission="Read crypto quotes"), "Scope descriptor changed")
        check(out["symbol"] == "BTC-USD" and out["marketStatus"] == "unknown" and
              all(out[k] is None for k in ("sourceEventAtUtc","receivedAtUtc","quoteAgeMs","sourceSequence","strategyResults"))
              and all(out[k] is False for k in ("sizeVerified","tradabilityVerified","replayEligible","orderable",
                                                "networkRequested","signedRequest"))
              and b"unused-fixture-env" not in p.stdout, "Invented qualification or dispatched a request")
        data[version] = out
        if evidence:
            with (evidence / f"robinhood-quote-{version}.json").open("xb") as f:
                f.write(p.stdout)
    v1,v2=data["v1"],data["v2"]
    check(v1["priceBasis"]=="v1MarketMakerSpreadIncluded" and v1["bid"]=="101.012345678901234567"
          and v1["ask"]=="101.0400" and v1["v1DocumentedFields"]==dict(reportedReferencePrice="101.0250",
                    reportedSellSpread="0.0125",reportedBuySpread="0.0150")
          and v1["providerTimestampRaw"]=="2026-01-05T14:30:00.000000123Z" and
          v1["providerTimestampBasis"]=="payloadTimestampSemanticsUnverified", "v1 native quote/timing lost precision")
    check(v2["priceBasis"]=="v2PartnerExchangeBeforeFees" and v2["bid"]=="99.998700"
          and v2["ask"]=="100.000300" and v2["v1DocumentedFields"] is None and
          v2["providerTimestampRaw"] is None and v2["providerTimestampBasis"]=="notInDocumentedV2BestPriceShape",
          "Fat-fingered v2 fee or timing semantics")

    sample1=json.loads(FIXTURES["v1"].read_bytes())
    sample2=json.loads(FIXTURES["v2"].read_bytes())
    for code in (400,401,403,429,500):
        bad(run_json(dict(sample2,responseStatus=code)), "HTTP 200")
    for wrong in (True, "200", 200.0):
        bad(run_json(dict(sample2,responseStatus=wrong)), "HTTP 200")
    for version in ("v3", "v2/crypto/trading/accounts/", None, ["v2"]):
        bad(run_json(dict(sample2,apiVersion=version)), "API version")
    for pair in ("btc-usd","ETH-EUR","BTC-USD&symbol=ETH-USD","BTC-USD\n","BTC-USD,SOL-USD"):
        bad(run_json(dict(sample2,requestedSymbol=pair)), "uppercase USD pair")
    bad(run_json(dict(sample2,origin="capturedLive")), "synthetic fixture")
    bad(run_json(dict(sample2,method="POST")), "synthetic fixture")
    bad(run_json(dict(sample2,endpoint="https://example.invalid/")), "synthetic fixture")
    bad(run_json(dict(sample2,response={"account_number":"not-a-quote"})), "exactly one")
    bad(run_json(dict(sample2,response={"results":[], "next":"https://example.invalid/"})), "exactly one")
    bad(run_json(dict(sample2,response={"results":[sample2["response"]["results"][0]]*2})), "exactly one")
    for field,value,msg in [("symbol","ETH-USD","differs"),("bid","99.0","exact decimal"),
                            ("bid",True,"exact decimal"),("ask",0,"out of range"),("bid",-1,"exact decimal"),
                            ("bid",150,"Crossed"),("timestamp","2026-01-05T14:30:00Z","shape"),
                            ("buying_power","secret-fixture-value","shape"),("market_status","open","shape")]:
        doc=deepcopy(sample2)
        doc["response"]["results"][0][field]=value
        bad(run_json(doc),msg)
    bad(run_json(dict(sample1,apiVersion="v2")),"shape")
    bad(run_json(dict(sample2,apiVersion="v1")),"shape")
    for fixture_time in ("2026-02-30T14:30:00Z","2026-01-05T14:30:00","2026-01-05T14:30:00-00:00",
                         "2026-01-05T14:30:00.0000000001Z","2026-01-05T14:30:60Z",123):
        doc=deepcopy(sample1);doc["response"]["results"][0]["timestamp"]=fixture_time
        bad(run_json(doc),"rejected")
    doc=deepcopy(sample1);row=doc["response"]["results"][0];row["timestamp"]=None
    bad(run_json(doc),"explicit UTC")
    del row["timestamp"]
    result=success(run_json(doc))
    check(result["providerTimestampBasis"]=="missingV1QuoteTimestamp" and
          result["providerTimestampRaw"] is None and result["receivedAtUtc"] is None and
          not result["replayEligible"],"No timestamp silently substituted")
    doc=deepcopy(sample2);row=doc["response"]["results"][0];row["ask"]=row["bid"]
    check(success(run_json(doc))["locked"], "Same-price quote")
    raw=FIXTURES["v2"].read_bytes()
    bad(run_bytes(raw.replace(b'"bid": 99.998700', b'"bid": 1e-3')), "exact decimal")
    bad(run_bytes(raw.replace(b'"bid": 99.998700', b'"bid": NaN')), "nonfinite")
    bad(run_bytes(raw.replace(b'"bid": 99.998700', b'"bid": 99.998700, "bid": 1')), "Duplicate JSON field")
    bad(run_bytes(raw.replace(b'"bid": 99.998700', b'"bid": 0.1234567891234567891')), "exact decimal")
    check(success(run_bytes(raw.ljust(16_384)))["fixtureSha256"]==sha(raw.ljust(16_384)), "Exact byte cap")
    bad(run_bytes(raw.ljust(16_385)), "byte count")
    pure = runpy.run_path(str(SCRIPT))
    for func, args in [("inspect", (raw.ljust(16_385),)),
                       ("describe_quote_request", ("v2/../../accounts", "BTC-USD")),
                       ("describe_quote_request", ("v2", "BTC-USD&account_number=x"))]:
        try:
            pure[func](*args)
        except ValueError:
            continue
        raise AssertionError("Direct helper accepted out-of-scope input")
    bad(run_bytes(b"["*1200+b"]"*1200), "rejected")
    fifo=root/"pipe"; os.mkfifo(fifo);bad(run(fifo),"regular local")
    link=root/"link";link.symlink_to(FIXTURES["v2"]);bad(run(link),"regular local")
    print("PASS: scoped Robinhood quote fixtures, exact numeric and timestamp provenance, no readiness or transport")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        verify(Path(folder), Path(sys.argv[1]) if len(sys.argv)>1 else None)
