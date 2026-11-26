"""Verify the control boundary, actual pending reservation, exits and unresolved EOF via the public CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_paper import decode, digest, require, submit, fill, request_cancel, confirm_cancel

FIX = Path(__file__).resolve().parents[1] / "fixtures"
STATE = ("schemaVersion kind afterActions disposition workingOrderId workingSide workingOutstanding "
         "cancelPending heldUnits contingentBuyUnits potentialUnits").split()


def verify(dll, directory):
    quotes, sc, policy = (directory / n for n in ("quotes", "scenario", "policy"))
    quotes.write_bytes((FIX / "synthetic-quotes.jsonl").read_bytes())
    frozen = (FIX / "synthetic-risk-scenario.json").read_bytes()
    sc.write_bytes(frozen)

    def pin():
        policy.write_text(json.dumps(dict(schemaVersion=1, quoteSha256=digest(quotes.read_bytes()),
                                         scenarioSha256=digest(sc.read_bytes()), maxPotentialUnits=4)))

    def save(actions):
        sc.write_text(json.dumps(dict(schemaVersion=1, quoteSha256=digest(quotes.read_bytes()), actions=actions)))
        pin()

    def call(cut, zone="UTC"):
        return subprocess.run(["dotnet", dll, "drain-rehearsal", quotes, "--scenario", sc, "--policy", policy,
                               "--after-actions", str(cut), "--max-quote-age-ms", "250"],
                              env=dict(os.environ, TZ=zone, LANG="C"), capture_output=True)

    def success(cut):
        p = call(cut)
        require(p.returncode == 0 and not p.stderr, p.stderr)
        r = decode(p.stdout)
        acts = json.loads(sc.read_bytes())["actions"]
        require([row["kind"] for row in r] == ["riskAction"]*cut + ["drainStarted"] +
                ["riskAction"]*(len(acts)-cut) + ["riskComplete", "drainComplete"], "Control event order")
        summary = r[-2]
        require(summary["actionCount"] == len(acts) and summary["quoteSha256"] == digest(quotes.read_bytes())
                and summary["scenarioSha256"] == digest(sc.read_bytes()), "Run metadata")
        for state in (r[cut], r[-1]):
            require(list(state) == STATE and state["schemaVersion"] == 1 and state["afterActions"] == cut,
                    "Control event metadata")
            reserve = state["workingOutstanding"] if state["workingSide"] == "buy" else 0
            require(state["contingentBuyUnits"] == reserve and
                    state["potentialUnits"] == reserve + state["heldUnits"] <= 4, "Control event exposure")
        require(all(r[-1][key] == summary[key] for key in
                    ("workingOrderId", "heldUnits", "contingentBuyUnits", "potentialUnits")), "Terminal fields")
        require((r[-1]["disposition"] == "flatNoWorkingOrder") ==
                (r[-1]["heldUnits"] == 0 and r[-1]["workingOrderId"] is None), "Misleading closure")
        a = [row for row in r if row["kind"] == "riskAction"]
        require([row["index"] for row in a] == list(range(1,len(acts)+1)), "Synthetic control changed IDs")
        return r[cut], a, r[-1]

    def failure(cut, marker, code=1):
        p = call(cut)
        require(p.returncode == code and not p.stdout and marker.encode() in p.stderr, (cut, p))

    pin()
    start, actions, end = success(3)
    require(start["disposition"] == "buyCancelRequested" and start["workingOrderId"] == "B" and
            start["cancelPending"] and start["heldUnits"] == 2 and start["contingentBuyUnits"] == 2, "Cancel start")
    require([r["reason"] for r in actions] == ["potentialUnitCap",None,None,"alreadyPending",None,None,
            "entriesDraining","entriesDraining","unknownOrder","insufficientPosition","unknownOrder"], "Frozen outcomes")
    require(actions[4]["heldUnits"] == 3 and actions[4]["contingentBuyUnits"] == 1 and
            actions[5]["contingentBuyUnits"] == 0 and end["heldUnits"] == 3 and
            end["disposition"] == "unresolvedExposure", "Late fill or unresolved position hidden")
    utc = call(3).stdout
    require(digest(utc) == "aaef6e602470d38c6fa8a165f8117dced8c535faa20a3ab1ce4fcd08598dd1d6" and
            utc == call(3, "America/New_York").stdout, "Frozen drain output or timezone behavior changed")
    require(success(4)[0]["disposition"] == "buyCancelAlreadyPending", "Duplicate cancellation control")
    require(success(0)[2]["disposition"] == "flatNoWorkingOrder", "Drain before first action admitted an entry")
    require(success(11)[0]["disposition"] == "noWorkingOrder", "Drain after last action")
    failure(12, "drainBoundary")
    failure(-1, "Usage", 2)
    failure("1x", "Usage", 2)
    # Cut inside a tie; dedup precedes drain. Full fill wins the race before confirmation.
    a0 = submit(2,"C","B",2)
    a1 = submit(2,"R","X",2)
    seq = [a0, a0, a1, a1, submit(3,"Z","B",1), fill(3,"F","B",2), confirm_cancel(4,"A","B"),
           submit(7,"E","S",2,"sell"), fill(8,"G","S",2), fill(13,"I","S",2)]
    save(seq)
    start, actions, end = success(1)
    require([a["reason"] for a in actions] == [None,"duplicateId","entriesDraining","duplicateId","orderIdUsed",
            None,"terminalOrder",None,"quoteNotReady",None], "Drain, identity and execution precedence")
    require(actions[1]["originalIndex"] == 1 and actions[3]["originalIndex"] == 3 and
            end["disposition"] == "flatNoWorkingOrder", "Retry identity or scripted exit")
    # Working sell must not be canceled by drain, nor claimed to have filled without liquidity.
    sell = [a0, fill(3,"F","B",2), submit(7,"E","S",2,"sell")]
    save(sell)
    start, _, end = success(3)
    require(start["disposition"] == "workingSellUntouched" and end["disposition"] == "unresolvedExposure"
            and not end["cancelPending"] and end["workingOutstanding"] == 2, "Working exit was canceled or hidden")
    # An exit already working at the cut can still flatten on a later ready quote.
    save(sell + [fill(8,"G","S",2), fill(13,"I","S",2)])
    start, actions, end = success(3)
    require(start["disposition"] == "workingSellUntouched" and start["workingOrderId"] == "S"
            and start["heldUnits"] == start["workingOutstanding"] == 2 and not start["cancelPending"],
            "Drain replaced or canceled the existing reducing order")
    require(actions[3]["reason"] == "quoteNotReady" and actions[3]["heldUnits"] == 2
            and actions[3]["workingOrderId"] == "S" and actions[4]["reason"] is None
            and actions[4]["heldUnits"] == 0 and actions[4]["workingOrderId"] is None
            and end["disposition"] == "flatNoWorkingOrder",
            "A working exit filled before readiness or failed to flatten on a ready quote")
    save(sell + [request_cancel(8,"C2","S")])
    require(success(4)[0]["cancelPending"], "Drain changed an already-pending sell")
    save([a0])
    start, _, end = success(1)
    require(end["heldUnits"] == 0 and end["contingentBuyUnits"] == 2 and end["cancelPending"]
            and end["disposition"] == "unresolvedExposure", "Cancel request became terminal")
    save([])
    success(0)
    save([a0, submit(3,"C","B",3)])
    failure(1,"conflictingId")
    save([a0, fill(24,"F","B",1)])
    failure(1,"past EOF")
    # Re-pin invalid late quote so the staged rows are genuinely exercised.
    quotes.write_bytes(quotes.read_bytes()+b"{}\n")
    save([a0])
    failure(1,"line 24")
    (directory / "drain-rehearsal").write_bytes((FIX / "synthetic-quotes.jsonl").read_bytes())
    legacy = subprocess.run(["dotnet", dll, "drain-rehearsal", "--max-quote-age-ms", "250"],
                            cwd=directory, capture_output=True)
    require(legacy.returncode == 0 and not legacy.stderr and
            digest(legacy.stdout) == "3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755",
            "Legacy quote filename changed")
    print("PASS: cut order, automatic cancellation, partial/full-fill races, reducing sell, unresolved exposure, "
          "duplicate precedence, staged errors, timezone and legacy compatibility")


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(d))
