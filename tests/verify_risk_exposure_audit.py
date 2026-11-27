"""Verify the standalone exposure audit against a separately executed canonical risk replay."""
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import sys

from verify_paper import decode, digest, fill, require, submit, request_cancel
from verify_risk_rehearsal import POLICY, QUOTES, REFERENCE_REPORT, SCENARIO

EXPOSURE = ("heldUnits", "contingentBuyUnits", "potentialUnits")


def verify(dll, report_dir):
    def run(mode, *args, zone="UTC", cwd=None):
        return subprocess.run(["dotnet", dll, mode, *args], cwd=cwd, capture_output=True, timeout=10,
                              env=dict(os.environ, TZ=zone))

    def good(result):
        require(result.returncode == 0 and not result.stderr, result.stderr)
        return result.stdout

    def bad(result, code, diagnostic):
        require(result.returncode == code and not result.stdout and diagnostic.encode() in result.stderr,
                (result.returncode, result.stdout, result.stderr))

    def args(quotes=QUOTES, scenario=SCENARIO, policy=POLICY, age=250):
        return quotes, "--scenario", scenario, "--policy", policy, "--max-quote-age-ms", str(age)

    def compare(inputs):
        risk = good(run("risk-rehearsal", *inputs))
        actions = decode(risk)
        summary = actions.pop()
        cap = summary["maxPotentialUnits"]
        peak = max(actions, key=lambda row: row["potentialUnits"], default=None)
        ranges = []
        for at_cap, partition in groupby(actions, key=lambda row: row["potentialUnits"] == cap):
            if at_cap:
                indices = [row["index"] for row in partition]
                ranges.append(dict(firstActionIndex=indices[0], lastActionIndex=indices[-1]))
        rejections = [
            dict(actionIndex=row["index"], quoteLine=row["line"], actionId=row["id"], orderId=row["orderId"],
                 requestedUnits=row["units"], availableUnits=cap - (actions[i-1]["potentialUnits"] if i else 0))
            for i, row in enumerate(actions)
            if (row["outcome"], row["reason"]) == ("rejected", "potentialUnitCap")
        ]
        expected = dict(schemaVersion=1, kind="riskExposureAudit", syntheticOnly=True,
                        status="endedNotCurrent", current=False, readOnly=True, riskReportSha256=digest(risk),
                        **{key: summary[key] for key in ("quoteSha256", "scenarioSha256", "maxQuoteAgeMs",
                                                          "maxPotentialUnits", "actionCount")},
                        peak=None if peak is None else dict(actionIndex=peak["index"], quoteLine=peak["line"],
                                                           **{key: peak[key] for key in EXPOSURE}),
                        atCapActionRanges=ranges, capRejections=rejections,
                        terminal={key: summary[key] for key in (*EXPOSURE, "workingOrderId")})
        audit = good(run("risk-exposure-audit", *inputs))
        require(decode(audit) == [expected], "Audit differs from independent risk-row fold")
        return audit, expected, actions

    raw, base, _ = compare(args())
    require(raw == good(run("risk-exposure-audit", *args(), zone="America/New_York")), "Timezone changed bytes")
    require(base["riskReportSha256"] == REFERENCE_REPORT, "Frozen risk report bytes changed")
    require(base["peak"] == dict(actionIndex=2, quoteLine=2, heldUnits=0, contingentBuyUnits=4, potentialUnits=4)
            and [(r["firstActionIndex"], r["lastActionIndex"]) for r in base["atCapActionRanges"]] == [(2, 5), (8, 10)]
            and [(r["actionIndex"], r["requestedUnits"], r["availableUnits"])
                 for r in base["capRejections"]] == [(1, 5, 4), (7, 2, 1)]
            and base["terminal"] == dict(heldUnits=0, contingentBuyUnits=0, potentialUnits=0, workingOrderId=None),
            "Incorrect frozen risk exposure audit")

    with TemporaryDirectory() as folder:
        root = Path(folder)
        scenario = root / "scenario.json"
        policy = root / "policy.json"
        quotes = root / "quotes.jsonl"

        def fixture(actions, cap=4, tape=QUOTES, age=250):
            quote_hash = digest(tape.read_bytes())
            scenario.write_text(json.dumps(dict(schemaVersion=1, quoteSha256=quote_hash, actions=actions)))
            policy.write_text(json.dumps(dict(schemaVersion=1, quoteSha256=quote_hash,
                                              scenarioSha256=digest(scenario.read_bytes()), maxPotentialUnits=cap)))
            return args(tape, scenario, policy, age)

        document = compare(fixture([]))[1]
        require(document["peak"] is None and not document["atCapActionRanges"] and not document["capRejections"],
                "Empty run invented a peak or range")
        rejected = [submit(2, "big", "X", 5), submit(3, "big", "X", 5),
                    submit(4, "stale", "Y", 8), fill(8, "missing", "Z", 1)]
        _, document, rows = compare(fixture(rejected))
        require([row["reason"] for row in rows] == ["potentialUnitCap", "duplicateId", "quoteNotReady",
                                                     "unknownOrder"] and document["peak"]["actionIndex"] == 1
                and document["peak"]["potentialUnits"] == 0 and len(document["capRejections"]) == 1,
                "All-rejected run must retain first zero peak and exclude nongenuine cap refusals")

        at_cap = [submit(2, "new", "B", 5), fill(3, "partial", "B", 2), request_cancel(4, "cancel", "B"),
                  submit(4, "other", "W", 8), request_cancel(7, "cancel", "B")]
        _, document, rows = compare(fixture(at_cap, cap=5, age=251))
        require(document["maxQuoteAgeMs"] == 251 and rows[-2]["outcome"] == "rejected"
                and rows[-1]["outcome"] == "duplicate" and not document["capRejections"]
                and document["atCapActionRanges"] == [dict(firstActionIndex=1, lastActionIndex=5)]
                and document["terminal"] == dict(heldUnits=2, contingentBuyUnits=3, potentialUnits=5, workingOrderId="B"),
                "Terminal at-cap run must count no synthetic tail row and retain live-in-replay reservation")

        sell = [submit(2, "open", "B", 2), fill(3, "entry", "B", 2), submit(7, "sell", "S", 1, "sell")]
        document = compare(fixture(sell))[1]
        require(not document["atCapActionRanges"] and document["terminal"] ==
                dict(heldUnits=2, contingentBuyUnits=0, potentialUnits=2, workingOrderId="S"),
                "Open sell must not reserve buy capacity or disappear")

        tape = QUOTES.read_bytes()
        quotes.write_bytes(tape + b'{invalid\n')
        malformed = fixture(at_cap, cap=5, tape=quotes)
        bad(run("risk-exposure-audit", *malformed), 1, f"Risk exposure audit failed at quote line {len(tape.splitlines())+1}")
        quotes.write_bytes(tape)
        bad(run("risk-exposure-audit", *malformed), 1, "quoteSha256 mismatch")
        inputs = fixture(sell)
        scenario.write_bytes(scenario.read_bytes() + b" ")
        bad(run("risk-exposure-audit", *inputs), 1, "policyScenarioHash mismatch")
        bad(run("risk-exposure-audit", *args(age=0)), 2, "Usage: Egm.Replay risk-exposure-audit")
        bad(run("risk-exposure-audit", QUOTES, "--scenario", SCENARIO), 2, "Usage: Egm.Replay risk-exposure-audit")
        (root / "risk-exposure-audit").write_bytes(tape)
        require(good(run("risk-exposure-audit", "--max-quote-age-ms", "250", cwd=root)) ==
                good(run(QUOTES, "--max-quote-age-ms", "250")), "Legacy three-argument quote filename no longer works")

    (report_dir / "risk-exposure-audit.json").write_bytes(raw)
    print(f"PASS: historical risk exposure audit, reference SHA-256 {digest(raw)}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]))
