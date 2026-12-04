"""Explain recorded synthetic paper exceptions without opening any authority."""

import sys
sys.dont_write_bytecode = True

from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import stat

QUOTE = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"
ISSUE = "Paper exception evidence unavailable. No historical view was produced."
UTC = "2026-01-05T14:30:"
PROFILE = "sealed-account-entry-gate-v1"
# Independently authored from the pinned physical tape and verify_quotes' gate
# oracle. Repeated sequence and receipt are intentional; physical line is identity.
QUOTES = (
    (1,"00.1","snapshotRequired",None,None),
    (2,"00.2","ready","100.0","100.02"),
    (3,"00.3","ready","100.01","100.03"),
    (3,"00.35","duplicate",None,None),
    (3,"00.35","sequenceConflict",None,None),
    (4,"00.4","snapshotRequired",None,None),
    (5,"00.5","ready","100.03","100.05"),
    (7,"00.7","sequenceGap",None,None),
    (6,"00.75","outOfOrder",None,None),
    (8,"00.8","snapshotRequired",None,None),
    (9,"00.9","marketHalted",None,None),
    (10,"01","snapshotRequired",None,None),
    (11,"01.1","ready","100.07","100.09"),
    (12,"01.2","staleQuote",None,None),
    (13,"01.3","invalidPrices",None,None),
    (14,"01.4","marketStatusUnknown",None,None),
    (15,"01.4","staleQuote",None,None),
    (16,"01.4","ready","100.09","100.11"),
    (17,"01.4","ready","100.1","100.12"),
    (18,"01.4","sourceTimeRegression",None,None),
    (19,"01.7","futureQuote",None,None),
    (20,"01.8","marketClosed",None,None),
    (21,"01.9","ready","100.09","100.12"),
)
# Order and planned input from the independently pinned scenario. A planned
# quantity says nothing about native admission, especially in frozen arms.
ACTIONS = (
    (2,"C0","X","submit","buy",5), (2,"C1","B","submit","buy",4),
    (3,"F1","B","fill",None,2), (4,"C2","B","requestCancel",None,None),
    (7,"F2","B","fill",None,1), (8,"A1","B","confirmCancel",None,None),
    (13,"C4","Z","submit","buy",1), (14,"C7","Z","requestCancel",None,None),
    (15,"A7","Z","confirmCancel",None,None), (18,"C5","S","submit","sell",3),
    (23,"F4","S","fill",None,3),
)
ARM_EXPECTATIONS = (
    ("match-early","matched",2,"B","buy",2),
    ("other-id-early","mismatch",2,"OTHER","buy",2),
    ("other-side-early","mismatch",2,"B","sell",2),
    ("other-leaves-early","mismatch",2,"B","buy",1),
    ("other-held-early","mismatch",3,"B","buy",2),
    ("unknown-early","unknown",None,None,None,None),
)
ARMS = tuple(row[0] for row in ARM_EXPECTATIONS)
LIMITS = (128 << 10, 64 << 10)


def require(test):
    if not test:
        raise ValueError(ISSUE)


def pin(raw):
    return re.fullmatch(r"[a-f0-9]{64}", raw) is not None


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def identity(item):
    return item.st_dev,item.st_ino,item.st_mode,item.st_uid,item.st_gid,item.st_size,item.st_mtime_ns,item.st_ctime_ns


def capture(path, expected, limit):
    require(pin(expected))
    if not path.is_absolute():
        path = Path.cwd() / path
    require(path.anchor == "/" and bool(path.name) and ".." not in path.parts and len(path.parts) <= 128)
    folder = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    parent = os.open("/", folder)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, folder, dir_fd=parent)
            os.close(parent)
            parent = child
        named = os.stat(path.name,dir_fd=parent,follow_symlinks=False)
        require(stat.S_ISREG(named.st_mode) and 0 < named.st_size <= limit)
        file = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        with os.fdopen(file,"rb") as stream:
            head = os.fstat(file)
            require(stat.S_ISREG(head.st_mode) and identity(head) == identity(named))
            raw = stream.read(limit + 1)
            require(len(raw) == head.st_size and identity(os.fstat(file)) == identity(head) ==
                    identity(os.stat(path.name,dir_fd=parent,follow_symlinks=False)))
        require(sha(raw) == expected)
        return raw
    finally:
        os.close(parent)


def decode(raw):
    # Bound JSON depth before recursion and reject numeric exponents and giant
    # literals before int/Decimal conversion. Structural validation below pins
    # every scalar and bounds the number of rows in the served profile.
    require(raw.endswith(b"\n") and raw.count(b"\n") == 1)
    state = depth = string_bytes = tokens = 0
    for b in raw:
        if state:
            string_bytes += 1
            require(string_bytes <= 256)
            if state == 2:
                state = 1
            elif b == 34:
                state = 0
            elif b == 92:
                state = 2
        elif b == 34:
            state = 1
            string_bytes = 0
            tokens += 1
        elif b in (91,123):
            depth += 1
            tokens += 1
            require(depth <= 16)
        elif b in (93,125,44,58):
            tokens += 1
            if b in (93,125):
                depth -= 1
                require(depth >= 0)
        require(tokens <= 18000)
    require(depth == state == 0)
    def pairs(items):
        obj = dict(items)
        require(len(obj) == len(items))
        return obj
    def integer(value):
        require(len(value) <= 10)
        return int(value)
    def decimal(value):
        require(re.fullmatch(r"-?[0-9]{1,9}\.[0-9]{1,8}",value) is not None)
        return Decimal(value)
    def constant(_):
        raise ValueError(ISSUE)
    return json.loads(raw.decode("ascii"), object_pairs_hook=pairs, parse_int=integer, parse_float=decimal,
                      parse_constant=constant)


def identical(value, expected):
    if type(value) is not type(expected):
        return False
    if type(expected) is dict:
        return value.keys() == expected.keys() and all(identical(value[k],v) for k,v in expected.items())
    if type(expected) is list:
        return len(value) == len(expected) and all(identical(a,b) for a,b in zip(value,expected,strict=True))
    return value == expected


def quote_rows():
    return [dict(line=i, sequence=seq, receivedAtUtc=UTC+receipt+"+00:00", result=result,
                 bid=Decimal(bid) if bid is not None else None, ask=Decimal(ask) if ask is not None else None)
            for i,(seq,receipt,result,bid,ask) in enumerate(QUOTES,1)]


def working(order, side, total, filled=0, pending=False):
    return dict(orderId=order,side=side,original=total,filled=filled,canceled=0,
                outstanding=total-filled,lifecycle="partial" if filled else "open",cancelPending=pending)


def state(mode, held, order=None):
    return dict(entryControl=mode,heldUnits=held,workingOrder=order)


def account(cursor, source, receipt, held, orders):
    return dict(cursor=cursor,sourceTick=source,originalReceivedTick=receipt,heldUnits=held,workingOrders=orders)


def cap(held, passed):
    return dict(heldBefore=held,reservedBuyBefore=0,cap=4,passed=passed)


def expected_arm(spec, quotes):
    name,comparison,held,order,side,leaves = spec
    normal = comparison == "matched"
    mode = "open" if normal else "paused"
    frozen = None if normal else comparison
    genesis = state("open",0)
    first_open = state("open",0,working("B","buy",4))
    f1 = state("open",2,working("B","buy",4,2))
    first_after = state(mode,2,f1["workingOrder"])
    b_pending = state(mode,2,working("B","buy",4,2,True))
    f2 = state(mode,3,working("B","buy",4,3,True))
    b_gone = state(mode,3)
    z_open = state(mode,3,working("Z","buy",1)) if normal else b_gone
    z_pending = state(mode,3,working("Z","buy",1,pending=True)) if normal else b_gone
    s_open = state(mode,3,working("S","sell",3))
    ending = state(mode,0)
    observed = (None if held is None else
                account(10,3001,3005,held,[dict(id=order,side=side,leaves=leaves)]))
    differences = (["heldUnits"] if name == "other-held-early" else
                   ["workingOrderSet"] if comparison == "mismatch" else [])
    checks = [
        dict(case=name,cutTick=3010,lastPhysicalQuoteLine=3,placement="afterActionsBeforeNextPhysicalQuote",
             streamHighWater=12 if observed is None else 10,accountCurrent=observed,nativeBefore=f1,
             comparison=comparison,differences=differences,nativeControlDisposition=None if normal else "workingOrderUnchanged",
             nativeAfter=first_after,firstEntryFreeze=frozen),
        dict(case="match-later",cutTick=11000,lastPhysicalQuoteLine=13,placement="beforeActionsAtQuote",
             streamHighWater=20,accountCurrent=account(20,10994,10999,3,[]),nativeBefore=b_gone,
             comparison="matched",differences=[],nativeControlDisposition=None,nativeAfter=b_gone,
             firstEntryFreeze=frozen),
    ]
    transitions = [(genesis,genesis),(genesis,first_open),(first_open,f1),(first_after,b_pending),
                   (b_pending,f2),(f2,b_gone),(b_gone,z_open),(z_open,z_pending),(z_pending,b_gone),
                   (b_gone,s_open),(s_open,ending)]
    actions = []
    ordinal = 0
    fill_count = 0
    for i, ((line,key,order_id,kind,_,units),(before,after)) in enumerate(zip(ACTIONS,transitions,strict=True),1):
        absent = not normal and i in (7,8,9)
        if not absent:
            ordinal += 1
        reason = ("potentialUnitCap" if i == 1 else
                  "fixtureEntryFrozen" if absent and i == 7 else "candidateOrderNeverAdmitted" if absent else None)
        fill = None
        if kind == "fill":
            side = "sell" if key == "F4" else "buy"
            fill = dict(id=key,orderId=order_id,side=side,units=units,price=quotes[line-1]["ask" if side=="buy" else "bid"])
            fill_count += 1
        unit = cap(0,i==2) if i in (1,2) else cap(3,True) if i==7 and normal else None
        actions.append(dict(sealedOrdinal=i,nativeOrdinal=None if absent else ordinal,physicalLine=line,id=key,
                            orderId=order_id,type=kind,disposition="notDispatched" if absent else "rejected" if reason else "accepted",
                            reason=reason,unitCap=unit,fill=fill,before=before,after=after))
    return dict(name=name,comparisons=checks,actions=actions,nativeActions=ordinal,nativeFills=fill_count,
                terminal=ending,firstEntryFreeze=frozen)


def validated(gate, receipt):
    quotes = quote_rows()
    expected_receipt = dict(schemaVersion=1,kind="recordedQuoteChartReceipt",quoteSha256=QUOTE,maxQuoteAgeMs=250,
                            source="synthetic",instrument="DEMO",rows=quotes)
    require(identical(receipt,expected_receipt))
    expected_gate = dict(schemaVersion=1,kind="sealedSyntheticAccountEntryGate",syntheticOnly=True,
        quoteSource="synthetic",observationSource="recorded-account-observer-fixture",account="PAPER-DEMO",
        instrument="DEMO",observationEpoch="fixture-epoch-v1",clockOriginUtc="2026-01-05T14:30:00Z",
        clockTickNanoseconds=100000,maxQuoteAgeMs=250,maxPotentialUnits=4,quoteSha256=QUOTE,
        scenarioSha256="c7af1284e516f2f2034d3dd433faf7f238ba1ffe4f8b8dd99417df831d66b36c",
        policySha256="92c268e8e25b81f93fc03c419dfd4888760ca0e57abe02a69493e99f062df865",
        observationsSha256="7c108d65ff8e8294a1505f1004cc8ac7999544ba1b77006a016d54024737f159",
        actualAccountAuthorityVerified=False,accountObservationsAreNotOrderInstructions=True,
        seededBuyIsSharedFixtureHistory=True,automaticReopen=False,
        arms=[expected_arm(spec,quotes) for spec in ARM_EXPECTATIONS])
    require(identical(gate,expected_gate))
    # Serve the captured records, not replacements synthesized by the validator.
    return gate, receipt["rows"]


def reserved(native):
    order = native["workingOrder"]
    return order["outstanding"] if order is not None and order["side"] == "buy" else 0


def transition(native):
    return dict(**native,reservedBuyUnits=reserved(native))


def comparison_event(row):
    account_now = row["accountCurrent"]
    return dict(category="accountComparison",physicalLine=row["lastPhysicalQuoteLine"],
                phase="afterActions" if row["cutTick"] == 3010 else "beforeActions",
                followsActionId="F1" if row["cutTick"] == 3010 else None,
                precedesActionId="C4" if row["cutTick"] == 11000 else None,
                evidence=row, nativeBefore=transition(row["nativeBefore"]),nativeAfter=transition(row["nativeAfter"]),
                accountCurrentRecorded=account_now is not None)


def action_event(row, planned, baseline):
    _,key,_,_,side,units = planned
    primary = row["reason"] if row["reason"] else row["type"]
    result = dict(category="sealedAction",phase="action",physicalLine=row["physicalLine"],actionId=key,
                  orderId=row["orderId"],sealedOrdinal=row["sealedOrdinal"],nativeApplyOrdinal=row["nativeOrdinal"],
                  actionType=row["type"],disposition=row["disposition"],reason=row["reason"],primary=primary,
                  fixturePlannedSide=side,fixturePlannedUnits=units,unitCap=row["unitCap"],simulatedFill=row["fill"],
                  nativeBefore=transition(row["before"]),nativeAfter=transition(row["after"]))
    if key == "C4" and baseline is not None:
        result["sameSealedSlotInMatchEarly"] = dict(arm="match-early",actionId="C4",
            sealedOrdinal=baseline["sealedOrdinal"],disposition=baseline["disposition"],
            nativeApplyOrdinal=baseline["nativeOrdinal"],simulatedFill=baseline["fill"])
    return result


def reviewed(gate, quotes, arm_name, gate_pin, quote_pin, action=None, line=None):
    arm = next(a for a in gate["arms"] if a["name"] == arm_name)
    baseline = gate["arms"][0]["actions"][6] if arm_name != "match-early" else None
    phases = ("beforeActions","action","afterActions")
    comparisons = [comparison_event(row) for row in arm["comparisons"]]
    actions = [action_event(row,planned,baseline) for row,planned in zip(arm["actions"],ACTIONS,strict=True)]
    if action is not None:
        selected = next(row for row in actions if row["actionId"] == action)
        linked = comparisons if action in ("C4","C7","A7") else [
            comparison for comparison in comparisons if comparison["physicalLine"] == selected["physicalLine"]]
        events = [selected,*linked]
    elif line is not None:
        events = [row for row in (*comparisons,*actions) if row["physicalLine"] == line]
    else:
        events = [*comparisons,*[row for row in actions if row["actionId"] != "C1"]]
    events.sort(key=lambda row:(row["physicalLine"],phases.index(row["phase"]),row.get("sealedOrdinal",0)))
    lines = [line] if line is not None else sorted({row["physicalLine"] for row in events})
    by_line = [dict(quote=quotes[n-1],chart="drawable" if quotes[n-1]["result"] == "ready" else "notDrawn",
                    events=[event for event in events if event["physicalLine"] == n]) for n in lines]
    last = arm["comparisons"][-1]
    return dict(schemaVersion=1,kind="paperExceptionReview",profile=PROFILE,historicalOnly=True,readOnly=True,
                binding="sameDeclaredQuoteTapeAndMarketScopeOnly",orderRunIdentityVerified=False,account=gate["account"],
                quoteSource=gate["quoteSource"],instrument=gate["instrument"],observationSource=gate["observationSource"],
                observationEpoch=gate["observationEpoch"],gateReportSha256=gate_pin,quoteReceiptSha256=quote_pin,
                quoteTapeSha256=gate["quoteSha256"],maxQuoteAgeMs=gate["maxQuoteAgeMs"],
                fixtureClockOriginUtc=gate["clockOriginUtc"],fixtureClockTickNanoseconds=gate["clockTickNanoseconds"],
                arm=arm_name,selection=dict(actionId=action,physicalLine=line),nativeApplyRows=arm["nativeActions"],
                nativeFillRows=arm["nativeFills"],firstEntryFreeze=arm["firstEntryFreeze"],
                lastAccountComparison=dict(physicalLine=last["lastPhysicalQuoteLine"],cutTick=last["cutTick"],
                                           placement=last["placement"],observed=last["accountCurrent"]),
                noLaterAccountComparisonInReport=True,historicalNativeTerminal=transition(arm["terminal"]),
                rows=by_line)


def price(value):
    return format(value,"f")


def order_words(order):
    if order is None:
        return "no working order"
    side = order["side"]
    return f"{order['orderId']} {side}, {order['outstanding']} leaves" + (
        ", cancel pending" if order["cancelPending"] else "")


def summary(native):
    return (f"{native['entryControl']}, held {native['heldUnits']}, reserved buy {native['reservedBuyUnits']}, "
            f"{order_words(native['workingOrder'])}")


def text_view(model):
    lines = [
        f"Historical synthetic paper exceptions | {model['account']}/{model['instrument']} | {model['arm']}",
        "The two captures agree on the declared quote tape and market scope. They do not attest a common order run or an event-time match.",
        f"This arm: {model['nativeApplyRows']} Native Apply rows; {model['nativeFillRows']} accepted simulated fills.",
    ]
    for row in model["rows"]:
        q = row["quote"]
        context = (f"drawable Bid {price(q['bid'])} / Ask {price(q['ask'])}" if row["chart"] == "drawable"
                   else "not drawn; no recorded Bid/Ask for display")
        lines.append(f"\nPhysical L{q['line']} | quote sequence {q['sequence']} | {q['result']} | {context}")
        lines.append(f"  Recorded quote receipt UTC: {q['receivedAtUtc']} (not an account event time).")
        if not row["events"]:
            lines.append("  No captured action or account comparison at this physical line.")
        for event in row["events"]:
            if event["category"] == "accountComparison":
                evidence = event["evidence"]
                when = "after F1 and before L4" if event["followsActionId"] else "before C4 at L13"
                lines.append(f"  Account comparison {when}: {evidence['comparison']}; fixture tick {evidence['cutTick']}, "
                             f"stream high-water {evidence['streamHighWater']}.")
                obs = evidence["accountCurrent"]
                if obs is None:
                    lines.append("    Account-current observation unavailable; the reason for absence is not recorded here.")
                else:
                    ws = ", ".join(f"{w['id']} {w['side']}, {w['leaves']} leaves" for w in obs["workingOrders"]) or "no working order"
                    lines.append(f"    Recorded account cursor {obs['cursor']}: held {obs['heldUnits']}; {ws}. "
                                 f"Source/receipt fixture ticks {obs['sourceTick']}/{obs['originalReceivedTick']}.")
                if evidence["differences"]:
                    labels = {"workingOrderSet":"working order set","heldUnits":"held units"}
                    lines.append("    Difference: "+", ".join(labels[d] for d in evidence["differences"])+".")
                if evidence["nativeControlDisposition"]:
                    lines.append("    The recorded Pause changed entry mode only; it did not cancel an order.")
                elif evidence["firstEntryFreeze"] and event["precedesActionId"]:
                    lines.append(f"    Later match did not clear the earlier {evidence['firstEntryFreeze']} freeze; entries stayed paused.")
            else:
                row_id = event["actionId"]
                n = event["nativeApplyOrdinal"]
                shown = event["disposition"]
                shown = "not dispatched" if shown == "notDispatched" else shown
                lines.append(f"  {row_id} / order {event['orderId']}: {event['actionType']} {shown} "
                             f"(sealed slot {event['sealedOrdinal']}; {'no native Apply' if n is None else 'native Apply '+str(n)}).")
                if event["reason"] == "fixtureEntryFrozen":
                    lines.append("    Entry remained frozen after the earlier recorded account exception; "
                                 "1 unit was planned by the sealed fixture, not submitted. Cap not evaluated; no fill.")
                elif event["reason"] == "candidateOrderNeverAdmitted":
                    lines.append("    Z was never admitted; no cancellation call was sent. The nearby quote verdict was not this disposition.")
                elif event["reason"] == "potentialUnitCap":
                    lines.append("    Native unit cap rejected the fixture's planned 5 units against cap 4; no fill.")
                elif event["simulatedFill"]:
                    fill = event["simulatedFill"]
                    side = "Ask" if fill["side"] == "buy" else "Bid"
                    lines.append(f"    Accepted simulated {fill['side']} fill: {fill['units']} at {side} {price(fill['price'])}.")
                elif event["actionType"] == "requestCancel":
                    lines.append("    Cancellation requested, not confirmed; the recorded leaves stayed reserved.")
                elif event["actionType"] == "confirmCancel":
                    lines.append("    Cancellation confirmed in the recorded native state; remaining buy reserve cleared.")
                elif event["actionType"] == "submit":
                    lines.append("    Submitted in the synthetic run; not a fill.")
                baseline = event.get("sameSealedSlotInMatchEarly")
                if baseline is not None:
                    lines.append("    Same sealed C4 slot in match-early: accepted one-unit submit, not a fill.")
            lines.append("    Native before: "+summary(event["nativeBefore"])+".")
            lines.append("    Native after: "+summary(event["nativeAfter"])+".")
    last = model["lastAccountComparison"]
    lines.extend([
        f"\nLast captured account comparison was L{last['physicalLine']} before C4: held {last['observed']['heldUnits']}, "
        "no working order. No later account comparison was captured here.",
        "Historical native terminal: "+summary(model["historicalNativeTerminal"])+".",
        "No current account exposure, brokerage flatness, protection, or permission to resume or shut down was established.",
    ])
    return "\n".join(lines)


def compare_arms(gate, selected_name, gate_pin, quote_pin):
    arms = {arm["name"]: arm for arm in gate["arms"]}
    selected, reference = arms[selected_name], arms["match-early"]

    def context(arm):
        return dict(name=arm["name"], observations=arm["comparisons"],
                    terminalNative=transition(arm["terminal"]), nativeApplyRows=arm["nativeActions"],
                    recordedFillRows=arm["nativeFills"])

    def outcome(row):
        return {k: row[k] for k in ("disposition", "reason", "nativeOrdinal", "unitCap", "fill")}

    slots = []
    keys = ("sealedOrdinal", "id", "orderId", "type", "physicalLine")
    for left, right, planned in zip(selected["actions"], reference["actions"], ACTIONS, strict=True):
        require(all(left[k] == right[k] for k in keys))
        slots.append(dict(**{k: left[k] for k in keys}, plannedSide=planned[4], plannedUnits=planned[5],
                          selected=outcome(left), reference=outcome(right),
                          dispositionDiffers=left["disposition"] != right["disposition"],
                          fillDiffers=left["fill"] != right["fill"]))
    return dict(schemaVersion=1, kind="paperExceptionArmComparison", historicalOnly=True, readOnly=True,
                binding="sameDeclaredQuoteTapeAndMarketScopeOnly", orderRunIdentityVerified=False,
                gateReportSha256=gate_pin, quoteReceiptSha256=quote_pin, quoteTapeSha256=gate["quoteSha256"],
                selected=context(selected), reference=context(reference), slots=slots)


def comparison_text(view):
    selected, reference = view["selected"], view["reference"]
    slots = view["slots"]
    different = [s["id"] for s in slots if s["dispositionDiffers"] or s["fillDiffers"]]
    lines = [f"Historical paper exceptions | {selected['name']} compared with {reference['name']}",
             f"Dispatch or fill differed at {len(different)} of {len(slots)} sealed slots: {', '.join(different)}.",
             "The recorded arms share a quote tape and market scope. A common order run or event-time match is unverified."]

    def describe(row):
        apply = row["nativeOrdinal"]
        where = "no native Apply" if apply is None else f"Apply {apply}"
        status = {"notDispatched": "not dispatched"}.get(row["disposition"], row["disposition"])
        reason = f" ({row['reason']})" if row["reason"] else ""
        fill = row["fill"]
        result = f"{fill['side']} fill {fill['units']} at {price(fill['price'])}" if fill else "no fill"
        return f"{status}{reason}, {where}, {result}"

    lines.extend(["", f"Sealed slot | {selected['name']} | {reference['name']}"])
    for slot in slots:
        planned = f" (planned {slot['plannedSide']} {slot['plannedUnits']})" if slot["plannedSide"] else ""
        lines.append(f"{slot['sealedOrdinal']:>2}. L{slot['physicalLine']} {slot['id']} / {slot['orderId']} "
                     f"{slot['type']}{planned} | {describe(slot['selected'])} | {describe(slot['reference'])}")
    for arm in (selected, reference):
        lines.extend(["", f"{arm['name']} | {arm['nativeApplyRows']} native Apply rows, "
                          f"{arm['recordedFillRows']} recorded fills"])
        for obs in arm["observations"]:
            placement = "after F1, before L4" if obs["placement"] == "afterActionsBeforeNextPhysicalQuote" else "before C4"
            account = obs["accountCurrent"]
            recorded = "account observation unavailable"
            if account is not None:
                orders = ", ".join(f"{w['id']} {w['side']}, {w['leaves']} leaves" for w in account["workingOrders"])
                recorded = f"account held {account['heldUnits']}, {orders or 'no working order'}"
            lines.append(f"L{obs['lastPhysicalQuoteLine']} {placement} (fixture tick {obs['cutTick']}) | "
                         f"{obs['comparison']} | {recorded} | entry control {obs['nativeAfter']['entryControl']}")
        lines.append(f"Historical native terminal | {summary(arm['terminalNative'])}")
    lines.append("The last recorded account comparison preceded C4. Current account state is unavailable.")
    return "\n".join(lines)


USAGE = """Usage: paper_exception_review.py --gate FILE --gate-sha256 PIN
       --quotes FILE --quote-sha256 PIN --arm ARM [--action ID | --line N | --compare-match-early] [--json]

ARM: match-early, other-id-early, other-side-early, other-leaves-early,
     other-held-early, unknown-early.
With no selector, print the historical exception inbox. Compare any other arm with match-early.
This reader needs exactly two independently pinned local captures. It does not run an engine.
"""
ARGUMENT_ISSUE = "Invalid paper exception review arguments. Use --help."


def parsed(args):
    # Deliberately static: no terminal size, locale, command discovery,
    # response file or path expansion while interpreting these flags.
    required = {"--gate","--gate-sha256","--quotes","--quote-sha256","--arm"}
    options = required | {"--action","--line","--compare-match-early","--json"}
    values = {}
    if len(args) > 13:
        raise ValueError(ARGUMENT_ISSUE)
    pos = 0
    while pos < len(args):
        key = args[pos]
        pos += 1
        if key not in options or key in values:
            raise ValueError(ARGUMENT_ISSUE)
        if key in ("--json","--compare-match-early"):
            values[key] = True
        else:
            if pos >= len(args) or not args[pos] or args[pos].startswith("--"):
                raise ValueError(ARGUMENT_ISSUE)
            values[key] = args[pos]
            pos += 1
    action, line = values.get("--action"), values.get("--line")
    if (not required <= values.keys() or values["--arm"] not in ARMS or
            "--compare-match-early" in values and (action or line or values["--arm"] == "match-early") or
            action is not None and (line is not None or action not in {row[1] for row in ACTIONS}) or
            line is not None and line not in {str(n) for n in range(1,len(QUOTES)+1)}):
        raise ValueError(ARGUMENT_ISSUE)
    return values


def main():
    if sys.argv[1:] in (["--help"],["-h"]):
        print(USAGE,end="")
        return 0
    try:
        args = parsed(sys.argv[1:])
    except ValueError:
        print(ARGUMENT_ISSUE,file=sys.stderr)
        return 2
    try:
        gp,qp = args["--gate-sha256"],args["--quote-sha256"]
        before = capture(Path(args["--gate"]),gp,LIMITS[0])
        market = capture(Path(args["--quotes"]),qp,LIMITS[1])
        gate,quotes = validated(decode(before),decode(market))
        if "--compare-match-early" in args:
            view = compare_arms(gate,args["--arm"],gp,qp)
            render = comparison_text
        else:
            line = args.get("--line")
            view = reviewed(gate,quotes,args["--arm"],gp,qp,args.get("--action"),int(line) if line else None)
            render = text_view
        output = json.dumps(view,ensure_ascii=True,separators=(",",":"),default=price) if "--json" in args else render(view)
        print(output)
        return 0
    except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,RecursionError,OverflowError):
        print(ISSUE,file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
