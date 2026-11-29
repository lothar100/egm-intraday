"""Read finite sealed synthetic paper observations from a dedicated local pipe."""
import argparse
import base64
import os
from pathlib import Path
import select
import stat
import struct
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from omarchy_paced_stream import emit
from paper_operational_envelope import fields, integer, observed_signals
from portable_paper_checkpoint import canonical, pin, sha, strict_json


DOMAIN = "sealed-synthetic-sequenced-control-v1"
QUOTE = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e"
SCENARIO = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee"
POLICY = "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057"
RUN = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747"
EPOCH = "incremental-fixture-epoch"
AT_CONTROL = "63952cc0e07ea4d67de6429c7a3ff2c31c924352245c335f9324cc2636ee363a"
# Derived from the prior native engine through a separate fixture driver and
# an independent encoder, not read from the producer or from the first packet.
PROFILES = {
    "pause": (23577, "7a8d737505ddc0c02812fc05772be9f712dcc53f53c7f177df46815a158ad451",
              "c904fac557e8acb006c44be6e70bb182c46ad1851428c60b5916648081d4f60e",
              "a2e13e7edb12ff6c34d11cfe213f562916fc75715264f56278cf7fa623ce7d2a",
              "paused", "workingOrderUnchanged"),
    "drain": (23617, "3a3122bd894186adc7f0bf4ab4a92a40972f800366699a1dfb5114c2ea2406fe",
              "b94ca74eb2ccd852368a4800349f99cd8aba126e31ef5415cfb05638905e4c4c",
              "312df915325ebf01425f803229bb80164055509497080fbdcb8f5b758a46dde6",
              "draining", "buyCancelRequested"),
}
DEADLINE = 10
ISSUE = b"Sequenced paper observation refused or unavailable.\n"


class Interrupted(Exception):
    pass


class UnsafePipe(Exception):
    pass


def require(ok):
    if not ok:
        raise ValueError("Invalid or unavailable sequenced synthetic observation")


def body_sha(raw, name, field, value):
    # The current sealed JSON shape places the hashed object first and the
    # digest last. Hash its original wire bytes, not a normalizing re-encode.
    require(pin(value,64))
    start = b'{"' + name + b'":'
    end = b',"' + field + b'":"' + value.encode("ascii") + b'"}'
    require(raw.startswith(start) and raw.endswith(end))
    require(sha(raw[len(start):-len(end)]) == value)


def native_projection(raw, revision):
    require(1 <= len(raw) <= 2048)
    frame = strict_json(raw)
    require(fields(frame,"snapshot snapshotSha256"))
    body_sha(raw,b"snapshot",b"snapshotSha256",frame["snapshotSha256"])
    snap = frame["snapshot"]
    require(fields(snap,"schemaVersion runId epoch revision state") and integer(snap["schemaVersion"],1,1) and
            integer(snap["revision"],revision,revision) and snap["runId"] == RUN and snap["epoch"] == EPOCH)
    state = snap["state"]
    require(fields(state,"quoteSha256 scenarioSha256 complete heldUnits contingentBuyUnits potentialUnits "
                         "maxPotentialUnits workingOrderId lastAction") and
            state["quoteSha256"] == QUOTE and state["scenarioSha256"] == SCENARIO and
            state["complete"] is (revision == 12) and integer(state["maxPotentialUnits"],4,4) and
            all(integer(state[k],0,4) for k in ("heldUnits","contingentBuyUnits","potentialUnits")) and
            state["heldUnits"] + state["contingentBuyUnits"] == state["potentialUnits"])
    if revision == 0:
        require(state["lastAction"] is None and state["potentialUnits"] == 0 and state["workingOrderId"] is None)
    else:
        last = state["lastAction"]
        require(fields(last,"index line id type outcome reason") and integer(last["index"], min(revision,11),min(revision,11)) and
                integer(last["line"],1,23))
    return frame


def validate_working(work, state):
    if work is None:
        require(state["workingOrderId"] is None and state["contingentBuyUnits"] == 0)
        return
    require(fields(work,"orderId side original filled canceled outstanding lifecycle cancelPending") and
            work["orderId"] == state["workingOrderId"] and work["orderId"] in ("B", "Z", "S", "X", "Y") and
            work["side"] in ("buy", "sell") and type(work["cancelPending"]) is bool and
            work["lifecycle"] in ("open","partial") and integer(work["outstanding"],1,4) and
            all(integer(work[k],0,4) for k in ("original","filled","canceled")) and
            work["original"] == work["filled"] + work["canceled"] + work["outstanding"] and
            state["contingentBuyUnits"] == (work["outstanding"] if work["side"] == "buy" else 0))


def scope_for(branch):
    return dict(domain=DOMAIN,branch=branch,quoteSha256=QUOTE,scenarioSha256=SCENARIO,policySha256=POLICY,maxQuoteAgeMs=250)


def structural(data, branch):
    _, _, head, risk, new_mode, disposition = PROFILES[branch]
    scope = scope_for(branch)
    at = 0
    prior = None
    previous_raw = None
    previous_work = None
    previous_held = None
    chain = []
    for sequence in range(14):
        require(len(data)-at >= 4)
        length, = struct.unpack_from(">I",data,at)
        at += 4
        require(1 <= length <= 4096 and at+length <= len(data))
        parcel = bytes(data[at:at+length])
        at += length
        root = strict_json(parcel)
        require(fields(root,"observation observationSha256"))
        body = root["observation"]
        digest = root["observationSha256"]
        body_sha(parcel,b"observation",b"observationSha256",digest)
        require(fields(body,"schemaVersion scope sequence previousObservationSha256 event snapshotBase64 entryMode "
                            "workingOrder nativeStep controlDisposition terminalRiskSha256") and
                integer(body["schemaVersion"],1,1) and body["scope"] == scope and integer(body["sequence"],sequence,sequence)
                and body["previousObservationSha256"] == prior)
        require(type(body["snapshotBase64"]) is str and len(body["snapshotBase64"]) <= 2732)
        raw = base64.b64decode(body["snapshotBase64"],validate=True)
        require(base64.b64encode(raw).decode("ascii") == body["snapshotBase64"])
        revision = sequence - int(sequence >= 4)
        frame = native_projection(raw, revision)
        state, work = frame["snapshot"]["state"], body["workingOrder"]
        validate_working(work,state)
        event = {0:"genesis",4:"fixtureControl",13:"terminal"}.get(sequence,"nativeAction")
        require(body["event"] == event and body["entryMode"] == ("open" if sequence < 4 else new_mode) and
                body["controlDisposition"] == (disposition if sequence == 4 else None) and
                body["terminalRiskSha256"] == (risk if sequence == 13 else None))
        step = body["nativeStep"]
        if event == "nativeAction":
            last = state["lastAction"]
            require(fields(step,"quoteLine quoteSequence quoteResult fillApplied fill") and
                    integer(step["quoteLine"],last["line"],last["line"]) and integer(step["quoteSequence"],1,1_000_000) and
                    type(step["quoteResult"]) is str and type(step["fillApplied"]) is bool and
                    step["fillApplied"] is (last["type"] == "fill" and last["outcome"] == "accepted"))
            fill = step["fill"]
            if step["fillApplied"]:
                require(previous_work is not None and fields(fill,"orderId side units") and
                        fill["orderId"] == previous_work["orderId"] and fill["side"] == previous_work["side"] and
                        integer(fill["units"],1,previous_work["outstanding"]) and
                        state["heldUnits"] == previous_held + fill["units"] * (1 if fill["side"] == "buy" else -1))
            else:
                require(fill is None and state["heldUnits"] == previous_held)
        else:
            require(step is None)
        if sequence == 3:
            require(frame["snapshotSha256"] == AT_CONTROL and work == dict(orderId="B",side="buy",
                original=4,filled=2,canceled=0,outstanding=2,lifecycle="partial",cancelPending=False))
        if sequence == 4:
            require(raw == previous_raw and work == previous_work | {"cancelPending": branch == "drain"})
        if sequence == 5:
            require((state["lastAction"]["id"],state["lastAction"]["outcome"],state["lastAction"]["reason"]) ==
                    (("C2","accepted",None) if branch == "pause" else ("C2","rejected","alreadyPending")))
        if sequence == 13:
            require(work is None and state["heldUnits"] == 3 and state["contingentBuyUnits"] == 0)
        chain.append(dict(sequence=sequence,revision=revision,event=event, observationSha256=digest,
                          snapshotSha256=frame["snapshotSha256"], entryMode=body["entryMode"],
                          heldUnits=state["heldUnits"], contingentBuyUnits=state["contingentBuyUnits"],
                          workingOrder=work, nativeAction=state["lastAction"] if step is not None else None,
                          nativeStep=step, controlDisposition=body["controlDisposition"]))
        prior, previous_raw, previous_work, previous_held = digest,raw,work,state["heldUnits"]
    require(at == len(data) and prior == head)
    return chain


def guard_output_alias(fd):
    st = os.fstat(fd)
    if stat.S_ISFIFO(st.st_mode):
        for descriptor in (1,2):
            other = os.fstat(descriptor)
            if (other.st_dev,other.st_ino) == (st.st_dev,st.st_ino):
                raise UnsafePipe()
    return st


def validate_pipe(fd):
    st = guard_output_alias(fd)
    require(stat.S_ISFIFO(st.st_mode) and os.readlink(f"/proc/self/fd/{fd}").startswith("pipe:["))


def physical_input(fd, size, check, seconds):
    validate_pipe(fd)
    before = os.get_blocking(fd)
    os.set_blocking(fd,False)
    data = bytearray()
    try:
        until = time.monotonic()+seconds
        poll = select.poll()
        poll.register(fd, select.POLLIN | select.POLLHUP)
        while True:
            check()
            left = until-time.monotonic()
            require(left > 0)
            try:
                chunk = os.read(fd,min(4096,size-len(data)+1))
            except BlockingIOError:
                poll.poll(max(1,int(min(.02,left)*1000)))
                continue
            if not chunk:
                check()
                require(time.monotonic() < until)
                return bytes(data)
            require(len(data)+len(chunk) <= size)
            data.extend(chunk)
    finally:
        os.set_blocking(fd,before)


def inspect(fd, branch, expected_wire, check, *, seconds=DEADLINE):
    require(branch in PROFILES and pin(expected_wire,64))
    size, digest, head, risk, _, _ = PROFILES[branch]
    require(expected_wire == digest)
    data = physical_input(fd,size,check,seconds)
    require(len(data) == size and sha(data) == digest)
    observations = structural(data,branch)
    check()
    return canonical(dict(schemaVersion=1,kind="verifiedSyntheticSequencedControlObservations",scope=scope_for(branch),
                          syntheticOnly=True, historicalOnly=True, current=False, controlsAvailable=False,
                          authenticatedSource=False, physicalEofVerified=True, producerExitVerified=False,
                          completeFixture=True, transcriptSha256=digest, headObservationSha256=head,
                          terminalNativeRiskSha256=risk, observations=observations))


def main():
    # Before argument diagnostics as well: never turn a miswired own pipe into a writer.
    try:
        guard_output_alias(0)
    except (UnsafePipe,OSError):
        return 1
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("branch",choices=tuple(PROFILES))
    p.add_argument("expected_wire_sha256")
    args = p.parse_args()
    with observed_signals() as stopped:
        def check():
            if stopped() is not None:
                raise Interrupted()
        try:
            require(sys.flags.isolated and sys.platform == "linux")
            # Check before accepting either bytes or a failure diagnostic.
            validate_pipe(0)
            result = inspect(0,args.branch,args.expected_wire_sha256,check)
            emit(1,result,check)
            check()
            return 0
        except UnsafePipe:
            return 1
        except (Interrupted,OSError,ValueError,TypeError,RecursionError):
            if stopped() is None:
                try:
                    emit(2,ISSUE,check)
                except (Interrupted,OSError,ValueError):
                    pass
            return 128+stopped() if stopped() is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
