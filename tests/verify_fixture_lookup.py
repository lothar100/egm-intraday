"""Exercise exact frozen request lookup and the actual reused probability-receipt validator."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from verify_recorded_forecast import sha
from verify_recorded_preflight import expect, run

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
CATALOG = FIXTURES / "synthetic-probability-fixture-catalog-v1.json"
OMITTED = FIXTURES / "synthetic-probability-fixture-catalog-no-future-v1.json"
QUERY = FIXTURES / "synthetic-probability-fixture-queries-v1.json"
LEGACY = FIXTURES / "synthetic-probability-receipts-v1.json"
MODE = "synthetic-probability-fixture-lookup"
LEGACY_MODE = "probability-receipt-rehearsal"
LOOKUP_PIN = "6a5aeb1ede1799d0686ab3723c2afd3848199efa31531759731175cf7d956b7b"
LEGACY_PIN = "1960947e816e2ad8fe3db731d7da72405de44a74eb0c43f4e576c75b27df52fc"
CATALOG_PINS = [
    "38d5d17f1e4e3bee3a678792b8c3936db9ef9b838175b78447aea11acb257dc9",
    "34126f9fd9c62dc7d73c53a303fec6c2438ea0f700e294a8087f3323e41e9355",
]
FIELDS = (
    "fixtureRoute", "modelRevision", "modelArtifact", "promptVersion", "outputSchema", "inferenceOptionsSha256",
    "runIdentity", "strategyRevision", "strategyBuildSha256", "inputSha256", "task", "basis", "horizonOrigin",
    "instrument", "side", "horizonTicks", "requestId", "sourceAvailableTick", "requestTick", "deadlineTick",
)
DOMAIN = b"egm:frozen-probability-request:v1\0"


def render(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def digest(key):
    return sha(DOMAIN + render({field:key[field] for field in FIELDS}))


def read(path):
    return json.loads(path.read_bytes())


def no_visible(row, reason):
    v = row["validation"]
    assert row["visibleFixtureHit"] is False
    assert v["evidenceStatus"] == "abstain" and v["abstainReason"] == reason and v["distributionState"] == "not-observed"
    assert all(v[k] is None for k in ("observerReceivedTick", "latencyTicks", "sourceAgeTicks", "observedPayloadSha256", "evidencePpm"))


def verify(dll, evidence):
    assert [sha(p.read_bytes()) for p in (CATALOG, OMITTED)] == CATALOG_PINS
    catalog, absent = read(CATALOG), read(OMITTED)
    assert dict(catalog,entries=[entry for entry in catalog["entries"] if entry["key"]["requestId"]!="future-hidden"]) == absent
    legacy_raw = expect(run(dll, LEGACY_MODE, LEGACY), 0)
    assert sha(legacy_raw) == LEGACY_PIN
    old = read(LEGACY)
    oracle = {r["requestId"]:r for r in json.loads(legacy_raw)["cases"]}
    raw = expect(run(dll, MODE, CATALOG, QUERY), 0)
    assert sha(raw) == LOOKUP_PIN
    report = json.loads(raw)
    assert set(report)=={"schemaVersion","kind","syntheticOnly","identityProtocol","providerCallsMade",
                         "inferencePerformed","tradingAuthority","calibrationMeasured","rows"}
    assert (report["kind"],report["schemaVersion"],report["identityProtocol"]) == (
        "frozenSyntheticProbabilityFixtureLookup",1,"egm:frozen-probability-request:v1")
    assert report["syntheticOnly"] and report["providerCallsMade"] == 0
    assert not any(report[k] for k in ("inferencePerformed", "tradingAuthority","calibrationMeasured"))
    assert not any(pin.encode() in raw for pin in CATALOG_PINS) and b"rawPayload" not in raw
    samples = read(QUERY)["queries"]
    for row,q in zip(report["rows"],samples,strict=True):
        assert set(row)=={"queryId","requestKeySha256","visibleFixtureHit","validation"}
        assert row["queryId"]==q["queryId"] and row["requestKeySha256"]==digest(q["key"])
        v=row["validation"]
        assert (v["requestId"],v["sourceAvailableTick"],v["requestTick"],v["deadlineTick"],v["asOfTick"])==(
            q["key"]["requestId"],q["key"]["sourceAvailableTick"],q["key"]["requestTick"],q["key"]["deadlineTick"],q["asOfTick"])
    rows={r["queryId"]:r for r in report["rows"]}
    equal_old = {"eligible":"valid-edge","late-exact":"late-at","malformed-hit":"malformed",
                 "bad-sum-hit":"bad-sum","future-hidden":"future-hidden","attached-no-capture":"missing"}
    for name,original in equal_old.items():
        assert rows[name]["validation"] == oracle[original]
    assert rows["eligible"]["visibleFixtureHit"] is True
    assert rows["eligible"]["validation"]["evidencePpm"]==dict(targetFirst=600000,stopFirst=300000,timeout=100000)
    for name,reason in [("late-exact","lateReceipt"),("malformed-hit","invalidPayload"),("bad-sum-hit","invalidDistribution"),
                         ("vault-visible-late","lateReceipt"),("vault-still-late","lateReceipt")]:
        r=rows[name]
        assert r["visibleFixtureHit"] and r["validation"]["evidencePpm"] is None and r["validation"]["abstainReason"] == reason
    no_visible(rows["future-hidden"],"notObservedAtAsOf")
    no_visible(rows["attached-no-capture"],"missingAtDeadline")
    key_set={rows[n]["requestKeySha256"] for n in ("future-hidden","vault-visible-late","vault-still-late")}
    assert len(key_set)==1
    for name in ("vault-visible-late","vault-still-late"):
        v=rows[name]["validation"]
        assert (v["observerReceivedTick"],v["requestTick"],v["deadlineTick"],v["latencyTicks"],v["sourceAgeTicks"]) == (110,100,110,10,15)
    assert expect(run(dll,MODE,CATALOG,QUERY,env=dict(os.environ,TZ="Pacific/Honolulu")),0)==raw
    (evidence / "frozen-probability-lookup.json").write_bytes(raw)

    with tempfile.TemporaryDirectory() as tmp:
        scratch=Path(tmp)
        qpath=scratch/"query.json"
        catpath=scratch/"catalog.json"
        attached=scratch/"legacy-no-capture.json"
        def write_queries(queries):
            qpath.write_bytes(render(dict(schemaVersion=1,queries=queries)))
        # Byte-identical *whole output* for the same query across future-present and absent catalogs.
        hidden = samples[4]
        write_queries([hidden])
        with_future=expect(run(dll,MODE,CATALOG,qpath),0)
        assert with_future==expect(run(dll,MODE,OMITTED,qpath),0)
        hrow=json.loads(with_future)["rows"][0]
        no_visible(hrow,"notObservedAtAsOf")
        future_packet=next(case for case in old["cases"] if case["requestId"]=="future-hidden")
        assert sha(future_packet["capture"]["rawPayload"].encode()).encode() not in with_future
        attached.write_bytes(render(dict(old,cases=[dict(future_packet,capture=None)])))
        old_absent=json.loads(expect(run(dll,LEGACY_MODE,attached),0))["cases"][0]
        assert hrow["validation"]==old_absent
        # The exact query is allowed to reveal the recorded receipt only after it is actually visible.
        write_queries([samples[5]])
        not_present=json.loads(expect(run(dll,MODE,OMITTED,qpath),0))["rows"][0]
        no_visible(not_present,"missingAtDeadline")
        assert rows["vault-visible-late"]["visibleFixtureHit"] is True

        near=[]
        anchor=samples[0]
        for field in FIELDS:
            q=deepcopy(anchor)
            q["queryId"]="near-"+field
            v=q["key"][field]
            if field.endswith("Sha256"): altered="1"*64 if v!="1"*64 else "2"*64
            elif field=="sourceAvailableTick": altered=v-1
            elif isinstance(v,int): altered=v+1
            else: altered=v+"-changed"
            q["key"][field]=altered
            near.append(q)
        write_queries(near)
        misses=json.loads(expect(run(dll,MODE,CATALOG,qpath),0))["rows"]
        assert len(misses)==len(FIELDS) and len({m["requestKeySha256"] for m in misses})==len(FIELDS)
        for result,q in zip(misses,near,strict=True):
            no_visible(result,"notObservedAtAsOf")
            assert result["requestKeySha256"]==digest(q["key"]) != rows["eligible"]["requestKeySha256"]
            assert result["validation"]["observedPayloadSha256"] is None
        # Key order in JSON is not a default or alias; canonical field order is the type contract.
        write_queries([dict(anchor,key=dict(reversed(list(anchor["key"].items()))))])
        reordered=json.loads(expect(run(dll,MODE,CATALOG,qpath),0))["rows"]
        assert reordered==[rows["eligible"]]

        def deny(queries,marker):
            write_queries(queries)
            expect(run(dll,MODE,CATALOG,qpath),1,marker)
        deny([anchor,anchor],b"duplicate")
        deny([anchor,dict(anchor,queryId="late-invalid",asOfTick=99)],b"fixture clock")
        for field in ("inferenceOptionsSha256","strategyBuildSha256","runIdentity","requestTick"):
            incomplete=deepcopy(anchor)
            del incomplete["key"][field]
            deny([anchor,incomplete],b"failed")
        for tweak in ({"inferenceOptionsSha256":"ABC"}, {"modelRevision":""},{"horizonTicks":0},
                      {"optionAlias":"none"},{"sourceAvailableTick":101},{"deadlineTick":100}):
            deny([dict(anchor,key=dict(anchor["key"],**tweak))],b"failed")
        deny([dict(anchor,queryId=f"q{i}") for i in range(65)],b"inventory")
        qpath.write_bytes(render(dict(schemaVersion=1,queries=[]))+b" "*(128<<10))
        expect(run(dll,MODE,CATALOG,qpath),1,b"fixtureQueryByteLimit")
        qpath.write_bytes(QUERY.read_bytes())
        for altered in (CATALOG.read_bytes()+b"\n",render(dict(catalog,entries=catalog["entries"]+[catalog["entries"][0]])),
                        render(dict(catalog,snapshotSha256="1"*64))):
            catpath.write_bytes(altered)
            expect(run(dll,MODE,catpath,qpath),1,b"independently pinned")
        expect(run(dll,MODE,CATALOG,QUERY,"--sha256",CATALOG_PINS[0]),2,b"Usage:")
        old_name=scratch/MODE
        old_name.write_bytes((FIXTURES/"synthetic-quotes.jsonl").read_bytes())
        r=subprocess.run(["dotnet",str(dll),MODE,"--max-quote-age-ms","250"],cwd=scratch,capture_output=True,timeout=12)
        assert b'"line":1' in expect(r,0)
    print(f"PASS: full request-key lookup; actual validator and future/absent invariance; SHA-256 {sha(raw)}")


if __name__ == "__main__":
    verify(*(Path(arg).resolve(strict=True) for arg in sys.argv[1:]))
