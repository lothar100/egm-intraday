"""Exercise capped admission and independently reconstruct exposure from saved CLI output."""
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_paper import decode, digest, fill, require, submit, request_cancel, confirm_cancel

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
QUOTES = FIXTURES / "synthetic-quotes.jsonl"
SCENARIO = FIXTURES / "synthetic-risk-scenario.json"
POLICY = FIXTURES / "synthetic-risk-policy.json"
REFERENCE_REPORT = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025"
ACTION_FIELDS = ("schemaVersion kind index line type id orderId side units quoteResult outcome reason "
                 "originalIndex workingOrderId heldUnits contingentBuyUnits potentialUnits maxPotentialUnits").split()
SUMMARY_FIELDS = ("schemaVersion kind index quoteSha256 scenarioSha256 maxQuoteAgeMs maxPotentialUnits "
                  "actionCount fillCount workingOrderId heldUnits contingentBuyUnits potentialUnits").split()


def fold(rows, actions, pin, age, quotes):
    held = outstanding = fills = 0
    working = side = None
    for index, (row, action) in enumerate(zip(rows[:-1], actions, strict=True), 1):
        require(list(row) == ACTION_FIELDS and row["schemaVersion"] == 1 and row["kind"] == "riskAction"
                and row["index"] == index and row["maxPotentialUnits"] == pin["maxPotentialUnits"]
                and row["quoteResult"] == quotes[action["line"]], f"Action {index} metadata")
        for key in ("id", "orderId", "type", "line", "units", "side"):
            require(row[key] == action.get(key), f"Action mismatch: {key}")
        if row["outcome"] == "accepted":
            if action["type"] == "submit":
                working, side, outstanding = action["orderId"], action["side"], action["units"]
            elif action["type"] == "fill":
                fills += 1
                held += action["units"] if side == "buy" else -action["units"]
                outstanding -= action["units"]
            elif action["type"] == "confirmCancel":
                outstanding = 0
            if outstanding == 0:
                working = side = None
        contingent = outstanding if side == "buy" else 0
        for key, expected in [("workingOrderId", working), ("heldUnits", held),
                              ("contingentBuyUnits", contingent), ("potentialUnits", held + contingent)]:
            require(row[key] == expected, f"Action {row['index']} incorrect {key}")
        require(0 <= held <= held + contingent <= row["maxPotentialUnits"], "Exposure outside policy")
    summary = rows[-1]
    require(list(summary) == SUMMARY_FIELDS and summary["schemaVersion"] == 1 and
            summary["index"] == len(actions) + 1 and summary["maxQuoteAgeMs"] == age and
            summary["maxPotentialUnits"] == pin["maxPotentialUnits"] and
            summary["quoteSha256"] == pin["quoteSha256"] and summary["scenarioSha256"] == pin["scenarioSha256"] and
            summary["contingentBuyUnits"] == (outstanding if side == "buy" else 0) and
            summary["kind"] == "riskComplete" and summary["fillCount"] == fills and
            summary["actionCount"] == len(actions) and summary["heldUnits"] == held and
            summary["workingOrderId"] == working and
            summary["potentialUnits"] == held + (outstanding if side == "buy" else 0), "Incorrect summary")


def verify(dll, directory):
    scenario = directory / "scenario.json"
    policy = directory / "policy.json"
    report = directory / "report.jsonl"
    original = json.loads(SCENARIO.read_bytes())
    pins = json.loads(POLICY.read_bytes())
    # A separately exercised legacy quote-only command supplies the anchored audit result.
    quote_results = {r["line"]: r["result"] for r in decode(subprocess.check_output(
        ["dotnet", dll, QUOTES, "--max-quote-age-ms", "250"]))}

    def run(zone="UTC", error=None):
        with report.open("wb") as output:
            process = subprocess.run(["dotnet", dll, "risk-rehearsal", QUOTES, "--scenario", scenario,
                                      "--policy", policy, "--max-quote-age-ms", "250"],
                                     stdout=output, stderr=subprocess.PIPE, env=dict(os.environ, TZ=zone))
        data = report.read_bytes()
        if error:
            require(process.returncode == 1 and not data and error.encode() in process.stderr,
                    f"Expected empty output and {error}: {process.stderr!r}")
        else:
            require(process.returncode == 0 and not process.stderr, process.stderr)
            snapshot = scenario.read_bytes()
            pin = json.loads(policy.read_bytes())
            require(pin["quoteSha256"] == digest(QUOTES.read_bytes()) and pin["scenarioSha256"] == digest(snapshot),
                    "Verifier expected the supplied scenario and quote bytes to be pinned")
            fold(decode(data), json.loads(snapshot)["actions"], pin, 250, quote_results)
        return data

    def set_actions(actions):
        scenario.write_text(json.dumps(dict(original, actions=actions)))
        policy.write_text(json.dumps(dict(pins, scenarioSha256=digest(scenario.read_bytes()))))

    scenario.write_bytes(SCENARIO.read_bytes())
    policy.write_bytes(POLICY.read_bytes())
    base = run()
    require(digest(base) == REFERENCE_REPORT, "Frozen reference risk report bytes changed")
    require(run("America/New_York") == base, "Repeated replay changed report bytes")
    rows = decode(base)
    require([r["potentialUnits"] for r in rows[:-1]] == [0,4,4,4,4,3,3,4,4,4,0], "Base exposure")
    require([r["reason"] for r in rows[:-1]] == ["potentialUnitCap"] + [None]*5 +
            ["potentialUnitCap"] + [None]*4, "Base admission outcomes")
    require(rows[-1]["fillCount"] == 4, "Rejected order affected fills")

    actions = [submit(2,"B","buy",4), submit(2,"X","other",1), fill(3,"F","buy",1),
               request_cancel(4,"C","buy"), fill(7,"G","buy",3), confirm_cancel(8,"A","buy"),
               submit(13,"H","extra",1), submit(13,"S","sell",4,"sell"), fill(18,"I","sell",4),
               submit(18,"H","extra",1), submit(18,"J","extra",1)]
    set_actions(actions)
    rows = decode(run())
    require([r["reason"] for r in rows[:-1]] == [None,"workingOrderExists",None,None,None,
            "terminalOrder","potentialUnitCap",None,None,"duplicateId",None], "Precedence and retries")
    require(rows[9]["originalIndex"] == 7 and rows[-1]["potentialUnits"] == 1, "Retry changed exposure")
    set_actions(actions[:8])
    require(decode(run())[-1]["contingentBuyUnits"] == 0, "Open sell reserved buy capacity")
    # A delayed acknowledgement for a terminal order must not release the
    # replacement order's reservation, even after the replacement partly fills.
    set_actions([submit(2,"start-a","A",4), fill(3,"fill-a","A",1), request_cancel(4,"cancel-a","A"),
                 confirm_cancel(8,"ack-a","A"), submit(13,"start-b","B",3), fill(18,"partial-b","B",1),
                 confirm_cancel(19,"late-ack-a","A"), fill(19,"finish-b","B",2)])
    result = decode(run())
    require([r["reason"] for r in result[:-1]] == [None] * 6 + ["terminalOrder", None],
            "Late acknowledgement changed the new order's lifecycle")
    require([(r["workingOrderId"], r["heldUnits"], r["contingentBuyUnits"], r["potentialUnits"])
             for r in result[3:8]] == [(None,1,0,1), ("B",1,3,4), ("B",2,2,4), ("B",2,2,4), (None,4,0,4)],
            "Reservation failed to follow the active order through an old cancellation")
    set_actions([])
    run()
    set_actions([submit(2,"C","B",1),fill(3,"F","B",1),submit(7,"X","Y",2147483647),
                 submit(8,"U","Z",1),fill(8,"G","missing",1)])
    require([r["reason"] for r in decode(run())[2:-1]] ==
            ["positionCapacity","quoteNotReady","unknownOrder"], "Legacy precedence")
    set_actions([submit(2,"C","B",1),submit(3,"C","B",2)])
    run(error="conflictingId")
    scenario.write_bytes(SCENARIO.read_bytes())
    policy.write_bytes(POLICY.read_bytes().ljust(4096))
    run()
    policy.write_bytes(policy.read_bytes() + b" ")
    run(error="policyByteLimit")
    for key, value, reason in [("maxPotentialUnits",0,"invalidPolicy"), ("maxPotentialUnits",True,"invalidPolicy"),
                               ("quoteSha256","a"*64,"policyQuoteHash"), ("scenarioSha256","b"*64,"policyScenarioHash"),
                               ("unexpected",1,"invalidPolicy")]:
        policy.write_text(json.dumps(dict(pins, **{key:value})))
        run(error=reason)
    policy.write_text(POLICY.read_text().replace('"schemaVersion": 1', '"schemaVersion": 1,"schemaVersion": 1'))
    run(error="invalidPolicy")
    for broken in [{k:v for k,v in pins.items() if k != "scenarioSha256"},
                   dict(pins, maxPotentialUnits=2**31), dict(pins, schemaVersion=2),
                   dict(pins, quoteSha256=pins["quoteSha256"].upper())]:
        policy.write_text(json.dumps(broken))
        run(error="invalidPolicy")
    policy.write_text(json.dumps(dict(pins, quoteSha256="a"*64, scenarioSha256="b"*64)))
    run(error="policyQuoteHash")
    # A different explicit cap, not a hard-coded four; the report binds both decisions and metadata to it.
    set_actions([submit(2,"C","B",5), fill(3,"F","B",5)])
    policy.write_text(json.dumps(dict(json.loads(policy.read_bytes()), maxPotentialUnits=5)))
    require(decode(run())[-1]["heldUnits"] == 5, "Policy variation was ignored")
    # A legacy caller can still replay quotes from a file literally named after the new command.
    (directory / "risk-rehearsal").write_bytes(QUOTES.read_bytes())
    legacy = subprocess.run(["dotnet", dll, "risk-rehearsal", "--max-quote-age-ms", "250"],
                            cwd=directory, capture_output=True)
    require(legacy.returncode == 0 and not legacy.stderr and
            digest(legacy.stdout) == "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755",
            "Legacy dispatch for a quote filename matching the new command changed")
    print(f"PASS: risk rehearsal, reference SHA-256 {digest(base)}")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(directory))
