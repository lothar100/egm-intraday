#!/usr/bin/env python3
"""Inspect one cut of a sealed synthetic history. No operation or delivery path."""
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import os
import re
import stat
import sys


DOMAIN = "egm-synthetic-protection-incident-v1"
RATE = "egm-synthetic-protected-order-rate-v1"
REFUSAL = b"Invalid sealed synthetic protection incident evidence.\n"
PLAN = {
    "41d6a262c727a8fc73a42efbe181647a50fe2a79e32421d9c5def9b02a16b81e",
    "bb12a56c7f545358fcef5253cdbf1944f017bb91547beab98c9540a26970b6ff",
}
OLD_PLAN = {
    "703b562c3660fa57c57acadc0b3ba145263e9876a7a56533efce84bdc19bdeaf": "early",
    "6589085dd7ab1ef5ee86b01e7c822db18070efa76eefba8b89587488e3d45388": "delayed",
}
OLD_CAPTURE = {
    "early": "d67a0ea5509c0b16e931c1c28b7004319069aeb280ca2483d3dc807402705ac4",
    "delayed": "483b69de38f055eead8709fb0d4418dd102152b7ca38a9c7ea87af9b418c8956",
}
POLICY_PIN = "a53fe0d1b599ad103cfd1c00861b80a68fef65f4abc780b5a50456742bba4aab"
SCOPE_PIN = "18b2e4d592e78db5dc1c9e4c4a652f045e161a1210fa091ae66c05d5340da3c8"
QUOTE_PIN = "a8fc3c7c89cf0181ee67770408ee460e1ab709c72c47874684bb3743172ee3d5"
COUNT = 23
LIMITS = (2048, 4096, 8192, 16 << 10, 1024, 20 << 10, 2048, 1024)
PIN = re.compile(r"[0-9a-f]{64}\Z")
CUT = re.compile(r"(?:[1-9]|1[0-9]|2[0-3])\Z")
STAMP = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})\.([0-9]{7})Z\Z")
ID = re.compile(r"[A-Za-z0-9-]{1,40}\Z")
BOOK = dict(account="fixture-book-1", instrument="DEMO", venue="VENUE-DEMO", owner="scope-owner",
            source="synthetic-protected-rate")


class Refusal(ValueError):
    """The only public diagnostic is fixed, not a raw teaching fixture field."""


def need(ok):
    if not ok:
        raise Refusal()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def capture(name, pin, ceiling):
    """Open a bounded regular inode without pathname following or touching devices/FIFOs."""
    need(isinstance(name, str) and name.startswith("/") and len(name) <= 4096 and "\x00" not in name)
    parts = name[1:].split("/")
    need(all(p not in ("", ".", "..") for p in parts) and parts[0] != "proc" and PIN.fullmatch(pin))
    dir_flags = os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC
    cwd = os.open("/", dir_flags)
    try:
        for part in parts[:-1]:
            fd = os.open(part, dir_flags, dir_fd=cwd)
            os.close(cwd)
            cwd = fd
        anchored = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=cwd)
        try:
            first = os.fstat(anchored)
            need(stat.S_ISREG(first.st_mode) and first.st_nlink == 1 and 0 < first.st_size <= ceiling)
            def identity(value):
                return (value.st_dev, value.st_ino, value.st_mode, value.st_nlink, value.st_size,
                        value.st_mtime_ns, value.st_ctime_ns)
            reading = os.open(f"/proc/self/fd/{anchored}", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            try:
                need(identity(os.fstat(reading)) == identity(first))
                data = bytearray()
                while len(data) <= first.st_size:
                    part = os.read(reading, min(4096, first.st_size + 1 - len(data)))
                    if not part:
                        break
                    data.extend(part)
                need(len(data) == first.st_size and not os.read(reading, 1) and
                     identity(os.fstat(reading)) == identity(first) and
                     identity(os.stat(parts[-1], dir_fd=cwd, follow_symlinks=False)) == identity(first))
                raw = bytes(data)
                need(sha(raw) == pin)
                return raw
            finally:
                os.close(reading)
        finally:
            os.close(anchored)
    finally:
        os.close(cwd)


def ascii_rows(raw, number, ceiling):
    need(type(raw) is bytes and raw.endswith(b"\n") and all(b == 10 or 32 <= b <= 126 for b in raw))
    rows = raw[:-1].split(b"\n")
    need(len(rows) == number and all(0 < len(row) <= ceiling for row in rows))
    return rows


def unique(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out)
        out[key] = value
    return out


def integer(s):
    need(len(s) <= 12 and re.fullmatch(r"(?:0|-?[1-9][0-9]*)", s))
    return int(s)


def dec(s):
    need(len(s) <= 16 and re.fullmatch(r"(?:0|[1-9][0-9]*)\.[0-9]{1,7}", s))
    return Decimal(s)


def impossible(_):
    raise Refusal()


def json_row(raw):
    out = json.loads(raw.decode("ascii"), object_pairs_hook=unique, parse_int=integer,
                     parse_float=dec, parse_constant=impossible)
    need(type(out) is dict)
    return out


def document(raw, limit):
    return json_row(ascii_rows(raw, 1, limit)[0])


def same(actual, expected):
    # Python bool, int and Decimal compare equal for some values. That is not
    # equivalence for wire fields, including terminal positions/quantities.
    if type(actual) is not type(expected):
        return False
    if type(actual) is dict:
        return actual.keys() == expected.keys() and all(same(actual[k], v) for k, v in expected.items())
    if type(actual) is list:
        return len(actual) == len(expected) and all(same(a, b) for a, b in zip(actual, expected, strict=True))
    return actual == expected


def keys(record, fields):
    need(type(record) is dict and record.keys() == set(fields.split()))


def absolute_tick(s):
    need(type(s) is str and (m := STAMP.fullmatch(s)))
    t = datetime.fromisoformat(m[1])
    return ((t.toordinal() * 86400 + t.hour * 3600 + t.minute * 60 + t.second) * 10_000_000
            + int(m[2]))


def cents(n):
    need(type(n) in (int, Decimal) and 0 < n <= 10000 and n * 100 == int(n * 100))
    return int(n * 100)


def valid_id(x):
    return type(x) is str and ID.fullmatch(x) is not None


def bind_roles(raw, pins):
    """Semantic verifier for an already externally admitted bundle of raw bytes."""
    need(len(raw) == len(pins) == 8 and all(
        type(wire) is bytes and len(wire) <= cap and sha(wire) == pin
        for wire, pin, cap in zip(raw, pins, LIMITS, strict=True)))
    cp, tr, quotes, ops, old, report, obligation, plan = raw
    need(pins[:3] == (POLICY_PIN, SCOPE_PIN, QUOTE_PIN) and pins[4] in OLD_PLAN)
    arm = OLD_PLAN[pins[4]]
    need(same(document(plan, LIMITS[7]), dict(
        schemaVersion=1, domain=DOMAIN + "/plan", format="exactPhysicalAsOf", protectedPolicySha256=pins[0],
        protectedScopeSha256=pins[1], protectedQuotesSha256=pins[2], protectedOperationsSha256=pins[3],
        protectedPlanSha256=pins[4], protectedCaptureSha256=pins[5], obligationSha256=pins[6], firstCut=1, lastCut=COUNT)))
    need(same(document(old, LIMITS[4]), dict(schemaVersion=1, domain=RATE + "/plan", run=arm,
        policySha256=pins[0], scopeSha256=pins[1], quoteSha256=pins[2], operationSha256=pins[3],
        quoteCount=COUNT, sourceAndReceiptGrid="100nsUTC")))

    policy, scope = document(cp, LIMITS[0]), document(tr, LIMITS[1])
    need(same(scope["scope"], BOOK) and same(scope["verifiedEmptyOpening"], dict(ownedHeldUnits=0, workingOrder=None)))
    need(same(scope["unavailableAuthorityAtPhysicalLines"], [16]) and same(scope["scopeRestorationAtPhysicalLine"], 17))
    origin = absolute_tick(policy["originAtUtc"])
    need(same(policy["allowances"], dict(ordinaryEntry=1, protectedReduction=1, protectedReconciliation=1))
         and same(policy["windowWidthTicks"], 10_000_000) and same(policy["countWindows"], 2))
    states, prev, latest = [], -1, -1
    for i, (a, b) in enumerate(zip(ascii_rows(quotes, COUNT, 512), ascii_rows(ops, COUNT, 1024), strict=True), 1):
        quote, event = json_row(a), json_row(b)
        keys(quote, "schemaVersion source instrument sequence kind eventAtUtc receivedAtUtc bid ask marketStatus")
        keys(event, "schemaVersion domain physicalLine receiptAtUtc rawQuoteSha256 operation")
        bid, ask = cents(quote["bid"]), cents(quote["ask"])
        source, received = (absolute_tick(quote[k]) - origin for k in ("eventAtUtc", "receivedAtUtc"))
        need(same(quote["schemaVersion"], 1) and same(quote["sequence"], i) and
             quote["source"] == BOOK["source"] and quote["instrument"] == BOOK["instrument"] and
             quote["kind"] == ("snapshot" if i == 1 else "update") and quote["marketStatus"] == "open" and
             0 < bid <= ask and 0 <= source <= received < 20_000_000 and prev <= received)
        ready = "staleQuote" if received - source > policy["quoteAgeLimitMs"] * 10_000 else "ready"
        need(ready == ("staleQuote" if i == 11 else "ready") and (ready != "ready" or source >= latest))
        if ready == "ready":
            latest = source
        prev = received
        pin = sha(a + b"\n")
        need(same(event["schemaVersion"], 1) and event["domain"] == RATE + "/observation" and
             same(event["physicalLine"], i) and event["receiptAtUtc"] == quote["receivedAtUtc"] and
             event["rawQuoteSha256"] == pin)
        op = event["operation"]
        kind = op["type"]
        shapes = {
            "noOperation": "type",
            "proposeSubmit": "type attemptId nativeOrderId nativeSubmitId side quantity requestedLane claimScope",
            "requestReconciliation": "type attemptId claimScope",
            "offerFillCallback": "type callbackId nativeOrderId side units originPhysicalLine originRawQuoteSha256 claimScope",
        }
        need(kind in shapes)
        keys(op, shapes[kind])
        if kind != "noOperation":
            keys(op["claimScope"], "account instrument venue owner source")
            need(all(valid_id(v) for v in op["claimScope"].values()))
        if kind == "proposeSubmit":
            need(all(valid_id(op[k]) for k in ("attemptId", "nativeOrderId", "nativeSubmitId"))
                 and op["side"] in ("buy", "sell") and type(op["quantity"]) is int and 1 <= op["quantity"] <= 6
                 and op["requestedLane"] in ("ordinaryEntry", "protectedReduction"))
        if kind == "requestReconciliation":
            need(valid_id(op["attemptId"]))
        if kind == "offerFillCallback":
            origin_line = op["originPhysicalLine"]
            need(valid_id(op["callbackId"]) and valid_id(op["nativeOrderId"]) and op["side"] in ("buy", "sell") and
                 type(op["units"]) is int and 1 <= op["units"] <= 6 and type(origin_line) is int and 1 <= origin_line <= i)
            need(op["originRawQuoteSha256"] == (pin if origin_line == i else states[origin_line-1]["pin"]))
        states.append(dict(line=i, source=source, received=received, bid=bid, ask=ask, ready=ready, pin=pin, op=op))
    return arm, policy, scope, states, document(report, LIMITS[5]), document(obligation, LIMITS[6])


def working_view(active):
    return None if active is None else dict(id=active["orderId"], side=active["side"], leaves=active["outstanding"])


def scoped_book(held, active):
    return dict(held=held, working=working_view(active))


def replayable_observations(bound, pins):
    """Read actual bytes against the frozen role relationships, never invoke the engine."""
    arm, policy, scope, steps, report, _ = bound
    keys(report, "schemaVersion kind syntheticOnly realTransportQualified phase planSha256 policySha256 scopeSha256 "
                 "quoteSha256 operationSha256 route nativeLedger nativeWire terminal")
    need(same({k: report[k] for k in ("schemaVersion", "kind", "syntheticOnly", "realTransportQualified", "phase",
        "planSha256", "policySha256", "scopeSha256", "quoteSha256", "operationSha256")}, dict(
        schemaVersion=1, kind="syntheticProtectedOrderRate", syntheticOnly=True, realTransportQualified=False,
        phase=arm, planSha256=pins[4], policySha256=pins[0], scopeSha256=pins[1], quoteSha256=pins[2],
        operationSha256=pins[3])))
    need(type(report["nativeWire"]) is str and type(report["route"]) is list and len(report["route"]) == COUNT)
    wire = [json_row(r) for r in ascii_rows(report["nativeWire"].encode("ascii"), 7, 2048)]
    native = {}
    last_line = 0
    for index, record in enumerate(wire[:-1], 1):
        need(same(record["index"], index) and type(record["line"]) is int and last_line < record["line"] <= COUNT)
        last_line = record["line"]
        native[last_line] = record

    filtered, signed, captures = [], [], []
    allowed = {c["attemptId"]: c for c in scope["authorizedCandidateProposals"]}
    reads = {q["attemptId"]: q["originalPhysicalLine"] for q in scope["authorizedProjectionRequests"]}
    withheld, offers, birth, orders = {}, {}, {}, {}
    active, held, fill_count, outbound_ordinary, outbound_protected, designated = None, 0, 0, 0, 0, 0
    charged = [dict(ordinaryUsed=0, reduceUsed=0, readUsed=0) for _ in range(2)]
    for q, received in zip(steps, report["route"], strict=True):
        i, op = q["line"], q["op"]
        category = q["received"] // policy["windowWidthTicks"]
        used = charged[category]
        path = op["type"]
        status = "noOperation"
        entry = protective = callback = request = disclosed = None
        action = None
        raw_actual = native.get(i)

        if path != "noOperation":
            if i in scope["unavailableAuthorityAtPhysicalLines"]:
                status = "currentAuthorityUnavailable"
            elif not same(op["claimScope"], BOOK):
                status = "foreignScope"
            elif path == "proposeSubmit":
                as_buy = op["side"] == "buy"
                lane = "ordinaryEntry" if as_buy else "protectedReduction"
                attempt = op["attemptId"]
                previously = withheld.get(attempt)
                if lane != op["requestedLane"]:
                    status = "intentLaneMismatch"
                elif previously is not None:
                    status = "replayed:" + previously[1] if same(op, previously[0]) else "conflictingAttemptNoDisclosure"
                else:
                    need(same(allowed[attempt], dict(attemptId=attempt, nativeOrderId=op["nativeOrderId"],
                        nativeSubmitId=op["nativeSubmitId"], scope=BOOK, side=op["side"],
                        quantity=op["quantity"], originalPhysicalLine=i)))
                    if q["ready"] != "ready":
                        status = "nativeQuoteStale"
                    elif active is not None:
                        status = "workingOrderExists"
                    elif not as_buy and op["quantity"] > held:
                        status = "insufficientOwnedUnits"
                    elif as_buy and held + op["quantity"] > policy["nativeFixtureMaxPotentialUnits"]:
                        status = "fixtureUnitCap"
                    elif used["ordinaryUsed" if as_buy else "reduceUsed"] >= 1:
                        status = "ordinaryRateLimited" if as_buy else "protectedReductionRateLimited"
                    else:
                        if as_buy:
                            entry = op["nativeSubmitId"]
                            used["ordinaryUsed"] += 1
                            outbound_ordinary += 1
                        else:
                            protective = op["nativeSubmitId"]
                            used["reduceUsed"] += 1
                            outbound_protected += 1
                        action = ("submit", op["nativeSubmitId"], op["nativeOrderId"], op["side"], op["quantity"])
                        status = "ordinaryDispatchAccepted" if as_buy else "protectedReductionAccepted"
                    withheld[attempt] = (op, status)
            elif path == "requestReconciliation":
                need(same(reads[op["attemptId"]], i))
                if used["readUsed"] >= 1:
                    status = "protectedReadRateLimited"
                else:
                    request = op["attemptId"]
                    disclosed = scoped_book(held, active)
                    used["readUsed"] += 1
                    designated += 1
                    status = "actualReconciliation"
            else:
                order_id, cb = op["nativeOrderId"], op["callbackId"]
                previous_offer, accepted_order = offers.get(cb), birth.get(order_id)
                if previous_offer is not None:
                    status = "duplicateInboundNoApply" if same(previous_offer, op) else "conflictingInboundNoDisclosure"
                elif accepted_order is None or accepted_order["side"] != op["side"]:
                    status = "orphanInboundNoApply"
                else:
                    limits = policy["fillLimits"]
                    min_bid = next((x["minBidCents"] for x in limits["reducingPerOrderBidFloors"]
                                    if x["nativeOrderId"] == order_id), limits["reducingBidDefaultCents"])
                    price = q["ask"] <= limits["entryAskDefaultCents"] if op["side"] == "buy" else q["bid"] >= min_bid
                    if (q["ready"] != "ready" or not q["source"] > accepted_order["at"] or
                        not q["received"] > accepted_order["at"] or not price or active is None or
                        active["orderId"] != order_id or active["side"] != op["side"] or
                        op["units"] > active["outstanding"] or op["originPhysicalLine"] != i or
                        op["originRawQuoteSha256"] != q["pin"]):
                        status = "ineligibleInboundNoApply"
                    else:
                        callback = cb
                        action = ("fill", cb, order_id, op["side"], op["units"])
                        status = "actualNativeFill"
                        offers[cb] = op

        if action is None:
            need(raw_actual is None)
        else:
            need(raw_actual is not None and q["ready"] == "ready")
            verb, action_id, order_id, side, units = action
            fill_doc = None
            fill_price = None
            if verb == "submit":
                need(active is None and order_id not in orders and order_id not in birth)
                order = dict(orderId=order_id, side=side, original=units, filled=0, canceled=0,
                             outstanding=units, lifecycle="open", cancelPending=False)
                birth[order_id] = dict(side=side, at=q["received"])
            else:
                need(active is not None)
                fill_price = q["ask"] if side == "buy" else q["bid"]
                fill_doc = dict(id=action_id, orderId=order_id, side=side, units=units,
                                price=Decimal(fill_price) / 100)
                held += units if side == "buy" else -units
                left = active["outstanding"] - units
                order = dict(active, filled=active["filled"] + units, outstanding=left,
                             lifecycle="filled" if left == 0 else "partial")
                fill_count += 1
            need(0 <= held <= policy["nativeFixtureMaxPotentialUnits"] and
                 0 <= order["outstanding"] and order["original"] == order["filled"] + order["canceled"] + order["outstanding"])
            order_count = len(signed) + 1
            need(same(raw_actual, dict(schemaVersion=1, kind="action", index=order_count, line=i,
                quoteResult=q["ready"], type=verb, id=action_id, orderId=order_id,
                side=side if verb == "submit" else None, units=units, outcome="accepted", reason=None,
                originalIndex=None, fill=fill_doc, order=order, position=held)))
            active = order if order["outstanding"] else None
            orders[order_id] = order
            signed.append(dict(index=order_count, line=i, nativeOperation=verb, nativeId=action_id, orderId=order_id,
                boundOwner=BOOK["owner"], side=side, units=units, nativeDisposition="accepted",
                actualFillUnits=units if fill_doc is not None else 0, fillCents=fill_price,
                orderOriginal=order["original"], orderFilled=order["filled"], orderCanceled=order["canceled"],
                orderLeaves=order["outstanding"], heldAfter=held, workingAfter=active["orderId"] if active is not None else None))

        need(same(received, dict(line=i, window=category, disposition=status, outboundOrdinary=entry,
            outboundProtected=protective, inboundFill=callback, designatedReconcileRead=request,
            disclosed=disclosed, **used)))
        # These retained in-memory snapshots are validated observations; the
        # projector determines which facts were as-of reportable at a cut.
        filtered.append(dict(q=q, row=received, book=scoped_book(held, active), native=raw_actual))
        if request is not None:
            captures.append(request)

    working_id = None if active is None else active["orderId"]
    count = len(signed)
    need(count == len(native) and count == outbound_ordinary + outbound_protected + fill_count)
    need(same(report["nativeLedger"], signed) and same(wire[-1], dict(schemaVersion=1, kind="complete",
        index=count + 1, quoteSha256=pins[2], maxQuoteAgeMs=policy["quoteAgeLimitMs"], quoteCount=COUNT,
        actionCount=count, fillCount=fill_count, position=held, workingOrderId=working_id,
        orders=[orders[k] for k in sorted(orders)])))
    need(same(report["terminal"], dict(quotes=COUNT, nativeTerminalIndex=count + 1,
        outboundOrdinaryApply=outbound_ordinary, outboundProtectedApply=outbound_protected,
        inboundFillApply=fill_count, designatedActualReads=designated, nonemptyReadProjections=len(captures),
        actualFillCount=fill_count, held=held, working=working_id,
        openBuyLeaves=active["outstanding"] if active is not None and active["side"] == "buy" else 0,
        openSellLeaves=active["outstanding"] if active is not None and active["side"] == "sell" else 0,
        capacityUsedByWindow=charged, flat=held == 0 and active is None)))
    return filtered


def verify_overlay(overlay, validated):
    q = lambda line: validated[line - 1]
    onset = q(10)
    current = q(18)
    opened = q(19)
    settled = q(20)
    # Closed teaching policy, explicitly authored after capture. No production
    # policy, no caller-supplied link choices, and no inference of ownership.
    expected = dict(schemaVersion=1, domain=DOMAIN + "/obligation", obligationId="required-reduction-1",
        basis="newSyntheticAnalyticalOverlayOnPreviouslyObservedEvidence", scope=BOOK,
        onset=dict(physicalLine=10, receivedOffsetTicks=onset["q"]["received"], scopedAttemptId="R2",
            claimedNativeSubmitId="PS2", unacceptedOrderId="S2", side="sell", requiredUnits=1,
            admittedWithholdReasons=["protectedReductionRateLimited", "workingOrderExists"]),
        designatedReads=[dict(physicalLine=8, receivedOffsetTicks=q(8)["q"]["received"], id="Q1",
            role="preObligationNativeCorroboration"), dict(physicalLine=18, receivedOffsetTicks=current["q"]["received"],
            id="Q3", role="restoreCurrentObservationAfterLoss")],
        authorityLoss=dict(physicalLine=16, receivedOffsetTicks=q(16)["q"]["received"], requestId="Q-UNKNOWN",
            expectedDisposition="currentAuthorityUnavailable", notRestoredByScopeAlone=True),
        qualifyingOrder=dict(authorizedAttemptId="R3", nativeSubmitId="PS3", nativeOrderId="S3", side="sell", units=1,
            physicalLine=19, receivedOffsetTicks=opened["q"]["received"], guaranteedProtection=False),
        closingFill=dict(nativeFillId="FS3", nativeOrderId="S3", side="sell", units=1, actualBidCents=109,
            physicalLine=20, receivedOffsetTicks=settled["q"]["received"]),
        unrelatedOrderOrFillCannotClose=True, obligationClosureIsNotBookFlatness=True,
        attentionCandidate=dict(id="required-reduction-1:attention", createAtFirstUnprotected=True,
                                maxPerScopedCase=1, delivery="notAttemptedOffline"))
    need(same(overlay, expected))
    trigger = onset["q"]["op"]
    need((trigger["attemptId"], trigger["nativeSubmitId"], trigger["nativeOrderId"], trigger["side"], trigger["quantity"]) ==
         ("R2", "PS2", "S2", "sell", 1) and same(trigger["claimScope"], BOOK) and
         onset["native"] is None and onset["row"]["outboundProtected"] is None and
         onset["row"]["disposition"] in expected["onset"]["admittedWithholdReasons"] and onset["book"]["held"] >= 1)
    need([a["row"]["designatedReconcileRead"] for a in validated if a["row"]["designatedReconcileRead"] is not None] ==
         ["Q1", "Q3"] and q(8)["row"]["designatedReconcileRead"] == "Q1" and
         current["row"]["designatedReconcileRead"] == "Q3" and same(current["row"]["disclosed"], dict(held=2, working=None)))
    need(q(16)["q"]["op"]["attemptId"] == "Q-UNKNOWN" and
         q(16)["row"]["disposition"] == "currentAuthorityUnavailable" and q(16)["row"]["disclosed"] is None and
         q(17)["row"]["designatedReconcileRead"] is None and
         all(q(i)["q"]["received"] == 10_000_000 for i in range(14, 20)))
    submitted = opened["native"]
    filled = settled["native"]
    need(opened["q"]["op"]["attemptId"] == "R3" and submitted is not None and
         (submitted["id"], submitted["orderId"], submitted["type"], submitted["side"], submitted["units"]) ==
         ("PS3", "S3", "submit", "sell", 1) and opened["row"]["outboundProtected"] == "PS3")
    need(filled is not None and filled["id"] == "FS3" and filled["orderId"] == "S3" and
         filled["type"] == "fill" and filled["position"] == 1 and
         same(filled["fill"], dict(id="FS3", orderId="S3", side="sell", units=1, price=Decimal("1.09"))) and
         settled["row"]["inboundFill"] == "FS3" and settled["q"]["received"] > opened["q"]["received"])


def project(prefix, overlay):
    """Only a checked physical prefix can supply observation values to this view."""
    need(bool(prefix))
    ongoing = unknown = False
    cause = None
    qualifying, closure = None, None
    onset_line = overlay["onset"]["physicalLine"]
    loss_line = overlay["authorityLoss"]["physicalLine"]
    restore = overlay["designatedReads"][1]
    link, fill_link = overlay["qualifyingOrder"], overlay["closingFill"]
    for item in prefix:
        q, row, native = item["q"], item["row"], item["native"]
        ordinal = q["line"]
        if ordinal == onset_line:
            ongoing, cause = True, row["disposition"]
        if ordinal == loss_line:
            unknown = True
        if (ordinal == restore["physicalLine"] and row["designatedReconcileRead"] == restore["id"]
                and row["disclosed"] is not None):
            unknown = False
        if ongoing and not unknown and native is not None:
            if (ordinal == link["physicalLine"] and native["id"] == link["nativeSubmitId"]
                    and native["orderId"] == link["nativeOrderId"]):
                qualifying = dict(nativeOrderId=native["orderId"], nativeSubmitId=native["id"],
                                  acceptedAtLine=ordinal, guaranteedProtection=False)
            elif (qualifying is not None and ordinal == fill_link["physicalLine"] and
                  native["id"] == fill_link["nativeFillId"] and native["orderId"] == qualifying["nativeOrderId"]):
                observed = native["fill"]
                closure = dict(nativeFillId=observed["id"], nativeOrderId=observed["orderId"],
                               filledUnits=observed["units"], actualBidCents=cents(observed["price"]),
                               observedAtLine=ordinal)
                qualifying = None

    tail = prefix[-1]
    q, row, book = tail["q"], tail["row"], tail["book"]
    heard = row["designatedReconcileRead"]
    delivered_read = row["disclosed"]
    current_holding = None if unknown else book["held"]
    current_work = None if unknown else book["working"]
    if unknown:
        basis = "awaitingDesignatedRead"
    elif heard is not None:
        basis = "designatedReadCorroborated"
    else:
        basis = "closedNativePrefix"
    state = (
        "unknown" if unknown else
        "obligationSatisfied" if closure is not None else
        "workingReductionObserved" if qualifying is not None else
        "unprotected"
    )
    return dict(schemaVersion=1, kind="syntheticProtectionIncidentView", syntheticOnly=True,
        cut=dict(physicalLine=q["line"], receiptOffsetTicks=q["received"]),
        bookAtCut=dict(state="unknown" if unknown else "known", basis=basis,
            heldUnits=current_holding, workingOrder=current_work,
            flatOfThisSyntheticBook=None if unknown else current_holding == 0 and current_work is None),
        designatedReadAtCut=None if unknown or heard is None else dict(
            requestId=heard, heldUnits=delivered_read["held"], workingOrder=delivered_read["working"]),
        incident=None if not ongoing else dict(id=overlay["obligationId"], state=state,
            openedAtLine=onset_line, openingCause=cause, sealedRequiredUnits=overlay["onset"]["requiredUnits"],
            eligibleWorkingUnits=None if unknown else current_work["leaves"] if qualifying is not None else 0,
            remainingObligationUnits=None if unknown else 0 if closure is not None else overlay["onset"]["requiredUnits"],
            workingReduction=None if unknown else qualifying, closure=None if unknown else closure),
        attentionCandidate=None if not ongoing else dict(id=overlay["attentionCandidate"]["id"],
            createdAtLine=onset_line, newAtThisCut=q["line"] == onset_line, delivery="notAttemptedOffline"))


def verify(raw, pins, cut):
    need(type(cut) is int and 1 <= cut <= COUNT)
    bound = bind_roles(raw, pins)
    checked = replayable_observations(bound, pins)
    overlay = bound[-1]
    verify_overlay(overlay, checked)
    return (json.dumps(project(checked[:cut], overlay), ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def main(args):
    try:
        need(len(args) == 17 and CUT.fullmatch(args[0]))
        cut = int(args[0])
        names, pins = args[1::2], tuple(args[2::2])
        need(len(set(names)) == 8 and all(PIN.fullmatch(p) for p in pins) and pins[-1] in PLAN and
             pins[4] in OLD_PLAN and pins[5] == OLD_CAPTURE[OLD_PLAN[pins[4]]])
        raw = [capture(p, d, cap) for p, d, cap in zip(names, pins, LIMITS, strict=True)]
        out = verify(raw, pins, cut)
    except (OSError, KeyError, TypeError, ValueError, IndexError, OverflowError, RecursionError, AttributeError):
        sys.stderr.buffer.write(REFUSAL)
        return 1
    sys.stdout.buffer.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
