"""Finite paper-only local latest-snapshot publication, separate from authority and readers."""
import argparse
from copy import deepcopy
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import struct
import subprocess
import sys
import time

from dot_restart_rehearsal import TERMINAL_DIAGNOSTIC, child_environment, engine_command, fingerprints
from observe_snapshot_detach import DIAGNOSTIC_LIMIT, FRAME_COUNT_LIMIT, FRAME_LIMIT

LATEST, PENDING, LOCK = "latest", ".latest.pending", ".latest.lock"
TIMEOUT = 12

def require(ok, reason):
    if not ok: raise ValueError(reason)

def canonical(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True).encode("ascii")

def validate_directory(fd):
    info = os.fstat(fd)
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
            "Require owner-private mode-0700 directory")

def open_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        validate_directory(fd)
        return fd
    except Exception:
        os.close(fd)
        raise

def open_regular(directory, name, flags, allow_replaced=False):
    fd = os.open(name, flags | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and
                stat.S_IMODE(info.st_mode) == 0o600 and (info.st_nlink == 1 or (allow_replaced and info.st_nlink == 0)),
                "Expected one owner-private regular file")
        return fd
    except Exception:
        os.close(fd)
        raise

def read_raw(directory):
    with os.fdopen(open_regular(directory, LATEST, os.O_RDONLY, allow_replaced=True), "rb") as source:
        size = os.fstat(source.fileno()).st_size
        require(0 < size <= FRAME_LIMIT, "Record exceeds byte limit")
        raw = source.read(FRAME_LIMIT + 1)
        require(len(raw) == size, "Record size changed while reading")
        return raw

class Codec:
    def __init__(self, preview, run, epoch):
        require(re.fullmatch("[a-f0-9]{64}", run) and re.fullmatch("[0-9A-Za-z_.-]{1,64}", epoch),
                "Select exact run and epoch pins")
        self.command = ["dotnet", str(preview), "--historical-snapshot-record", run, epoch]

    def decode(self, raw):
        require(0 < len(raw) <= FRAME_LIMIT, "Record exceeds byte limit")
        p = subprocess.run(self.command, input=raw, capture_output=True, timeout=TIMEOUT, env=child_environment())
        require(p.returncode == 0 and p.stdout == raw + b"\n" and not p.stderr, "Malformed or unpinned snapshot record")
        return json.loads(raw)

def verify_watermark(frame, prior):
    if prior is None: return
    x, y = frame["snapshot"], prior["snapshot"]
    require(x["revision"] >= y["revision"], "Snapshot revision rolled back")
    if x["revision"] == y["revision"]:
        require(frame["snapshotSha256"] == prior["snapshotSha256"], "Snapshot revision conflicted")
        return
    require(not y["state"]["complete"], "Snapshot advanced after completion")
    fields = ("quoteSha256", "scenarioSha256", "maxPotentialUnits")
    require(all(x["state"][f] == y["state"][f] for f in fields), "Snapshot provenance changed")
    if x["state"]["complete"] and x["revision"] == y["revision"] + 1:
        require(dict(x["state"], complete=False) == y["state"], "Consecutive completion changed exposure")

class HistoricalReader:
    """A valid stored projection is historical; rejection never clears the retained watermark."""
    def __init__(self, directory, codec):
        self.directory, self.codec, self._last = directory, codec, None

    def read(self):
        try:
            frame = self.codec.decode(read_raw(self.directory))
            verify_watermark(frame,self._last)
            self._last = frame
            return dict(status="historical", frame=deepcopy(frame))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return dict(status="staleLastKnown" if self._last else "noSnapshot", frame=deepcopy(self._last))

def raw_write(directory, raw, before_replace):
    fd = open_regular(directory, PENDING, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with os.fdopen(fd, "wb") as target:
        target.write(raw)
        target.flush()
        os.fsync(target.fileno())
    before_replace()
    os.replace(PENDING, LATEST, src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)

def publish_worker(directory, codec, source, outputs, barrier_revision=None, gate=None):
    validate_directory(directory)
    lock = open_regular(directory, LOCK, os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try: last = codec.decode(read_raw(directory))
        except FileNotFoundError: last = None
        while True:
            header = source.read(4)
            if not header: return
            require(len(header) == 4, "Truncated publisher packet")
            size, = struct.unpack(">I",header)
            require(0 < size <= FRAME_LIMIT, "Invalid publisher packet size")
            raw = source.read(size)
            require(len(raw) == size, "Truncated publisher payload")
            frame = codec.decode(raw)
            verify_watermark(frame,last)
            def barrier():
                if frame["snapshot"]["revision"] == barrier_revision:
                    outputs.write(b"B"); outputs.flush()
                    require(gate is not None and os.read(gate,1) == b"R", "Publication barrier not released")
            if last is None or frame["snapshotSha256"] != last["snapshotSha256"]:
                raw_write(directory,raw,barrier)
            last=frame
            outputs.write(b"A"); outputs.flush()
    finally:
        os.close(lock)

class Publisher:
    """One framed write in flight, one newer unsent value, and no authority-side filesystem I/O."""
    def __init__(self,directory,preview,run,epoch,barrier_revision=None,gate=None,worker=None):
        command = (worker if worker is not None else
                   [sys.executable, __file__, "worker", str(directory), str(preview), run, epoch])
        fds = (directory,)
        if barrier_revision is not None:
            command += ["--test-barrier",str(barrier_revision),str(gate)]
            fds += (gate,)
        self.child = subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL,pass_fds=fds,bufsize=0,start_new_session=True)
        self.read_fd, self.write_fd = self.child.stdout.fileno(), self.child.stdin.fileno()
        os.set_blocking(self.read_fd,False)
        os.set_blocking(self.write_fd,False)
        require(os.fpathconf(self.write_fd,"PC_PIPE_BUF") >= FRAME_LIMIT+4, "Publisher pipe too small")
        self.inflight = False
        self.waiting = None
        self.failed = False
        self.acks = 0
        self.coalesced = 0

    def __enter__(self): return self
    def __exit__(self,*args):
        self.child.stdin.close()
        self.stop_worker()
        self.child.stdout.close()

    def stop_worker(self):
        if self.child.poll() is None:
            try: os.killpg(self.child.pid, signal.SIGKILL)
            except ProcessLookupError: pass
        self.child.wait(timeout=TIMEOUT)

    def offer(self,framed):
        if self.failed: return
        if self.waiting is not None: self.coalesced += 1
        self.waiting = framed
        self.flush()

    def flush(self):
        if self.failed or self.inflight or self.waiting is None: return
        try:
            require(os.write(self.write_fd,self.waiting) == len(self.waiting), "Non-atomic publisher handoff")
            self.waiting = None
            self.inflight = True
        except (OSError,ValueError):
            # An empty one-packet pipe should never be full. Failure is observer-only.
            self.failed = True
            self.waiting = None

    def acknowledge(self):
        try: events = os.read(self.read_fd,32)
        except BlockingIOError: return
        if events == b"A" and self.inflight:
            self.acks += 1
            self.inflight = False
            self.flush()
        elif events != b"B":
            self.failed = True
            self.waiting = None

    def finish(self, timeout=TIMEOUT):
        # Called only after independently observing the authority exit; it is not on its drain path.
        deadline=time.monotonic()+timeout
        timed_out=False
        with selectors.DefaultSelector() as poll:
            poll.register(self.read_fd,selectors.EVENT_READ)
            while not self.failed and (self.inflight or self.waiting is not None):
                left = deadline-time.monotonic()
                if left <= 0 or not poll.select(left):
                    timed_out=True
                    break
                self.acknowledge()
        self.child.stdin.close()
        try: code=self.child.wait(timeout=max(.01,deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            self.stop_worker()
            timed_out=True
            code=1
        status=("timeout" if timed_out else "failed" if self.failed or code else
                "published" if self.acks else "noSnapshot")
        return dict(status=status, acknowledgments=self.acks, coalesced=self.coalesced)

@dataclass(frozen=True)
class AuthorityResult:
    exit_code: int
    diagnostic: bytes
    received: int

def drain(authority,publisher,received=0,timeout=TIMEOUT):
    deadline=time.monotonic()+timeout
    diag, frame, needed = bytearray(), bytearray(), 4
    with selectors.DefaultSelector() as poll:
        poll.register(authority.stdout,selectors.EVENT_READ,"frames")
        poll.register(authority.stderr,selectors.EVENT_READ,"diag")
        poll.register(publisher.read_fd,selectors.EVENT_READ,"publisher")
        live={"frames","diag"}
        while live:
            left = deadline-time.monotonic()
            require(left > 0,"Authority drain timed out")
            for event, _ in poll.select(left):
                branch=event.data
                if branch == "publisher":
                    publisher.acknowledge()
                    if publisher.failed:
                        poll.unregister(event.fileobj)
                    continue
                limit=needed-len(frame) if branch == "frames" else DIAGNOSTIC_LIMIT-len(diag)+1
                block=os.read(event.fd,limit)
                if not block:
                    require(branch != "frames" or not frame,"Truncated authority frame")
                    poll.unregister(event.fileobj)
                    live.remove(branch)
                    continue
                if branch == "diag":
                    diag+=block
                    require(len(diag)<=DIAGNOSTIC_LIMIT,"Authority diagnostic exceeds bound")
                    continue
                frame+=block
                if len(frame)!=needed: continue
                if needed==4:
                    count,=struct.unpack(">I",frame)
                    require(0<count<=FRAME_LIMIT and received<FRAME_COUNT_LIMIT,"Invalid authority frame size or count")
                    needed+=count
                    continue
                received+=1
                publisher.offer(bytes(frame))
                frame.clear()
                needed=4
    exit_code=authority.wait(timeout=max(.01,deadline-time.monotonic()))
    return AuthorityResult(exit_code,bytes(diag),received)

def run(authority_command, directory, preview, run_id, epoch):
    with Publisher(directory,preview,run_id,epoch) as publisher:
        with subprocess.Popen(authority_command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              env=child_environment()) as authority:
            try:
                result=drain(authority,publisher)
                return result,publisher.finish()
            finally:
                if authority.poll() is None: authority.kill(); authority.wait(timeout=TIMEOUT)

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest="op",required=True)
    for mode in ("publish","inspect","worker"):
        sub=subs.add_parser(mode)
        sub.add_argument("directory")
        sub.add_argument("preview",type=Path)
        sub.add_argument("run")
        sub.add_argument("epoch")
        if mode=="publish": sub.add_argument("replay_release",type=Path)
        if mode=="worker": sub.add_argument("--test-barrier",type=int,nargs=2)
    args=parser.parse_args()
    try:
        codec=Codec(args.preview,args.run,args.epoch)
        if args.op=="worker":
            directory=int(args.directory)
            options=args.test_barrier or [None,None]
            publish_worker(directory,codec,sys.stdin.buffer,sys.stdout.buffer,*options)
        else:
            if args.op=="publish": Path(args.directory).mkdir(mode=0o700)
            directory=open_directory(args.directory)
            try:
                if args.op=="inspect":
                    result=HistoricalReader(directory,codec).read()
                    print(canonical(result).decode("ascii"))
                    raise SystemExit(0 if result["status"]=="historical" else 1)
                fingerprints(args.replay_release)
                command=engine_command(args.replay_release,"snapshot-pipe",[])
                authority,observer=run(command,directory,args.preview,args.run,args.epoch)
                print(canonical(dict(kind="finiteLocalSnapshotPublication",
                    authority=dict(exitCode=authority.exit_code,diagnostic=authority.diagnostic.decode("ascii"),received=authority.received),
                    publication=observer)).decode("ascii"))
                raise SystemExit(0 if authority.exit_code==0 and authority.received==13 and
                    authority.diagnostic==TERMINAL_DIAGNOSTIC and observer["status"]=="published" else 1)
            finally:
                os.close(directory)
    except (OSError,ValueError,subprocess.TimeoutExpired) as error:
        print(f"Local snapshot check failed: {error}",file=sys.stderr)
        raise SystemExit(1)
