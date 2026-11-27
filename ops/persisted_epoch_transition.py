"""Persist one local paper restart proof and latest successor projection in one record."""
import argparse
from copy import deepcopy
import fcntl
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

from dot_restart_rehearsal import TERMINAL_DIAGNOSTIC, child_environment, engine_command, fingerprints
from latest_snapshot import (Codec, FRAME_LIMIT, LATEST, LOCK, Publisher, TIMEOUT, canonical, drain,
    open_directory, open_regular, raw_write, require, validate_directory, verify_watermark)

CUT = 4
RECORD_LIMIT = 3 * FRAME_LIMIT + 160
KIND = "persistedEpochTransition"

class Transition:
    def __init__(self, preview, run, old_epoch, new_epoch, previous_digest):
        self.old = Codec(preview,run,old_epoch)
        self.new = Codec(preview,run,new_epoch)
        self.old_epoch = old_epoch
        require(old_epoch!=new_epoch and len(previous_digest)==64 and
                all(c in "0123456789abcdef" for c in previous_digest), "Select an independent predecessor digest and distinct epochs")
        self.pin = previous_digest

    def prior(self, raw):
        previous=self.old.decode(raw)
        snap=previous["snapshot"]
        require(previous["snapshotSha256"]==self.pin and snap["revision"]==CUT and not snap["state"]["complete"],
                "Existing record is not the pinned incomplete cut-4 predecessor")
        return previous

    def continuity(self, previous, raw):
        restored=self.new.decode(raw)
        require(dict(restored["snapshot"],epoch=self.old_epoch)==previous["snapshot"],
                "First successor does not equal the full pinned cut except for epoch")
        return restored

    def envelope(self, previous, restored, latest):
        result=canonical(dict(schemaVersion=1,kind=KIND,old=previous,restored=restored,latest=latest))
        require(len(result)<=RECORD_LIMIT,"Transition record size limit")
        return result

    def read_envelope(self, raw):
        record=json.loads(raw)
        require(type(record) is dict and set(record)=={"schemaVersion","kind","old","restored","latest"} and
                type(record["schemaVersion"]) is int and record["schemaVersion"]==1 and record["kind"]==KIND,
                "Not the exact transition record schema")
        old=self.prior(canonical(record["old"]))
        restored=self.continuity(old,canonical(record["restored"]))
        latest=self.new.decode(canonical(record["latest"]))
        verify_watermark(latest,restored)
        require(raw==self.envelope(old,restored,latest),"Noncanonical or ambiguous transition record")
        return old,restored,latest

def read_record(directory):
    with os.fdopen(open_regular(directory,LATEST,os.O_RDONLY,allow_replaced=True),"rb") as f:
        size=os.fstat(f.fileno()).st_size
        require(0<size<=RECORD_LIMIT,"Transition record exceeds size limit")
        raw=f.read(RECORD_LIMIT+1)
        require(len(raw)==size,"Transition record size changed")
        return raw

class TransitionReader:
    """Inspect a prior-only or proven successor historical value without replay."""
    def __init__(self,directory,transition):
        validate_directory(directory)
        self.directory,self.transition=directory,transition
        self._frame=None
        self._successor=False

    def read(self):
        try:
            raw=read_record(self.directory)
            tag=json.loads(raw)
            if type(tag) is dict and tag.get("kind")==KIND:
                _,_,latest=self.transition.read_envelope(raw)
                if self._successor: verify_watermark(latest,self._frame)
                self._frame=latest
                self._successor=True
                status="historical"
            else:
                previous=self.transition.prior(raw)
                require(not self._successor,"A prior-only record cannot replace a known successor")
                self._frame=previous
                status="priorOnly"
            return dict(status=status,frame=deepcopy(self._frame))
        except (OSError,ValueError,RecursionError,subprocess.TimeoutExpired):
            return dict(status="staleLastKnown" if self._frame else "noSnapshot", frame=deepcopy(self._frame))

def next_packet(source):
    header=source.read(4)
    if not header:return None
    require(len(header)==4,"Truncated transition packet header")
    size,=struct.unpack(">I",header)
    require(0<size<=FRAME_LIMIT,"Invalid transition packet size")
    data=source.read(size)
    require(len(data)==size,"Truncated transition packet")
    return data

def publish_worker(directory,transition,source,outputs,barrier_revision=None,gate=None):
    validate_directory(directory)
    lock=open_regular(directory,LOCK,os.O_CREAT|os.O_RDWR)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        previous=transition.prior(read_record(directory))
        restored=None
        last=None
        while True:
            data=next_packet(source)
            if data is None:return
            if restored is None:
                frame=restored=transition.continuity(previous,data)
            else:
                frame=transition.new.decode(data)
                verify_watermark(frame,last)
            if last is None or frame["snapshotSha256"]!=last["snapshotSha256"]:
                def barrier():
                    if frame["snapshot"]["revision"]==barrier_revision:
                        outputs.write(b"B");outputs.flush()
                        require(gate is not None and os.read(gate,1)==b"R","Transition replacement not released")
                raw_write(directory,transition.envelope(previous,restored,frame),barrier)
            last=frame
            outputs.write(b"A");outputs.flush()
    finally:
        os.close(lock)

def create_publisher(directory,preview,run,old_epoch,new_epoch,previous_digest,barrier_revision=None,gate=None):
    # Same one-in-flight, one newest-unsent path as latest_snapshot. At initialization
    # no message is in flight: the first delivered frame is written immediately and
    # cannot be coalesced, even while its disk acknowledgment remains pending.
    command=[sys.executable,__file__,"worker",str(directory),str(preview),run,old_epoch,new_epoch,previous_digest]
    return Publisher(directory,preview,run,new_epoch,barrier_revision,gate,worker=command)

def seed(directory,transition,raw):
    validate_directory(directory)
    lock=open_regular(directory,LOCK,os.O_CREAT|os.O_RDWR)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            os.stat(LATEST,dir_fd=directory,follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise ValueError("Predecessor directory must be new")
        previous=transition.prior(raw)
        raw_write(directory,canonical(previous),lambda:None)
    finally:
        os.close(lock)

def publish(command,directory,preview,run,old_epoch,new_epoch,pin):
    with create_publisher(directory,preview,run,old_epoch,new_epoch,pin) as publisher:
        with subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              env=child_environment()) as authority:
            try:
                result=drain(authority,publisher)
                return result,publisher.finish()
            finally:
                if authority.poll() is None:authority.kill();authority.wait(timeout=TIMEOUT)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest="operation",required=True)
    for mode in ("prepare","publish","inspect","worker"):
        sub=subs.add_parser(mode)
        sub.add_argument("directory")
        sub.add_argument("preview",type=Path)
        sub.add_argument("run")
        sub.add_argument("old_epoch")
        sub.add_argument("new_epoch")
        sub.add_argument("old_digest")
        if mode in ("prepare","publish"):
            sub.add_argument("replay_release",type=Path)
            sub.add_argument("receipt",type=Path)
        if mode=="worker":sub.add_argument("--test-barrier",type=int,nargs=2)
    args=parser.parse_args()
    transition=Transition(args.preview,args.run,args.old_epoch,args.new_epoch,args.old_digest)
    if args.operation=="worker":
        options=args.test_barrier or [None,None]
        publish_worker(int(args.directory),transition,sys.stdin.buffer,sys.stdout.buffer,*options)
        return 0
    if args.operation in ("prepare","publish"):
        fingerprints(args.replay_release)
    if args.operation=="prepare":
        inspected=subprocess.run(engine_command(args.replay_release,"engine-inspect-checkpoint",["--checkpoint",args.receipt]),
                                 capture_output=True,timeout=TIMEOUT,env=child_environment())
        require(inspected.returncode==0 and not inspected.stderr and 0<len(inspected.stdout)<=4096,"Predecessor inspection failed")
        raw=canonical(json.loads(inspected.stdout)["checkpoint"])
        transition.prior(raw)
        Path(args.directory).mkdir(mode=0o700)
    fd=open_directory(args.directory)
    try:
        if args.operation=="prepare":seed(fd,transition,raw)
        if args.operation in ("prepare","inspect"):
            result=TransitionReader(fd,transition).read()
            print(canonical(result).decode("ascii"))
            return 0 if result["status"] in ("historical","priorOnly") else 1
        command=engine_command(args.replay_release,"snapshot-resume-pipe",["--checkpoint",args.receipt,"--restart-epoch",args.new_epoch])
        result,publication=publish(command,fd,args.preview,args.run,args.old_epoch,args.new_epoch,args.old_digest)
        print(canonical(dict(kind="finitePersistedEpochTransition",authority=dict(exitCode=result.exit_code,
            diagnostic=result.diagnostic.decode("ascii"),received=result.received),publication=publication)).decode("ascii"))
        return 0 if result.exit_code==0 and result.received==9 and result.diagnostic==TERMINAL_DIAGNOSTIC and (
            publication["status"]=="published") else 1
    finally:
        os.close(fd)

if __name__=="__main__":
    try: raise SystemExit(main())
    except (OSError,ValueError,KeyError,RecursionError,subprocess.TimeoutExpired) as error:
        print(f"Local epoch transition failed: {error}",file=sys.stderr)
        raise SystemExit(1)
