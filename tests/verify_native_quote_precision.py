#!/usr/bin/env python3
"""Exercise the actual native quote, paper, and buffered/streamed replay entrypoints."""
from decimal import Decimal
import hashlib
import json
import random
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NATIVE = Path(sys.argv[1]).resolve()
OUTPUT = Path(sys.argv[2])
ORIGINAL_REPORT = "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755"
TS = b"nativeQuoteTimestampPrecisionV1:"
PRICE = b"nativeQuotePricePrecisionV1:"
AGE = ("--max-quote-age-ms", "250")
START = "2026-01-05T14:30:00."
UTC = "Z"
MAX = (1 << 96) - 1


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def json_line(payload):
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode() + b"\n"


def row(seq=1, event="0000000", receive="0000000", bid="100.01", ask="100.03", kind="snapshot"):
    return (f'{{"schemaVersion":1,"source":"synthetic","instrument":"DEMO","sequence":{seq},"kind":"{kind}",'
            f'"eventAtUtc":"{START}{event}","receivedAtUtc":"{START}{receive}","bid":{bid},'
            f'"ask":{ask},"marketStatus":"open"}}\n').encode()


def ordinary(seq=1, event="0000000", receive="0000000", **kw):
    return row(seq, event+UTC, receive+UTC, **kw)


def call(*args):
    return subprocess.run(["dotnet", NATIVE, *args], capture_output=True, check=False, timeout=12)


def result(p, *, status=0, reason=None, field=None, line=None):
    assert p.returncode == status, p
    if status == 0:
        assert not p.stderr, p
    if reason is not None:
        assert reason in p.stderr, p
    if field is not None:
        assert b"$." + field.encode() in p.stderr, p
    if line is not None:
        assert f"at line {line}:".encode() in p.stderr, p
    return p.stdout


def objects(data):
    return [json.loads(v, parse_float=Decimal) for v in data.splitlines()]


def frame_body(p):
    wire = p.stdout
    output = []
    while wire:
        length, = struct.unpack(">I", wire[:4])
        assert 0 < length <= 2048 and len(wire) >= length + 4
        output.append((wire[:length+4], json.loads(wire[4:4+length])))
        wire = wire[length+4:]
    return output


def mathematical_value(token):
    # Huge exponent encodings of mathematical zero need no Decimal exponent.
    mantissa = token.lower().split("e")[0]
    return Decimal(0) if all(c in "-.0" for c in mantissa) else Decimal(token)


def representable(token):
    # Independent Python Decimal parser, then rational coefficient+scale
    # arithmetic. No comparison with a rounded .NET string or lexical length.
    number = mathematical_value(token)
    sign, coeff, power = number.as_tuple()
    coeff = list(coeff)
    if not any(coeff):
        return True
    while coeff[-1] == 0:
        coeff.pop()
        power += 1
    if power < -28 or len(coeff) + max(0, power) > 29:
        return False
    coefficient = int("".join(str(x) for x in coeff))
    return coefficient * 10**max(0, power) <= MAX


def tests(root):
    original = ROOT/"fixtures/synthetic-quotes.jsonl"
    baseline = result(call(original, *AGE))
    assert len(objects(baseline)) == 23 and sha(baseline) == ORIGINAL_REPORT
    path = root/"wire.jsonl"

    def audit(wire, status=0, reason=None, field=None, line=None):
        path.write_bytes(wire)
        return result(call(path, *AGE), status=status, reason=reason, field=field, line=line)

    same = audit(row(1, "0000001000000000+00:00", "0000001000000000Z"))
    exact = audit(ordinary(1, "0000001", "0000001"))
    assert same == exact and objects(exact)[0]["result"] == "ready"
    zero_alias = audit(row(1, r"\u0030000000000000000Z", "0000000000000000+00:00"))
    assert zero_alias == audit(ordinary())

    # Native representation failure is different from a genuine future or stale value.
    for name, raw, field in (
        ("plus-one-ns future", ordinary(event="000000101", receive="000000100"), "eventAtUtc"),
        ("plus-one-ns stale", ordinary(event="000000000", receive="250000001"), "receivedAtUtc"),
        ("nonzero source precision after many padded zeros", ordinary(event="0000001000000001"), "eventAtUtc"),
        ("nonzero receipt precision after many padded zeros", ordinary(receive="0000001000000001"), "receivedAtUtc"),
        ("escaped source tail", row(event=r"0000001\u0031Z", receive="0000001Z"), "eventAtUtc"),
        ("escaped receive tail and UTC offset", row(event="0000001Z", receive=r"0000001\u0030\u0031+00:00"), "receivedAtUtc"),
    ):
        assert not audit(raw,status=1,reason=TS,field=field,line=1), name
    for raw in (
        row(event="00000000000000000Z", receive="0000000Z"),  # parser's pre-existing 16-digit ceiling
        row(event="0000000-00:00", receive="0000000Z"),
        row(event=r"0000000\ud800Z", receive="0000000Z"),
        ordinary().replace(b'"eventAtUtc":', b'"eventAtUtc":null,"eventAtUtc":'),
        ordinary().replace(b'"bid":100.01', b'"bid":"100.01"'),
        ordinary().replace(b'"bid":100.01', b'"bid":100.01,"bid":100.01'),
        ordinary().replace(b'"schemaVersion":1', b'"unknown":0,"schemaVersion":1'),
    ):
        assert not audit(raw,status=1,line=1)

    grid = (ordinary(1, "0000000", "2499999") + ordinary(2, "0000000", "2500000") +
            ordinary(3, "0000000", "2500001") + ordinary(4, "2500003", "2500002") +
            ordinary(5, "2500002", "2500003", bid="100.04", ask="100.03"))
    grid_report = objects(audit(grid))
    assert [x["result"] for x in grid_report] == ["ready", "ready", "staleQuote", "futureQuote", "invalidPrices"]
    assert [x["line"] for x in grid_report] == [1,2,3,4,5]
    assert audit(ordinary(event="0000001", receive="0000001") + ordinary(2, "0000001", "0000000"),
                 status=1,reason=b"receivedAtUtc regressed",line=2) == exact

    # The exact values on the grid retain physical same-receipt ordering, semantic
    # repeat, a genuine conflict latch, and later higher Ready snapshot recovery.
    known_gate = (
        ordinary(1,"0000001","0000003") +
        row(1,"0000001000000000+00:00","0000003Z",bid="100010e-3",ask="1.0003e+2") +
        ordinary(1,"0000002","0000003") +
        ordinary(2,"0000003","0000004",kind="update") +
        ordinary(3,"0000004","0000005") +
        ordinary(4,"0000005","0000006",kind="update")
    )
    gate = objects(audit(known_gate))
    assert [v["result"] for v in gate] == [
        "ready", "duplicate", "sequenceConflict", "snapshotRequired", "ready", "ready"]
    assert [v["quote"]["receivedAtUtc"] for v in gate[:3]] == ["2026-01-05T14:30:00.0000003Z"]*3
    old_alias = ordinary(1,"0000001","0000003") + ordinary(1,"000000101","000000400") + ordinary(2,"0000005","0000006",kind="update")
    assert audit(old_alias,status=1,reason=TS,field="eventAtUtc",line=2) == audit(ordinary(1,"0000001","0000003"))
    assert not audit(ordinary(1,"000000001","000000003") + ordinary(2,"000000001","000000002"),
                     status=1,reason=TS,field="eventAtUtc",line=1)
    assert audit(ordinary(1,"0000000","0000001") + ordinary(2,"0000000","000000099"),
                 status=1,reason=TS,field="receivedAtUtc",line=2) == audit(ordinary(1,"0000000","0000001"))

    # Verify both field/side directions using an independent mathematical oracle,
    # not a table inferred from the candidate parser or floating-point format.
    max_text = str(MAX)
    samples = (
        "0", "-0", "0.00000000000000000000000000000000", "-0e+123456789", "-0e-123456789",
        "0e+9999999999999999999999999999999", "0e-9999999999999999999999999999999",
        "1", "-1", "100.0", "1.0000e+002", "1000e-1", "1e-28", "-1e-28",
        "1e-29", "-1e-29", "1000000e-34", "1.0e-00000028", "1e-000000000000000000000000000029",
        "1e+1000", "-1e+1000", "1e-1000", "-1e-1000",
        "100.00000000000000000000000000001", "99.99999999999999999999999999999",
        "1.0000000000000000000000000001", "1.00000000000000000000000000001",
        "10.00000000000000000000000000001", "1.0000000000000000000000000000000000000000000000",
        max_text, "-" + max_text, max_text + ".0", max_text + ".1", "-" + max_text + ".1",
        str(MAX+1), "-" + str(MAX+1), max_text + "0e-1", max_text[0]+"."+max_text[1:]+"e+28",
        max_text + "e-28", max_text + "e-29", max_text[:-1]+"."+max_text[-1],
        max_text[:-1]+".6", "-" + max_text[:-1]+".6", str(MAX+1)+"e-28", "-" + str(MAX+1)+"e-28",
    )
    accepted = 0
    declined = 0
    for token in samples:
        can = representable(token)
        for field in ("bid", "ask"):
            price = {"bid": "1.0", "ask": max_text}
            price[field] = token
            raw = ordinary(**price)
            if can:
                decoded, = objects(audit(raw))
                assert decoded["quote"][field] == mathematical_value(token), (field, token, decoded)
                accepted += 1
            else:
                assert not audit(raw,status=1,reason=PRICE,field=field,line=1), (field, token)
                declined += 1
    assert accepted and declined
    # Generate both signs and the whole 0..28 scale range from native
    # coefficient bounds, then move zeros between mantissa and exponent.
    fixed = random.Random(52017)
    exact_forms = []
    for i in range(128):
        coefficient = fixed.randrange(1, MAX)
        scale = fixed.randrange(29)
        padding = fixed.randrange(0, 8)
        exact_forms.append(("-" if i % 2 else "") + f"{coefficient}"+"0"*padding+f"e-{scale+padding:04}")
    assert all(representable(x) for x in exact_forms)
    batched = objects(audit(b"".join(ordinary(i+1,bid=x,ask="100.03") for i,x in enumerate(exact_forms))))
    assert [q["quote"]["bid"] for q in batched] == [mathematical_value(x) for x in exact_forms]
    assert not audit(ordinary(bid="100.00000000000000000000000000001", ask="100.00"),
                     status=1,reason=PRICE,field="bid",line=1)
    scale = (
        audit(ordinary(bid="100.0000", ask="100.0300")),
        audit(ordinary(bid="-0.00", ask="1.0")),
        audit(ordinary(bid="0.0", ask="1e-28")),
    )
    # The default historical System.Text.Json writer keeps scale; it prints a
    # precision-28 decimal in fixed form and does not preserve a sign on zero.
    assert b'"bid":100.0000,"ask":100.0300' in scale[0]
    assert b'"bid":0.00,"ask":1.0' in scale[1]
    assert b'"bid":0.0,"ask":0.0000000000000000000000000001' in scale[2]

    # Compare genuine native action/gate outcomes, using full sealed references
    # in each variant (different raw quote bytes are different scenarios).
    prefix = ordinary(1,"0000000","0500000")
    actions = [
        dict(line=1,type="submit",id="intent",orderId="order",side="buy",units=1),
        dict(line=2,type="fill",id="actual-fill",orderId="order",units=1),
    ]
    choices = (
        ("exact-edge", ordinary(2,"100000000","350000000",kind="update"), None),
        ("true-stale", ordinary(2,"100000000","350000100",kind="update"), None),
        ("subtick-stale", ordinary(2,"100000000","350000001",kind="update"), TS),
        ("subtick-source", ordinary(2,"350000101","3500001",kind="update"), TS),
        ("rounded-crossed", ordinary(2,"1000000","3500000",bid="100.00000000000000000000000000001",
                                    ask="100.00",kind="update"), PRICE),
    )
    reports = []
    exact_completed_ledger = None
    prefix_audit = audit(prefix)
    for name, second, unavailable in choices:
        quotes, scenario, policy, checkpoint = (root / (name+s) for s in (".jsonl",".scenario",".policy",".checkpoint"))
        wire = prefix + second
        if unavailable:
            # A third valid quote must not reach the gate after the malformed row.
            wire += ordinary(3,"4000000","4500000")
        quotes.write_bytes(wire)
        qpin = sha(wire)
        sbytes = json_line(dict(schemaVersion=1,quoteSha256=qpin,actions=actions))
        scenario.write_bytes(sbytes)
        policy.write_bytes(json_line(dict(schemaVersion=1,quoteSha256=qpin,scenarioSha256=sha(sbytes),maxPotentialUnits=2)))
        base = (quotes,"--scenario",scenario,"--policy",policy)
        paper = call("paper",quotes,"--scenario",scenario,*AGE)
        buffered = call("risk-rehearsal",*base,*AGE)
        native = call("snapshot-pipe",*base,*AGE)
        parsed = frame_body(native)
        revisions = [fr["snapshot"]["revision"] for raw,fr in parsed]
        if not unavailable:
            printed = objects(result(paper))
            assert len(printed) == 3 and printed[-1]["kind"] == "complete"
            assert native.returncode == 0 and b"completed at revision 3" in native.stderr
            assert revisions == [0,1,2,3]
            assert parsed[-1][1]["snapshot"]["state"]["complete"]
            assert buffered.returncode == 0 and buffered.stdout and not buffered.stderr
            if name == "exact-edge":
                assert printed[1]["fill"]["units"] == 1 and printed[-1]["position"] == 1
                assert printed[-1]["fillCount"] == 1 and printed[-1]["workingOrderId"] is None
                exact_completed_ledger = list(map(json.loads, paper.stdout.splitlines()))
            else:
                assert printed[1]["outcome"] == "rejected" and printed[1]["reason"] == "quoteNotReady"
                assert printed[1]["quoteResult"] == "staleQuote" and printed[-1]["fillCount"] == 0
                assert printed[-1]["workingOrderId"] == "order" and printed[-1]["position"] == 0
        else:
            # Lazy quote/paper/run watchers may have already seen the correctly
            # validated prefix, but cannot publish the invalid action or success.
            assert result(call(quotes,*AGE),status=1,reason=unavailable,line=2) == prefix_audit
            first_action, = objects(result(paper,status=1,reason=unavailable,line=2))
            assert first_action["kind"] == "action" and first_action["id"] == "intent"
            assert first_action["outcome"] == "accepted" and first_action["position"] == 0
            assert first_action["order"]["outstanding"] == 1
            assert not result(buffered,status=1,reason=unavailable)
            assert revisions == [0,1] and native.returncode == 1
            assert b"faulted after revision 1" in native.stderr and unavailable in native.stderr
            assert b" completed " not in native.stderr and b"risk SHA-256 " not in native.stderr
            for mode in ("recorded-quote-receipt","recorded-quote-clock"):
                assert not result(call(mode,quotes,*AGE),status=1,reason=unavailable)
            if name == "subtick-stale":
                assert exact_completed_ledger
                old = [*exact_completed_ledger[:2], exact_completed_ledger[-1] | dict(quoteSha256=qpin, quoteCount=3)]
                untrusted = root / "looks-complete-legacy-rounded-ledger.jsonl"
                untrusted.write_bytes(b"".join(json_line(x) for x in old))
                verifier = call("verify-ledger",quotes,"--scenario",scenario,"--ledger",untrusted,*AGE)
                assert not result(verifier,status=1,reason=unavailable)
            saved = call("engine-checkpoint",*base,"--after-actions","1",*AGE)
            checkpoint.write_bytes(result(saved))  # Historical prefix is honest.
            inspect = call("engine-inspect-checkpoint",*base,"--checkpoint",checkpoint,*AGE)
            reviewed = json.loads(result(inspect))
            assert reviewed["status"] == "checkpointNotCurrent" and not reviewed["terminalStateVerified"]
            assert reviewed["checkpoint"] == parsed[1][1]
            resumed = call("snapshot-resume-pipe",*base,"--checkpoint",checkpoint,
                           "--restart-epoch","precision-fixture-rebound",*AGE)
            replay_frame, = frame_body(resumed)
            assert resumed.returncode == 1 and b"faulted after revision 1" in resumed.stderr
            assert unavailable in resumed.stderr and b"risk SHA-256" not in resumed.stderr
            assert replay_frame[1]["snapshot"]["revision"] == 1
            assert replay_frame[1]["snapshot"]["epoch"] == "precision-fixture-rebound"
            assert replay_frame[1]["snapshot"]["state"] == parsed[1][1]["snapshot"]["state"]
        final = parsed[-1][1]["snapshot"]["state"]
        reports.append(dict(case=name,revisions=revisions,complete=final["complete"],held=final["heldUnits"],
                            reserved=final["contingentBuyUnits"],workingOrder=final["workingOrderId"]))

    OUTPUT.write_bytes(json_line(dict(schemaVersion=1, kind="syntheticNativeQuotePrecisionEvidence",
        legacyExactReportSha256=ORIGINAL_REPORT, exactClockGate=[v["result"] for v in grid_report],
        exactSequenceGate=[v["result"] for v in gate], priceChecks=dict(accepted=accepted, refused=declined, exactCoefficientForms=len(exact_forms)),
        paper=reports)))


if __name__ == "__main__":
    with TemporaryDirectory(prefix="native-quote-precision-",dir=OUTPUT.resolve().parent) as folder:
        tests(Path(folder))
    print("PASS: lossless native quote clocks/prices, exact old gate, no simulated action/fill or terminal on invalid wire.")
