"""Bounded local teaching exercise; no market evidence, secrets, or execution authority."""
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import socket
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import paper_operational_envelope as envelope
import strategy_candidate_family as family
from paper_evaluation_queue import directory, require_members
from portable_paper_checkpoint import BUILD, sha
from strategy_batch import ROUTER_PIN
from strategy_chronological_folds import exact_json, ticks

DATA = HERE.parent / "fixtures" / "synthetic-walk-forward-v1"
PROFILE = "synthetic-walk-forward-selection-v1"
BASE = ("5d6104784f04ac4cdc5daa913cd1516b0cb4e023", "799db9ab0088033892a1ad2c4336356348e34bd7",
        "eeac294210ae92539cc1bc141195b55b84cc3284")
PROTOCOL = "e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634"
CONTRACT = "53f21d0dc69eda4cf833090ce73cc75942eec91a268365c4ccbb076cc0c0bf46"
REGISTRIES = {"fit": "67341879a4c747424b2036dd119797bb8aad4ac78feab84bf332c6aaa454d25c",
              "test": "fafd7821151417054e2fa719789f4fcfe0aeabe79a56d9b9a5d4c94fd2e79371"}
CHOICES = (("p1", 1), ("p2", 2))
ARMS = ("noTrade", "fixedEntry", "trailingBid")
BASELINES = ("fixedEntry", "noTrade")
T = 10_000_000
REPORT_LIMIT = 128 << 10
ROLE_LIMIT = 16 << 10
ROLE_NAME = re.compile(r"[a-z][a-z0-9-]{0,45}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
SAFE_ABS = re.compile(r"/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\Z")
SOURCE_NAMES = tuple(sorted(set(family.WRAPPERS) | {
    "strategy_walk_forward.py", "strategy_chronological_folds.py", "sealed_strategy_holdout.py"
}))
COMMON = "schemaVersion kind fold calendar protocol nativeInput"


class Refusal(ValueError):
    pass


def need(ok, why="invalidBoundEvidence"):
    if not ok:
        raise Refusal(why)


def tag(x):
    return type(x) is str and ROLE_NAME.fullmatch(x) is not None


def pin(x):
    return type(x) is str and DIGEST.fullmatch(x) is not None


def is_fields(x, fields):
    return envelope.fields(x, fields)


def int_(x, lo, hi):
    return envelope.integer(x, lo, hi)


def wire(x):
    return envelope.wire(x)


def parse(raw):
    try:
        need(raw.count(b"\n") == 1 and raw.endswith(b"\n"))
        return exact_json(raw)
    except (ValueError, UnicodeError, RecursionError) as e:
        raise Refusal("malformedRequiredInput") from e


def local_path(s):
    need(type(s) is str and 0 < len(s) < 512 and SAFE_ABS.fullmatch(s) and
         all(part not in (".", "..") for part in s.split("/")))
    p = Path(s)
    need(str(p) == s)
    return p


def physically_read(p, max_bytes, expected=None):
    raw = envelope.capture(p, max_bytes)
    if expected is not None:
        need(pin(expected) and sha(raw) == expected, "independentPinMismatch")
    return raw


def network_denied():
    # Observe the already-established owned no-IP policy; never connect.
    import errno
    for family_id in (socket.AF_INET, socket.AF_INET6):
        try:
            with socket.socket(family_id, socket.SOCK_STREAM):
                raise Refusal("noIpPolicyRequired")
        except PermissionError as exc:
            need(exc.errno in (errno.EPERM, errno.EACCES), "noIpPolicyRequired")


def authority(path, expected):
    a = parse(physically_read(local_path(path), ROLE_LIMIT, expected))
    need(is_fields(a, "schemaVersion kind profile source runtimeHost runtimeHostSha256 runtimeInventorySha256 "
                      "release releaseMembers work wrapperDigests precedingBuildTerminalSha256"))
    need(int_(a["schemaVersion"], 1, 1) and a["kind"] == "privateWalkForwardAuthority" and a["profile"] == PROFILE
         and type(a["source"]) is list and tuple(a["source"]) == BASE)
    for name in ("runtimeHostSha256", "runtimeInventorySha256", "precedingBuildTerminalSha256"):
        need(pin(a[name]))
    for name in ("release", "work", "runtimeHost"):
        local_path(a[name])
    work = local_path(a["work"])
    need(work != HERE.parent and HERE.parent not in work.parents)
    need(is_fields(a["wrapperDigests"], " ".join(SOURCE_NAMES)))
    for leaf, h in a["wrapperDigests"].items():
        physically_read(HERE / leaf, 128 << 10, h)
    need(is_fields(a["releaseMembers"], " ".join(BUILD)))
    for o in a["releaseMembers"].values():
        need(is_fields(o, "bytes sha256") and int_(o["bytes"], 1, 4 << 20) and pin(o["sha256"]))
    return a


def ref_shape(x, role):
    need(is_fields(x, "role bytes sha256") and type(x["role"]) is str and x["role"] == role and
         int_(x["bytes"], 1, ROLE_LIMIT) and pin(x["sha256"]))
    return x


def enrollment(phase, key):
    need(tag(key))
    raw = physically_read(DATA / (phase + "-enrollment.tsv"), 4096, REGISTRIES[phase])
    rows = {}
    for raw_ln in raw.decode("ascii").splitlines():
        k, fold, h, cal, n, x, ids = raw_ln.split("\t")
        need(k not in rows and tag(k) and fold in ("f1", "f2") and pin(h))
        rows[k] = (fold, h, cal, n, x, () if ids == "-" else tuple(ids.split(",")))
    need(len(rows) == (14 if phase == "fit" else 8) and key in rows, "unapprovedPhase")
    return rows[key]


def read_role(ref, role, audit):
    ref = ref_shape(ref, role)
    need(re.fullmatch(r"(?:calendar|native|observers|fit-plans|test-plans)/[a-z0-9-]+\.json|policy-contract\.json", role))
    audit.append(role)  # Attempt audit, not the separate physical IN_OPEN witness.
    raw = physically_read(DATA / role, ref["bytes"], ref["sha256"])
    need(len(raw) == ref["bytes"])
    return raw


def calendar(raw, fold):
    v = parse(raw)
    need(is_fields(v, "schemaVersion kind profile slots folds") and int_(v["schemaVersion"],1,1)
         and v["kind"] == "nonPriceAuthoredCalendar" and v["profile"] in ("canonical","empty-fit","empty-test"))
    need(type(v["slots"]) is list and len(v["slots"]) == 8 and type(v["folds"]) is list and len(v["folds"]) == 2)
    slots = {}
    all_ids = set()
    for i,(role, s) in enumerate(zip(("pad","T1","G1","E1","T2","G2","E2","future"),v["slots"],strict=True)):
        need(is_fields(s, "role fromUtc untilExclusiveUtc windowIds") and s["role"] == role)
        lo, hi = ticks(s["fromUtc"]),ticks(s["untilExclusiveUtc"])
        need(lo == ticks(f"2026-04-{i+5:02d}T00:00:00.0000000Z") and hi == lo + 86400*T)
        ids = s["windowIds"]
        need(type(ids) is list and 0 <= len(ids) <= 4 and all(tag(x) for x in ids)
             and len(set(ids)) == len(ids) and not set(ids) & all_ids)
        all_ids.update(ids)
        slots[role] = (lo,hi,tuple(ids))
    need(all(not slots[g][2] for g in ("G1","G2","future")) and slots["pad"][2] == ("neutral-pad",))
    for actual, e in zip(v["folds"], (("f1","G1",["T1"],"E1"),("f2","G2",["T1","T2"],"E2")),strict=True):
        k,g,train,test = e
        need(is_fields(actual,"id fitCutoffUtc embargoFromUtc training test") and actual["id"] == k
             and actual["training"] == train and actual["test"] == test
             and ticks(actual["fitCutoffUtc"]) == slots[test][0] and ticks(actual["embargoFromUtc"]) == slots[g][0])
        if k == fold:
            target = (tuple(i for a in train for i in slots[a][2]),slots[test][2],slots[g][0],slots[test][0], slots)
    return target


def registration(phase, key, external_pin, audit):
    fold, independently_enrolled, cal, native, gate, declared = enrollment(phase, key)
    need(external_pin == independently_enrolled, "unapprovedPlanPin")
    name = f"{phase}-plans/{key}.json"
    audit.append(name)
    raw = physically_read(DATA / name, 4096, external_pin)
    p = parse(raw)
    extra = "observationReceipts" if phase=="fit" else "expectedFitPlan requiresIndependentActualFitSealAndObserverPin"
    k = "walkForwardDevelopmentPublicationIntent" if phase=="fit" else "independentlyPrecommittedTestScope"
    need(is_fields(p, COMMON+" "+extra) and int_(p["schemaVersion"],1,1) and p["kind"]==k and p["fold"]==fold)
    ref_shape(p["protocol"],"policy-contract.json")
    need(p["protocol"]["sha256"] == CONTRACT)
    c_raw = read_role(p["calendar"],cal,audit)
    train, test, gap, cut, slots = calendar(c_raw, fold)
    # This is a comparison of independently admitted non-price metadata. The
    # exact fit-b-e1-feedback plan is known; mismatched declared order must
    # refuse *before* attempting either its native body or its observer.
    need(declared == (train if phase=="fit" else test), "roleRosterConflicts")
    if declared:
        ref_shape(p["nativeInput"],native)
        need(native.startswith("native/"))
    else:
        need(p["nativeInput"] is None and native=="-")
    if phase == "fit":
        if declared:
            need(gate.startswith("observers/"))
            ref_shape(p["observationReceipts"],gate)
        else:
            need(p["observationReceipts"] is None and gate=="-")
    else:
        need(p["requiresIndependentActualFitSealAndObserverPin"] is True and gate.startswith("fit-plans/"))
        ref_shape(p["expectedFitPlan"],gate)
    return p, native, gate, declared, (gap,cut,slots)


def cents(x, lo=-10_000_000, hi=10_000_000):
    need(type(x) in (int,Decimal))
    d = Decimal(x)*100
    need(d.is_finite() and lo<=d<=hi and d==d.to_integral_value())
    return int(d)


def normalized(source, declared, clock):
    actual = parse(source)
    need(is_fields(actual,"schemaVersion sessions") and int_(actual["schemaVersion"],1,1)
         and type(actual["sessions"]) is list and len(actual["sessions"])==1+len(declared))
    slots = clock[2]
    windows = {}
    starts = {}
    fingerprints = {}
    prior_end = -1
    for i,(name,s) in enumerate(zip(("neutral-pad",*declared), actual["sessions"],strict=True)):
        need(is_fields(s, "id split startAtUtc quotes") and s["id"]==name and
             s["split"]==("dev" if i==0 else "eval") and type(s["quotes"]) is list and 1<=len(s["quotes"])<=8)
        lo,hi = next((a,b) for a,b,ids in slots.values() if name in ids)
        start=ticks(s["startAtUtc"])
        # A training-role extra offside tick gets the explicit embargo veto
        # on the authored observer before this core-cohort containment check.
        need(prior_end<=start and lo<=start and start+15*T<=hi)
        starts[name]=start
        prior_end=start+15*T
        rows=[]
        earlier=-1
        for seq,q in enumerate(s["quotes"],1):
            need(is_fields(q,"schemaVersion source instrument sequence kind eventAtUtc receivedAtUtc bid ask marketStatus")
                 and int_(q["schemaVersion"],1,1) and q["source"]=="synthetic-strategy" and q["instrument"]=="DEMO"
                 and int_(q["sequence"],seq,seq) and q["kind"]==("snapshot" if seq==1 else "update")
                 and q["marketStatus"]=="open")
            event,recv=ticks(q["eventAtUtc"])-start,ticks(q["receivedAtUtc"])-start
            bid,ask=cents(q["bid"],1,1_000_000),cents(q["ask"],1,1_000_000)
            need(0<=event<=recv<15*T and earlier<=recv and recv-event<=T//4 and bid<=ask)
            rows.append((seq,q["kind"],event,recv,bid,ask,q["marketStatus"]))
            earlier=recv
        need(i!=0 or len(rows)==1)
        fp=sha(envelope.compact(rows))
        need(fp not in fingerprints.values(), "duplicateEvidenceFingerprint")
        fingerprints[name]=fp
        windows[name]=rows
    return windows, starts, fingerprints


def observer(raw, ids, clock, windows=None):
    roles=parse(raw)
    need(is_fields(roles,"schemaVersion kind windows") and int_(roles["schemaVersion"],1,1)
         and roles["kind"]=="authoredTerminalObservationRequirements"
         and type(roles["windows"]) is list and len(roles["windows"])==len(ids))
    gap,cut,_=clock
    for k,o in zip(ids,roles["windows"],strict=True):
        need(is_fields(o,"windowId supportFromUtc supportUntilExclusiveUtc observedAtUtc") and o["windowId"]==k)
        lo,end=ticks(o["supportFromUtc"]),ticks(o["supportUntilExclusiveUtc"])
        need(end-lo==15*T)
        if windows is not None:
            need(lo==windows[1][k])
        need(end<=gap and end<=cut,"labelSupportInEmbargo")
        need(o["observedAtUtc"] is not None,"observationUnavailable")
        at=ticks(o["observedAtUtc"])
        need(end<=at)
        need(at<cut,"observationAtOrAfterCutoff")
    return roles


def check_arm(row, name, source, start):
    need(is_fields(row,"arm intent entry exitTargetAtUtc exit fillCount peakExposureUnits remainingUnits cashMovement "
                       "feesPaid slippagePaid realizedNet resolvedNet observedDrawdown marks lastObservedMark")
         and row["arm"]==name)
    intent,entry,finish=(row[x] for x in ("intent","entry","exit"))
    need((entry is None or intent is not None) and (finish is None or entry is not None))
    need(name!="noTrade" or (intent is None and entry is None and finish is None))
    def anchor(o,with_fill,side):
        need(is_fields(o,"line eventAtUtc receivedAtUtc "+("quotedPrice price fee" if with_fill else "bid")))
        n=o["line"]; need(int_(n,1,len(source)))
        q=source[n-1]
        need(ticks(o["eventAtUtc"])==start+q[2] and ticks(o["receivedAtUtc"])==start+q[3])
        if with_fill:
            need(cents(o["quotedPrice"])==q[side] and cents(o["fee"])==1
                 and cents(o["price"])==q[side]+(1 if side==5 else -1))
        else:
            need(cents(o["bid"])==q[4] and 2*T<=q[3]<=5*T)
        return q
    a=anchor(intent,False,4) if intent is not None else None
    e=anchor(entry,True,5) if entry is not None else None
    x=anchor(finish,True,4) if finish is not None else None
    if e is not None:
        target=e[3]+4*T
        need(a[0]<e[0] and a[3]<e[2] and e[3]<=a[3]+2*T and ticks(row["exitTargetAtUtc"])==start+target)
        if x is not None:
            need(e[0]<x[0] and target<x[2] and x[3]<=target+3*T)
    else:
        need(row["exitTargetAtUtc"] is None)
    fills=int(e is not None)+int(x is not None)
    held=int(e is not None and x is None)
    cash=(x[4]-2 if x else 0)-(e[5]+2 if e else 0)
    net=None if held else cash
    need(int_(row["fillCount"],fills,fills) and int_(row["peakExposureUnits"],int(e is not None),int(e is not None))
         and int_(row["remainingUnits"],held,held) and cents(row["feesPaid"])==cents(row["slippagePaid"])==fills
         and cents(row["cashMovement"])==cash and cents(row["realizedNet"])==(cash if x else 0))
    need(row["resolvedNet"] is None if held else cents(row["resolvedNet"])==net)
    return dict(attempted=a is not None,attemptedUnfilled=a is not None and e is None,fills=fills,
                held=held,feesCents=fills,slippageCents=fills,cashMovementCents=cash,resolvedNetCents=net,
                intentPhysicalLine=None if a is None else a[0],entryPhysicalLine=None if e is None else e[0],
                exitPhysicalLine=None if x is None else x[0])


def native_rows(out, source, normalized_rows):
    win, starts, _=normalized_rows
    report=parse(out)
    need(is_fields(report,"schemaVersion kind syntheticOnly rankingsComputed inputSha256 protocol protocolSha256 "
                          "policy policyContract policySha256 cutoffExclusiveTicks quoteAgeMs feePerFill slippagePerFill sessions splits"))
    need(int_(report["schemaVersion"],1,1) and report["kind"]=="syntheticStrategySelectorReport"
         and report["syntheticOnly"] is True and report["rankingsComputed"] is False
         and report["inputSha256"]==sha(source) and report["protocol"]=="synthetic-strategy-v1"
         and report["protocolSha256"]==PROTOCOL and report["policySha256"]==ROUTER_PIN
         and sha(report["policyContract"].encode())==ROUTER_PIN
         and int_(report["cutoffExclusiveTicks"],20_000_000,20_000_000)
         and int_(report["quoteAgeMs"],250,250) and cents(report["feePerFill"])==cents(report["slippagePerFill"])==1)
    sessions=report["sessions"]
    need(type(sessions) is list and len(sessions)==len(win))
    rows={}
    for i,(k,s) in enumerate(zip(win,sessions,strict=True)):
        need(is_fields(s,"id split decision outcome controls") and s["id"]==k and s["split"]==("dev" if i==0 else "eval")
             and is_fields(s["decision"],"observations observationSha256 selectedArm"))
        prefix=family.verified_prefix(s)
        exact_prefix=tuple((q[3],True,q[4]) for q in win[k] if q[3]<family.CUTOFF)
        # This fixed enrolled fixture admits only nonblocked inputs, but use
        # the native gate decision itself and reject rather than invent Ready.
        need(prefix==exact_prefix)
        controls=s["controls"]
        need(type(controls) is list and len(controls)==3)
        arms={}
        chosen=family.route(prefix,1,"fixedEntry")
        need(s["decision"]["selectedArm"]==chosen)
        for expected,c in zip(ARMS,controls,strict=True):
            need(is_fields(c,"constantArm outcome selectedMinusControl") and c["constantArm"]==expected)
            if expected==chosen:
                need(c["outcome"]==s["outcome"])
            arms[expected]=check_arm(c["outcome"],expected,win[k],starts[k])
        if i==0:
            need(all(not x["attempted"] and x["fills"]==0 for x in arms.values()))
        else:
            rows[k]=(prefix,arms,s["decision"]["observationSha256"])
    return rows


def fit_decision(rows):
    need(bool(rows))
    # Order and criterion are identical for every full cohort. Do not score
    # from a different training denominator or just take the resolved policy.
    sections={}
    for key,threshold in CHOICES:
        sections[key]=[arms[family.route(prefix,threshold,"fixedEntry")]["resolvedNetCents"]
                       for prefix,arms,_ in rows.values()]
    if any(x is None for v in sections.values() for x in v):
        return None
    totals={k:sum(v) for k,v in sections.items()}
    chosen=max(totals,key=totals.get)  # exact first enrolled tie, no late candidates
    return dict(trainingWindowCount=len(rows),totalsCents=totals,selectedPolicy=chosen,exactTie=len(set(totals.values()))==1)


def evaluation(rows, policy):
    threshold=dict(CHOICES)[policy]
    view=[]
    for k,(prefix,arms,prefix_pin) in rows.items():
        selected=family.route(prefix,threshold,"fixedEntry")
        view.append(dict(windowId=k,observationSha256=prefix_pin,selectedArm=selected,
                         abstained=selected=="noTrade", selected=arms[selected],
                         baselines={v:arms[v] for v in BASELINES}))
    stats={}
    for n in BASELINES:
        diffs=[]
        for v in view:
            a,b=v["selected"]["resolvedNetCents"],v["baselines"][n]["resolvedNetCents"]
            if a is not None and b is not None:
                diffs.append(a-b)
        total=sum(diffs) if diffs else None
        stats[n]=dict(windows=len(view),matched=len(diffs),matchedOnlyCents=total,
                      completeCents=total if len(diffs)==len(view) else None,
                      selectedHeld=[v["windowId"] for v in view if v["selected"]["held"]],
                      baselineHeld=[v["windowId"] for v in view if v["baselines"][n]["held"]])
    return dict(windows=view,comparisons=stats)


def save(home, fd, member, content):
    family.stored(home, fd, member, content)


def retain_run(home, fd, config, source, audit, owned):
    host=local_path(config["runtimeHost"])
    local_release=local_path(config["release"])
    family.ready_runtime(host, config)
    members={}
    with directory(local_release) as rd:
        for n in BUILD:
            claim=config["releaseMembers"][n]
            b=envelope.read_at(rd,n,claim["bytes"])
            need(len(b)==claim["bytes"] and sha(b)==claim["sha256"],"nativeReleaseBytesMismatch")
            members[n]=b
    with TemporaryDirectory(prefix="native-stage-", dir=home) as tmp:
        stage=Path(tmp)
        stage_members=members | {"development-or-test.json":source}
        for n,b in stage_members.items():
            envelope.write_member(stage, n, b)
        with directory(stage) as rd:
            require_members(rd,set(stage_members))
            for n,b in stage_members.items():
                need(envelope.read_at(rd,n,len(b))==b,"physicalNativeStageMismatch")
            os.fsync(rd)
        cmd=[str(host),"exec","--fx-version","10.0.14",str(stage/"Egm.Replay.dll"),
             "strategy-selector-report",str(stage/"development-or-test.json")]
        env=envelope.ENV | {"HOME":str(stage),"DOTNET_CLI_HOME":str(stage),"DOTNET_ROOT":str(host.parent),
                            "DOTNET_ROLL_FORWARD":"Disable","PATH":"/usr/bin:/bin"}
        limits=dict(childWallMs=4000,stdoutBytes=REPORT_LIMIT,stderrBytes=4096,combinedStreamBytes=REPORT_LIMIT+4096)
        owned["nativeInvocationAttempted"]=True
        with envelope.observed_signals() as stopped:
            result=envelope.measure_child(cmd,stage,env,limits,stopped)
        owned["nativeWaitObserved"]=True
        # Existing supervisor only reports stop=None once both real EOFs
        # and the exact direct child's wait have been obtained.
        terminal=dict(profile=PROFILE,kind="retainedNativeWaitAndStreamObservation",argv=cmd,
                      exit=result.exit_code,stop=result.stop,signal=result.signal,
                      stdoutBytes=len(result.stdout),stdoutSha256=sha(result.stdout),
                      stderrBytes=len(result.stderr),stderrSha256=sha(result.stderr),
                      physicalBothEof=result.stop is None and not result.sentinel,
                      wallNs=result.wall_ns,supervisorNs=result.supervisor_ns,
                      admittedRoleOpens=audit.copy(),nativeInputSha256=sha(source),
                      releaseMembers=config["releaseMembers"],runtimeInventorySha256=config["runtimeInventorySha256"])
        save(home,fd,"native.stdout",result.stdout)
        save(home,fd,"native.stderr",result.stderr)
        save(home,fd,"native-terminal.json",wire(terminal))
        need(result.stop is None and result.signal is None and not result.sentinel
             and result.exit_code==0 and result.stdout and not result.stderr,"nativeTerminalUnavailable")
    family.ready_runtime(host, config)
    return result.stdout, terminal


def state(config, phase, key):
    # The independent authority fixes this profile's place. This trusted
    # cooperative same-user fixture does not protect against directory deletion.
    out=local_path(config["work"])/phase/key
    with directory(out.parent) as fd:
        family.safe_dir(out.parent,fd)
    return out


def intent(phase, key, plan_hash, auth, fit_pin=None):
    return dict(profile=PROFILE,kind="reservedSyntheticPhaseIntent",phase=phase,case=key,
                planSha256=plan_hash,authoritySha256=auth,fitSealSha256=fit_pin,
                syntheticOnly=True,nativeStartObserved=False)


def fit_seal(key, plan, auth_sha, protocol, native, obs, decision, form, terminal):
    _,_,fprints=form
    return dict(schemaVersion=1,kind="sealedDevelopmentOnlyPolicy",profile=PROFILE,
                syntheticOnly=True,blindHoldout=False,promotionAllowed=False,case=key,fold=plan["fold"],
                planSha256=plan["planSha256"],calendarSha256=plan["calendar"]["sha256"],authoritySha256=auth_sha,
                contractSha256=sha(protocol),nativeInputSha256=sha(native),observerInputSha256=sha(obs),
                nativeWaitSha256=sha(wire(terminal)),nativeReportSha256=terminal["stdoutSha256"],
                developmentFingerprints={k:v for k,v in fprints.items() if k!="neutral-pad"},
                decision=decision)


def fit(config, auth_sha, key, plan_sha, audit, owned):
    plan,n_name,o_name,ids,clock=registration("fit",key,plan_sha,audit)
    plan["planSha256"]=plan_sha
    out=state(config,"fit",key)
    with family.new_bundle(out) as fd:
        save(out,fd,"intent.json",wire(intent("fit",key,plan_sha,auth_sha)))
        if not ids:
            return dict(status="noTrainingWindows",fitSealSha256=None,nativeTerminalSha256=None)
        obs=read_role(plan["observationReceipts"],o_name,audit)
        observer(obs,ids,clock)
        native=read_role(plan["nativeInput"],n_name,audit)
        form=normalized(native,ids,clock)
        observer(obs,ids,clock,form)
        contract=read_role(plan["protocol"],"policy-contract.json",audit)
        save(out,fd,"native-input.json",native)
        save(out,fd,"observer.json",obs)
        save(out,fd,"policy-contract.json",contract)
        report,terminal=retain_run(out,fd,config,native,audit,owned)
        rows=native_rows(report,native,form)
        dec=fit_decision(rows)
        if dec is None:
            return dict(status="nativeTrainingUnresolved",fitSealSha256=None,nativeTerminalSha256=sha(wire(terminal)))
        seal=wire(fit_seal(key,plan,auth_sha,contract,native,obs,dec,form,terminal))
        save(out,fd,"fit-seal.json",seal)
        return dict(status="fitted",fitSealSha256=sha(seal),nativeTerminalSha256=sha(wire(terminal)),fitDecision=dec)


def read_prior_fit(plan, gate, config, auth_sha, fit_pin, terminal_pin, audit):
    need(pin(fit_pin) and pin(terminal_pin),"independentFitProofRequired")
    prior_key=Path(gate).stem
    prior_plan_ref=ref_shape(plan["expectedFitPlan"],gate)
    prior,_,_,ids,clock=registration("fit",prior_key,prior_plan_ref["sha256"],audit)
    prior["planSha256"]=prior_plan_ref["sha256"]
    need(prior["fold"]==plan["fold"] and prior["calendar"]==plan["calendar"],"fitCohortMismatch")
    saved=state(config,"fit",prior_key)
    with directory(saved) as fd:
        family.safe_dir(saved,fd)
        require_members(fd, {"intent.json","native-input.json","observer.json","policy-contract.json","fit-seal.json",
                             "native.stdout","native.stderr","native-terminal.json"})
        b=envelope.read_at(fd,"fit-seal.json",8192)
        terminal_raw=envelope.read_at(fd,"native-terminal.json",8192)
        need(sha(b)==fit_pin and sha(terminal_raw)==terminal_pin,"independentFitPinMismatch")
        terminal=parse(terminal_raw)
        need(is_fields(terminal,"profile kind argv exit stop signal stdoutBytes stdoutSha256 stderrBytes stderrSha256 "
                                "physicalBothEof wallNs supervisorNs admittedRoleOpens nativeInputSha256 releaseMembers "
                                "runtimeInventorySha256") and terminal["profile"]==PROFILE
             and terminal["kind"]=="retainedNativeWaitAndStreamObservation"
             and int_(terminal["exit"],0,0) and terminal["physicalBothEof"] is True and terminal["stop"] is None
             and terminal["signal"] is None and terminal["releaseMembers"]==config["releaseMembers"]
             and terminal["runtimeInventorySha256"]==config["runtimeInventorySha256"])
        need(envelope.read_at(fd,"intent.json",4096)==wire(intent("fit",prior_key,prior["planSha256"],auth_sha)))
        prior_native=envelope.read_at(fd,"native-input.json",ROLE_LIMIT)
        old_observer=envelope.read_at(fd,"observer.json",ROLE_LIMIT)
        protocol=envelope.read_at(fd,"policy-contract.json",ROLE_LIMIT)
        for raw,ref in ((prior_native,prior["nativeInput"]),(old_observer,prior["observationReceipts"]),(protocol,prior["protocol"])):
            need(len(raw)==ref["bytes"] and sha(raw)==ref["sha256"])
        need(sha(prior_native)==terminal["nativeInputSha256"])
        report=envelope.read_at(fd,"native.stdout",REPORT_LIMIT)
        err=envelope.read_at(fd,"native.stderr",4096,empty=True)
        need(len(report)==terminal["stdoutBytes"] and sha(report)==terminal["stdoutSha256"] and
             not err and int_(terminal["stderrBytes"],0,0) and sha(err)==terminal["stderrSha256"])
        form=normalized(prior_native,ids,clock)
        observer(old_observer,ids,clock,form)
        dec=fit_decision(native_rows(report,prior_native,form))
        need(dec is not None and b==wire(fit_seal(prior_key,prior,auth_sha,protocol,prior_native,old_observer,dec,form,terminal)))
        family.safe_dir(saved,fd)
    return dec["selectedPolicy"], {v for k,v in form[2].items() if k!="neutral-pad"}


def test(config, auth_sha, key, plan_sha, fit_pin, terminal_pin, audit, owned):
    plan,n_name,gate,ids,clock=registration("test",key,plan_sha,audit)
    policy, prior=read_prior_fit(plan,gate,config,auth_sha,fit_pin,terminal_pin,audit)
    out=state(config,"test",key)
    with family.new_bundle(out) as fd:
        save(out,fd,"intent.json",wire(intent("test",key,plan_sha,auth_sha,fit_pin)))
        if ids:
            source=read_role(plan["nativeInput"],n_name,audit)
            form=normalized(source,ids,clock)
            need(not {v for k,v in form[2].items() if k!="neutral-pad"} & prior,"developmentEvidenceAlias")
            save(out,fd,"native-input.json",source)
            output, terminal=retain_run(out,fd,config,source,audit,owned)
            rows=native_rows(output,source,form)
            terminal_pin=sha(wire(terminal))
        else:
            rows={}; terminal_pin=None
        view=evaluation(rows,policy)
        kind=("declaredEmpty" if not ids else
              "completedWithHeld" if any(r["selected"]["held"] for r in view["windows"]) else "completed")
        body=dict(schemaVersion=1,kind="privateMatchedSyntheticFold",profile=PROFILE,case=key,fold=plan["fold"],
                  planSha256=plan_sha,fitSealSha256=fit_pin,selectedPolicy=policy,nativeTerminalSha256=terminal_pin,
                  heldOutPublicAuthoredFixture=True,blindHoldout=False,performanceClaim=False,authority=False,**view)
        receipt=wire(body)
        save(out,fd,"test-result.json",receipt)
    return dict(status=kind,testResultSha256=sha(receipt),selectedPolicy=policy,**view)


def main(argv):
    audit=[]
    owned=dict(nativeInvocationAttempted=False,nativeWaitObserved=False)
    key=None
    try:
        need(sys.flags.isolated and sys.dont_write_bytecode and not sys.flags.optimize and sys.platform=="linux",
             "closedRuntimeRequired")
        network_denied()
        need(len(argv) in (5,7) and argv[0] in ("fit","test") and ((len(argv)==5)==(argv[0]=="fit")))
        phase,path,auth_sha,key,plan_sha=argv[:5]
        need(tag(key) and pin(plan_sha) and pin(auth_sha))
        config=authority(path,auth_sha)
        action=fit if phase=="fit" else test
        result=action(config,auth_sha,key,plan_sha,*argv[5:],audit,owned)
        code=0
    except Refusal as exc:
        result=dict(status=str(exc));code=1
    except (OSError,ValueError,KeyError,IndexError,TypeError,ArithmeticError,RuntimeError):
        # Never echo parser paths/child diagnostics/inputs on this channel.
        result=dict(status="unavailableOrSpent");code=1
    sys.stdout.buffer.write(wire(dict(case=key,profile=PROFILE,syntheticOnly=True,
                                     marketPerformanceClaim=False,roleOpenAttempts=audit,**owned,**result)))
    return code


if __name__=="__main__":
    raise SystemExit(main(sys.argv[1:]))
