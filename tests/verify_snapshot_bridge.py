"""Check the projected read-only bridge against real risk CLI output (strictly in process)."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


FIX = Path(__file__).resolve().parents[1] / "fixtures"
Q = FIX / "synthetic-quotes.jsonl"
P = FIX / "synthetic-risk-policy.json"
S = FIX / "synthetic-risk-scenario.json"
SHA = "1a1dbc22eba42294ad7c96dfb6b6698d9cb39acb27104ec8343f1ba91a608a78"
CHECKS = (
    "fourReadersShareOneReadOnlyState authorityAdvance olderCallbacksAndRevisionsCannotRollBack "
    "keepStaleLastKnownOnDisconnect authorityCompletesWithZeroClients reconnectLoadsLatestAndDropsOldGeneration "
    "epochChangeRequiresExplicitAttach explicitEpochResetReinitializesRevision wrongRunCannotReplaceSelection "
    "sameRunCannotChangeFrozenInputs sameRevisionConflictingDigestRejected validDigestCannotHideInvalidExposure "
    "consecutiveCompletionCannotChangeExposure strictBoundedWireValidation currentReadFailureMarksStale"
).split()


def require(ok, message):
    if not ok: raise AssertionError(message)


def sha(data):
    return sha256(data).hexdigest()


def verify(dll, work):
    def run(command, scenario=S, policy=P, age=250, zone="UTC"):
        return subprocess.run(["dotnet",dll,command,Q,"--scenario",scenario,"--policy",policy,
                               "--max-quote-age-ms",str(age)], capture_output=True,
                              env=dict(os.environ,TZ=zone,LANG="C"))

    def cross(scenario=S, policy=P, age=250):
        p = run("snapshot-rehearsal", scenario, policy, age)
        r = run("risk-rehearsal", scenario, policy, age)
        require(p.returncode==r.returncode==0 and not p.stderr and not r.stderr, (p,r))
        require(p.stdout.count(b"\n")==1 and p.stdout.endswith(b"\n"), "Snapshot report framing")
        output=json.loads(p.stdout)
        require(output["bridge"]=="inProcessByteLoopback" and output["paperOnly"] and
                not output["controlsAvailable"] and output["roles"]==["explorer","paper","detail","liveDisabled"],
                "Read-only fixture scope")
        risk=[json.loads(q) for q in r.stdout.splitlines()]
        end, start = output["finishedWithoutReaders"],output["reconnectAfterEpochReset"]
        for pair in (end,start):
            snap=pair["snapshot"]
            require(pair["snapshotSha256"]==sha(json.dumps(snap,separators=(",",":")).encode()) and
                    snap["runId"]==sha(r.stdout), "Digest or run identity does not bind the frozen risk payload")
            for name in ("quoteSha256","scenarioSha256","maxPotentialUnits"):
                require(snap["state"][name]==risk[-1][name], ("Input pin",name))
        a,b=end["snapshot"],start["snapshot"]
        require(a["epoch"]!=b["epoch"] and a["revision"]==len(risk) and a["state"]["complete"] and
                b["revision"]==0 and not b["state"]["complete"] and b["state"]["lastAction"] is None and
                b["state"]["potentialUnits"]==0, "Revision or explicit epoch reset")
        for name in ("heldUnits","contingentBuyUnits","potentialUnits","workingOrderId"):
            require(a["state"][name]==risk[-1][name], ("Final projection differed from risk engine",name))
        if len(risk)>1:
            require(a["state"]["lastAction"]=={k:risk[-2][k] for k in
                    ("index","line","id","type","outcome","reason")}, "Last action")
        else:
            require(a["state"]["lastAction"] is None, "Empty run acquired a synthetic action")
        return p.stdout,output

    raw,cfg=cross()
    require(sha(raw)==SHA and raw==run("snapshot-rehearsal",zone="America/New_York").stdout and cfg["checks"]==CHECKS,
            "Frozen report or named checks changed")

    original=json.loads(S.read_bytes())
    pins=json.loads(P.read_bytes())
    local_s,local_p=work/"scenario.json",work/"policy.json"
    def repin(actions,cap):
        local_s.write_text(json.dumps(dict(original,actions=actions)))
        local_p.write_text(json.dumps(dict(pins,scenarioSha256=sha(local_s.read_bytes()),maxPotentialUnits=cap)))

    repin(original["actions"][:3],4)
    _,r=cross(local_s,local_p)
    st=r["finishedWithoutReaders"]["snapshot"]["state"]
    require((st["heldUnits"],st["contingentBuyUnits"],st["workingOrderId"])==(2,2,"B"),
            "Read-only disconnect incorrectly flattened or removed reservation")
    repin([],4)
    _,r=cross(local_s,local_p)
    require("sameRevisionConflictingDigestRejected" not in r["checks"], "No action to modify at the empty cut")
    repin(original["actions"],50)
    cross(local_s,local_p)

    local_p.write_text(json.dumps(dict(pins,scenarioSha256="a"*64)))
    p=run("snapshot-rehearsal",local_s,local_p)
    require(p.returncode==1 and not p.stdout and b"policyScenarioHash" in p.stderr, "Bad pins partially reported")
    p=run("snapshot-rehearsal",age=0)
    require(p.returncode==2 and not p.stdout and b"Usage" in p.stderr, "Invalid age accepted")
    (work/"snapshot-rehearsal").write_bytes(Q.read_bytes())
    p=subprocess.run(["dotnet",dll,"snapshot-rehearsal","--max-quote-age-ms","250"],cwd=work,capture_output=True)
    require(p.returncode==0 and sha(p.stdout)=="3769f9d0d66ac1e8710630e6c3e7089e501a5ecda310396a792948c5b488d755",
            "Legacy quote filename route")
    print("PASS: four read-only projections, zero-reader progression, stale/reconnect/epoch, residual/empty/bounded inputs")


if __name__=="__main__":
    with TemporaryDirectory() as folder:
        verify(Path(sys.argv[1]).resolve(strict=True),Path(folder))
