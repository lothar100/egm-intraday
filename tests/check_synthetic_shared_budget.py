#!/usr/bin/env python3
"""Focused sealed shared-budget proof. Product never consumes these oracles."""
import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

host, product, witness, disposable, dest = sys.argv[1:]
out = Path(dest)
out.mkdir(mode=0o700)
root = Path(__file__).resolve().parents[1]
fx = root / "fixtures/synthetic-shared-budget-v1"
test = root / "tests/shared_budget_literal"


def need(ok, detail):
    if not ok:
        raise AssertionError(detail)


def hash_bytes(data):
    return sha256(data).hexdigest()


def manifest(path, base, pin, expected):
    raw = path.read_bytes()
    need(hash_bytes(raw) == pin and raw.endswith(b"\n"), path)
    found = {}
    for line in raw.decode("ascii").splitlines():
        name, length, digest = line.split("\t")
        target = base / name
        data = target.read_bytes()
        need(name not in found and len(data) == int(length) and hash_bytes(data) == digest, name)
        found[name] = (target, data, digest)
    need(len(found) == expected, path)
    return found


inputs = manifest(fx / "manifest.tsv", fx / "roles",
                  "7ab2eb84059535a2e835000244c844dc977b3b55b154a4f705a4fb3430146df8", 48)
negative = manifest(test / "negative-manifest.tsv", test / "negative",
                    "967dc055daa90a39ca24d3f2e573c53068c8b535c297769931b333365545018e", 43)
oracle = manifest(test / "oracle-manifest.tsv", test / "oracle",
                  "0d91949cd4a09e5868b7df1d3c40e4643b760d4aad820c482a135e05527e5b4e", 10)


def table(name):
    return list(csv.DictReader(StringIO(oracle[name + ".tsv"][1].decode("ascii")), delimiter="\t"))


def int_or_none(value):
    return None if value == "null" else int(value)


def line_number(line):
    need(type(line) is str and line.endswith("\n") and line.count("\n") == 1, "raw single LF")
    return json.loads(line, parse_float=Decimal)


def call(tag, dll, args, rc=0, stderr=b""):
    p = subprocess.run([host, dll, *map(str, args)], capture_output=True, timeout=30, check=False)
    for suffix, data in (("stdout", p.stdout), ("stderr", p.stderr), ("status", f"{p.returncode}\n".encode("ascii"))):
        (out / (tag + "." + suffix)).write_bytes(data)
    need((p.returncode, p.stderr) == (rc, stderr), (tag, p.returncode, p.stderr))
    return p.stdout


def cli_args(plan, roles):
    actual = json.loads(plan[1])
    need(len(actual["roles"]) == len(roles) == 17 and len({r["role"] for r in actual["roles"]}) == 17, "17 external payloads")
    argv = []
    for row in actual["roles"]:
        path, data, sha = roles[row["role"]]
        need(row["bytes"] == len(data) and row["sha256"] == sha, row)
        argv.extend((path, sha))
    return [*argv, plan[0], plan[2]]


def receipt(order, quantity):
    return dict(orderId=order, side="buy", original=quantity, filled=0, canceled=0,
                outstanding=quantity, lifecycle="open", cancelPending=False)


def inspect_native_action(row, expected, qty):
    w = receipt(expected["order"], qty)
    need(type(row["units"]) is int and row == dict(schemaVersion=1, kind="action", index=1,
         line=2, quoteResult="ready", type="submit", id=expected["nativeSubmitId"], orderId=expected["order"],
         side="buy", units=qty, outcome="accepted", reason=None, originalIndex=None, fill=None, order=w, position=0), row)
    return w


def complete(value, quote_pin, expected_order):
    count = int(expected_order is not None)
    need(value == dict(schemaVersion=1, kind="complete", index=count + 1, quoteSha256=quote_pin, maxQuoteAgeMs=250,
                      quoteCount=4, actionCount=count, fillCount=0, position=0,
                      workingOrderId=expected_order["orderId"] if expected_order is not None else None,
                      orders=[expected_order] if expected_order is not None else []), value)


def expected_edges(edge, known):
    result = []

    def add(kind, participant, cut, ident=None):
        result.append(dict(kind=kind, participant=participant, cut=cut, action=ident))

    if known:
        for p in "AB":
            add("construct", p, 0)
    for cut in range(1, 5):
        if known:
            for p in "AB":
                add("quote", p, cut)
        if cut == 2:
            for p in "AB":
                add("consume", p, 2, "SB-INTENT-" + p)
            if known:
                for p in "AB":
                    add("evaluate", p, 2, "SB-INTENT-" + p)
                    if p in edge["nativeApplyC2"].split(","):
                        add("apply", p, 2, "SB-SUBMIT-" + p)
        if cut == 3:
            for p in "BA":
                add("replay", p, 3, "SB-INTENT-" + p)
    if known:
        for p in "AB":
            add("complete", p, 4)
    return result


def budget(committed, remaining):
    return dict(committedCents=committed, remainingCents=remaining)


result_rows = {r["profile"]: r for r in table("cohort-results")}
size_rows = {r["profile"]: r for r in table("evaluated-size-and-held")}
edge_rows = {r["profile"]: r for r in table("physical-edge-order")}
bindings = {r["participant"]: r for r in table("receipt-binding")}
lf = {(r["capture"], int(r["physicalLine"])): r for r in table("physical-quote-lf")}
roster = {}
seen_by_case = {}
all_edges = []
joins = 0
for row in inputs["plan-roster.tsv"][1].decode("ascii").splitlines():
    profile, plan_pin, *mapping = row.split("\t")
    aliases = dict(x.split("=", 1) for x in mapping)
    physical_roles = {role: inputs[path] for role, path in aliases.items()}
    plan = inputs["plans/" + profile]
    roster[profile] = (plan, physical_roles)
    need(plan[2] == plan_pin, profile)
    args = cli_args(plan, physical_roles)
    raw = call(profile + ".public", product, ["rehearse-shared-budget", *args])
    m = json.loads(call(profile + ".measured", witness, ["measured", product, *args]))
    need(m["report"].encode("ascii") == raw, (profile, "same actual public output"))
    r = line_number(raw.decode("ascii"))
    known = result_rows[profile]["knownGlobal"] == "true"
    counts = size_rows[profile]
    expect = result_rows[profile]
    edge = edge_rows[profile]
    need(m["edges"] == expected_edges(edge, known), (profile, "physical native dispatch/closure"))
    all_edges.extend(m["edges"])
    need(r["schemaVersion"] == 1 and r["domain"] == "egm-synthetic-shared-budget-v1/result" and
         r["profile"] == profile and r["syntheticOnly"] is True and r["executionAuthority"] is False, profile)
    cap = int(expect["budget"])
    need(r["authorizedCeilingCents"] == cap and r["budgetStatus"] == ("known" if known else expect["localA"]), r)
    frames = r["cuts"]
    need([v["physicalCut"] for v in frames] == [1, 2, 3, 4] and
         [v["terminal"] for v in frames] == [False, False, False, True], frames)
    fr_lines = physical_roles["frontiers"][1].splitlines(keepends=True)
    original = {}
    for cut, (frame, joined) in enumerate(zip(frames, fr_lines), 1):
        jj = json.loads(joined)
        need(jj["physicalCut"] == cut and jj["decisionReceiptOffsetTicks"] == frame["receiverOffsetTicks"], profile)
        for i, p in enumerate("AB"):
            quote_raw = physical_roles[p + "/quotes"][1].splitlines(keepends=True)[cut-1]
            vv = lf[aliases[p + "/quotes"], cut]
            q = json.loads(quote_raw, parse_float=Decimal)
            own_quote = jj["quotes"][i]
            need(hash_bytes(quote_raw) == vv["sha256ExactLineWithLF"] == own_quote["rawQuoteLfSha256"] and
                 own_quote["participant"] == p and own_quote["physicalQuoteLine"] == int(vv["logicalSequence"]) == cut and
                 own_quote["market"]["instrument"] == q["instrument"] and own_quote["market"]["quoteSource"] == q["source"] and
                 vv["utcEvent"] == q["eventAtUtc"] and vv["utcReceipt"] == q["receivedAtUtc"] and
                 int(q["receivedAtUtc"][-8:-1]) == frame["receiverOffsetTicks"] and q["marketStatus"] == vv["status"], (profile, p, cut))
            joins += 1
            if known:
                box = frame["books"][i]
                need(box["participant"] == p and box["quote"] == dict(result=vv["nativeAudit"],
                     event=int(vv["utcEvent"][-8:-1]), receiver=frame["receiverOffsetTicks"], bidCents=98, askCents=100,
                     rawLfSha256=vv["sha256ExactLineWithLF"]), box)
            else:
                need(frame["books"] is None and frame["snapshot"] is None, frame)

    no_apply, before_a, before_b = {}, None, None
    first = frames[1]
    expected_arrival = ["A", "B"] if profile == "arrival-permuted" else ["B", "A"]
    need(first["firstArrival"] == expected_arrival and
         [d["participant"] for d in first["decisions"]] == list("AB"), profile)
    final_expected = None if not known else budget(int(expect["finalCommitted"]), int(expect["finalRoom"]))
    for i, (p, dec) in enumerate(zip("AB", first["decisions"])):
        prior = 0 if p == "A" else int_or_none(expect["grossAfterA"])
        after = int_or_none(expect["grossAfterA"] if p == "A" else expect["finalCommitted"])
        observed = expect["localA"] if p == "A" else expect["BResult"]
        need(dec["intentId"] == bindings[p]["intent"] and dec["disposition"] == observed and
             dec["budgetBefore"] == (budget(prior, cap-prior) if prior is not None and known else None) and
             dec["budgetAfter"] == (budget(after, cap-after) if after is not None else None), (profile, p, dec))
        original[p] = dict(participant=p, intentId=dec["intentId"], originalCut=2, originalDisposition=observed)
        evaluated = int_or_none(counts[p + "ComputedUnits"])
        approved = int_or_none(counts[p + "ApprovedLimit"])
        need(approved == dec["approvedLimitCents"], (profile, p, "authorized limit"))
        if evaluated is not None:
            ar = dec["arithmetic"]
            need(ar["status"] == "exact" and ar["roundedUnits"] == str(evaluated), dec)
            if p == "B":
                need(ar["binders"] == counts["BBindingTerms"].split(","), dec)
            else:
                need(ar["binders"] == ["notional"], dec)
            need([v["name"] for v in ar["bounds"]] == ["risk","notional","buyingPower","participation","sharedWorkingBudget"] and
                 ar["bounds"][-1] == dict(name="sharedWorkingBudget", numerator=str(cap-prior), denominator=str(approved)), ar)
            nom = int(counts[p + "GridNominal"])
            grid = dec["grid"]
            need(grid["units"] == evaluated and grid["exactOrderNominalCents"] == nom == evaluated * approved and
                 grid["askValuedCents"] == evaluated*100 and grid["validLimitTick"] and grid["validQuantityStep"] and
                 grid["capOk"] and grid["localCeilingOk"] and grid["askPermitted"] and
                 grid["minOk"] is (observed != "belowMinimumOrderValue"), grid)
        else:
            need(dec["grid"] is None and (dec["arithmetic"] is None or dec["arithmetic"]["roundedUnits"] is None), dec)
        if known and observed != "quoteUnavailable":
            g = dec["gates"]
            exp_gate = next(row for row in table("typed-gates-at-C2") if row["participant"] == p and row["context"] == "Ready")
            need([g[k]["state"] for k in ("membership","calendar","prints")] == [exp_gate[k] for k in ("membership","calendar","prints")], g)
            gp = g["prints"]
            need((gp["lower"],gp["upper"],gp["count"],gp["lots"]) ==
                 tuple(int(exp_gate[k]) for k in ("lookbackLowerExclusive","lookbackUpperInclusive","printCount","lots")), gp)
        else:
            need(dec["gates"] is None, dec)
        work = None
        if observed == "admitted":
            e, t = dec["native"], dec["acceptedTerms"]
            work = inspect_native_action(line_number(e["ledgerLine"]), bindings[p], evaluated)
            cq = first["books"][i]["quote"]
            need(e["participant"] == p and e["order"] == work and e["heldUnits"] == 0 and e["reservedBuyUnits"] == evaluated and
                 t["participant"] == p and t["owner"]["owner"] == bindings[p]["owner"] and t["order"] ==
                 dict(orderId=bindings[p]["order"], generation=int(bindings[p]["generation"])) and
                 t["actualSubmitId"] == bindings[p]["nativeSubmitId"] and t["authorityId"] == bindings[p]["authority"] and
                 t["intentId"] == bindings[p]["intent"] and t["units"] == evaluated and t["immutableLimitCents"] == approved and
                 t["physicalCut"] == 2 and t["receiptOffsetTicks"] == 3200000 and t["eventOffsetTicks"] == cq["event"] and
                 t["quoteLfSha256"] == cq["rawLfSha256"], dec)
        else:
            need(dec["native"] is None and dec["acceptedTerms"] is None, dec)
        if known:
            terminal = r["nativeBooks"][i]
            actual = terminal["current"]
            inspected = first["books"][i]["current"]
            need(terminal["participant"] == p and inspected == actual and
                 all(v["books"][i]["current"] == actual for v in frames[1:]), (profile, p))
            need(actual["working"] == work and actual["heldUnits"] == 0 and actual["acceptedTerms"] == dec["acceptedTerms"] and
                 actual["committedCents"] == (0 if work is None else work["outstanding"] * approved), actual)
            complete(line_number(terminal["nativeCompleteLine"]), physical_roles[p + "/quotes"][2], work)
        else:
            need(r["nativeBooks"] is None, r)
    need(r["finalBudget"] == final_expected and all(v["snapshot"] == final_expected for v in frames[1:]), r)
    need(frames[2]["replays"] == [original[p] for p in "BA"] and
         all(not v["replays"] for i,v in enumerate(frames) if i != 2), r)
    need(all(not v["decisions"] for i,v in enumerate(frames) if i != 1), r)
    seen_by_case[profile] = r

need(len(seen_by_case) == 12 and joins == 96, (len(seen_by_case), joins))
for name, want in {"construct":20,"quote":80,"apply":15,"complete":20,"control":0,"consume":24,"replay":24,"evaluate":20}.items():
    need(sum(e["kind"] == name for e in all_edges) == want, name)
norm = lambda r: (r["nativeBooks"], r["finalBudget"], r["cuts"][1]["decisions"], r["cuts"][2]["replays"])
need(norm(seen_by_case["equal-at-min"]) == norm(seen_by_case["arrival-permuted"]), "rank not arrival")

for row in table("detached-native-positives"):
    fixture = json.loads(inputs["detached/" + row["name"]][1])
    book = fixture["participant"]
    qpath, quote, digest = inputs[book + "/quotes/current"]
    need(fixture["testOnly"] is True and fixture["encodedNativeLimit"] is False and fixture["quoteSha256"] == digest and
         hash_bytes(quote.splitlines(keepends=True)[1]) == fixture["rawQuoteLfSha256"] and fixture["nativeCap"] == 18 and
         fixture["physicalCut"] == 2 and fixture["receiptOffsetTicks"] == 3200000 and
         fixture["independentLabelApprovedLimitCents"] == int(row["labelLimit"]), fixture)
    c = fixture["command"]
    path = out / (row["name"] + ".native-scenario.json")
    path.write_text(json.dumps(dict(schemaVersion=1, quoteSha256=digest, actions=[c])) + "\n", encoding="ascii")
    rs = call(row["name"], disposable, [qpath, path]).decode("ascii").splitlines(keepends=True)
    need(len(rs) == 2, row["name"])
    ordered = inspect_native_action(line_number(rs[0]), dict(order=c["orderId"], nativeSubmitId=c["id"]), int(row["leaves"]))
    complete(line_number(rs[1]), digest, ordered)

bad = [json.loads(r) for r in negative["cases/index.json"][1].splitlines()]
need([b["case"] for b in bad] == [w["case"] for w in table("malformed-actual-edge-oracle")], "malformed roster")
refusal = negative["cases/expected-stderr.txt"][1]
for case in bad:
    tag = case["case"]
    pp = negative[case["planPath"]]
    need(pp[2] == case["planSha256"], tag)
    rr = roster["equal-at-min"][1].copy()
    for ent in case["replacementRoles"]:
        role = negative[ent["path"]]
        need((len(role[1]), role[2]) == (ent["bytes"], ent["sha256"]), ent)
        rr[ent["role"]] = role
    args = cli_args(pp, rr)
    raw = call("bad." + tag + ".public", product, ["rehearse-shared-budget", *args], 2, refusal)
    need(raw == b"", (tag, "outer output"))
    semantic = json.loads(call("bad." + tag + ".actual", witness, ["semantic-rebound", product, *args], 2))
    need(semantic == dict(edges=[], report=None), (tag, semantic))

print("Shared budget exact focused PASS: 12 profiles, 96 joins, 80 observed quotes, 15 actual accepted applies, 0 fills, 20 completes; four detached native controls, 20 malformed actual zero-before-construction and no output.")
