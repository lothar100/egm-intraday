"""Bounded no-IP, read-only Paper Recovery fixtures. Not an ordered suite."""
import csv
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
REF = HERE / "paper-recovery-status"
MANIFEST = "3d61aed292aa7d2125075522962541c3a751c391eb10ce344a00560eed0d8aa4"
OLD = "095c3833dc85f1a760d535704b5e1ae489c97d0e97b0f1f01fa05ba37fc1418b"
NEW = "c8e30b6e6a4590e6633bb13eb26f4a3fa7fd8cfae5bec04e8c86f41ca83832a6"
HEAD = "fenced-paper-head.json"
LOCK = ".fenced-paper.lock"
ENROLLMENT = "gate-comparison-enrollment.json"
GATES = ("updateOffer.jsonl", "staleSnapshotOffer.jsonl", "readySnapshotOffer.jsonl")
REFUSAL = b"Synthetic paper recovery request declined.\n"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def record(p, body):
    p.write_bytes(body)


def json_line(obj):
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def inventory(root):
    result = {}
    for p in sorted((root, *root.rglob("*"))):
        s = p.lstat()
        assert s.st_uid == os.getuid()
        assert stat.S_ISDIR(s.st_mode) or stat.S_ISREG(s.st_mode)
        assert stat.S_IMODE(s.st_mode) == (0o700 if stat.S_ISDIR(s.st_mode) else 0o600)
        if stat.S_ISREG(s.st_mode):
            assert s.st_nlink == 1
        result[p.relative_to(root).as_posix()] = [s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid,
            s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns, None if p.is_dir() else sha(p.read_bytes())]
    return result


class WatchReads:
    """Observe only our staged regular inputs. Ignore atime; no ptrace."""
    OPEN, ACCESS, CLOSE_READ = 0x20, 0x1, 0x10
    CHANGE = 0x2 | 0x4 | 0x8 | 0x40 | 0x80 | 0x100 | 0x200 | 0x400 | 0x800
    OVERFLOW, IGNORED = 0x4000, 0x8000

    def __init__(self, root, existing):
        self.by_wd = {}
        libc = ctypes.CDLL(None, use_errno=True)
        init = libc.inotify_init1
        init.argtypes, init.restype = [ctypes.c_int], ctypes.c_int
        watch = libc.inotify_add_watch
        watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        watch.restype = ctypes.c_int
        self.fd = init(os.O_NONBLOCK | os.O_CLOEXEC)
        assert self.fd >= 0, ctypes.get_errno()
        try:
            for name, info in existing.items():
                isdir = stat.S_ISDIR(info[2])
                mask = self.CHANGE if isdir else self.CHANGE | self.OPEN | self.ACCESS | self.CLOSE_READ
                wd = watch(self.fd, os.fsencode(root / name), mask)
                assert wd >= 0 and wd not in self.by_wd, (name, wd, ctypes.get_errno())
                self.by_wd[wd] = name
        except BaseException:
            os.close(self.fd)
            raise

    def finish(self):
        events = []
        try:
            while True:
                try:
                    data = os.read(self.fd, 16 * 1024)
                except BlockingIOError:
                    break
                assert data
                pos = 0
                while pos < len(data):
                    wd, flags, cookie, name_length = struct.unpack_from("iIII", data, pos)
                    assert not flags & (self.OVERFLOW | self.IGNORED)
                    assert wd in self.by_wd
                    pos += 16 + name_length
                    assert pos <= len(data)
                    events.append([self.by_wd[wd], flags])
                    assert len(events) <= 400
        finally:
            os.close(self.fd)
        return events


def read_proof(child):
    info = Path(f"/proc/{child.pid}/stat").read_text()
    tail = info[info.index(")") + 2:].split()
    return {"pid": child.pid, "startTicks": int(tail[19])}


def run_checked(label, command, root, out, stdout_expected, stderr_expected, status_expected, opens_expected):
    before = inventory(root)
    record(out / f"{label}.input-before.json", json_line(before))
    watch = WatchReads(root, before)
    identity = None
    t1 = time.time_ns()
    child = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        identity = read_proof(child)
        stdout, stderr = child.communicate(timeout=15)
        assert len(stdout) <= 16_384 and len(stderr) <= 4096
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
        events = watch.finish()
    t2 = time.time_ns()
    record(out / f"{label}.stdout", stdout)
    record(out / f"{label}.stderr", stderr)
    record(out / f"{label}.status", f"{child.returncode}\n".encode())
    record(out / f"{label}.owned.json", json_line({**identity, "startUnixNs": t1, "endUnixNs": t2,
        "exit": child.returncode, "stdoutEOF": True, "stderrEOF": True, "argv": list(map(str, command))}))
    record(out / f"{label}.io.json", json_line(events))
    after = inventory(root)
    record(out / f"{label}.input-after.json", json_line(after))
    assert before == after, label
    assert not any(flags & WatchReads.CHANGE for _, flags in events), (label, events)
    assert (child.returncode, stdout, stderr) == (status_expected, stdout_expected, stderr_expected), (
        label, child.returncode, stdout, stderr)
    actual = [p for p, mask in events if mask & WatchReads.OPEN]
    assert actual == opens_expected, (label, actual, opens_expected)


def load():
    manifest = (REF / "exact-role-pins.tsv").read_bytes()
    assert sha(manifest) == MANIFEST
    roles = {}
    for digest, size, name in csv.reader(manifest.decode("ascii").splitlines(), delimiter="\t"):
        role = (REF / name).read_bytes()
        assert name not in roles and len(role) == int(size) and sha(role) == digest
        roles[name] = role
    assert len(roles) == 38
    assert set(roles) == {p.relative_to(REF).as_posix() for p in REF.rglob("*") if p.is_file()} - {"exact-role-pins.tsv"}
    assert sha(roles["received/committed-r5.json"]) == OLD and sha(roles["received/committed-r8.json"]) == NEW
    for rev in (5, 8):
        assert roles[f"received/committed-r{rev}.json"] == (HERE/"paper-hydration"/"oracle"/f"committed-r{rev}.json").read_bytes()
    input_files = ENROLLMENT, *GATES
    for filename in input_files:
        assert roles[f"controls/{filename}"] == (HERE/"paper-hydration"/"controls"/filename).read_bytes()
    return roles


def stage(out, label, plan, corpus, quote_edge=None):
    root = out / label
    root.mkdir(mode=0o700)
    for slot, rev in (("observed-r5", 5), ("observed-r8", 8), ("mismatch", 5)):
        state = root / slot / "hydration-book"
        state.parent.mkdir(mode=0o700)
        state.mkdir(mode=0o700)
        record(state / LOCK, b"")
        record(state / HEAD, corpus[f"received/committed-r{rev}.json"])
    quote = root / "quote-controls"
    quote.mkdir(mode=0o700)
    for filename in (ENROLLMENT, *GATES):
        if filename == GATES[2] and quote_edge == "missing":
            continue
        actual = GATES[1] if filename == GATES[2] and quote_edge == "wrong-blob" else filename
        record(quote / filename, corpus[f"controls/{actual}"])
    record(root / "selected-plan.json", plan)
    assert not (root / "missing").exists()
    return root


def book_reads(slot):
    return [f"{slot}/hydration-book/{item}" for item in (LOCK, HEAD)]


def quote_reads(name):
    return [f"quote-controls/{ENROLLMENT}", f"quote-controls/{name}"]


# A separate, private, test-only reflection witness. It invokes only the same
# codec and pure typed projection, not the CLI, mutator, gate harness or I/O.
PROBE = r"""
using System;
using System.IO;
using System.Globalization;
using System.Reflection;
using System.Text.Json;
using System.Security.Cryptography;

static void Need(bool value)
{
    if (!value) throw new Exception("Recovery typed assertion declined.");
}
static object? Field(object instance, string name) =>
    instance.GetType().GetProperty(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)!.GetValue(instance);
static byte[] Load(string path, string hash)
{
    var bytes = File.ReadAllBytes(path);
    Need(Convert.ToHexStringLower(SHA256.HashData(bytes)) == hash);
    return bytes;
}
const BindingFlags HiddenStatic = BindingFlags.Static | BindingFlags.NonPublic;
var a = Assembly.LoadFrom(args[0]);
var codec = a.GetType("Egm.Replay.HydrationWire")!.GetMethod("Decode", HiddenStatic)!;
var app = a.GetType("HydrationAuthority")!;
var project = app.GetMethod("ProjectRecoveryBook", HiddenStatic)!;
var quote = app.GetMethod("RecoveryQuoteObservations", HiddenStatic)!;
var first = Load(args[1], args[2]);
var second = Load(args[3], args[4]);
var foreign = Load(args[5], args[6]);
object saved5 = codec.Invoke(null, [first,1])!;
object saved8 = codec.Invoke(null, [second,2])!;
object wrong8 = codec.Invoke(null, [foreign,2])!;
Need((string?)Field(wrong8, "PredecessorSha256") == new string('0',64));
foreach (var (head, rev, leaves, cancel, pending) in new[]{
    (saved5,5,1,"C2",true), (saved8,8,0,"A1",false)})
{
    var view = project.Invoke(null, [head])!;
    Need((int?)Field(view,"Index") == rev && (bool?)Field(view,"WallCurrent") == false &&
        (bool?)Field(view,"OperationalPermission") == false && (int?)Field(view,"Held") == 3 &&
        (int?)Field(view,"Reserve") == leaves && (int?)Field(view,"FillCount") == 2 &&
        (string?)Field(view,"Working") == (pending ? "B" : null) &&
        (string?)Field(view,"CancelAction") == cancel && Field(view,"Control")!.ToString() == "Paused");
    Need((string?)Field(view,"Epoch") == (pending ? "paper-authority-writer-v1" : "paper-authority-restarted-v1") &&
        (string?)Field(view,"Predecessor") == (pending ? null : args[2]));
    Need((string?)Field(view,"RunId") == "f994bc4d58240c151606fe5e32ba063a7e125655f4fa29747e51114065f153c6" &&
        (string?)Field(view,"Owner") == "paper-owner-v1" && (string?)Field(view,"Book") == "demo-book-v1" &&
        (string?)Field(view,"Source") == "synthetic" && (string?)Field(view,"Instrument") == "DEMO");
    var order = Field(view, "Order")!;
    Need((string?)Field(order,"OrderId") == "B" && (int?)Field(order,"Original") == 4 &&
        (int?)Field(order,"Filled") == 3 && (int?)Field(order,"Canceled") == (pending ? 0 : 1) &&
        (int?)Field(order,"Outstanding") == leaves && (bool?)Field(order,"CancelPending") == pending);
    var f1 = Field(view,"FirstFill")!; var f2 = Field(view,"SecondFill")!;
    Need((string?)Field(f1,"Id") == "F1" && (string?)Field(f2,"Id") == "F2" &&
        (string?)Field(f1,"Order") == "B" && (string?)Field(f2,"Order") == "B" &&
        (string?)Field(f1,"Side") == "buy" && (string?)Field(f2,"Side") == "buy" &&
        (int?)Field(f1,"Units") == 2 && (int?)Field(f2,"Units") == 1 &&
        (int?)Field(f1,"Cents") == 10003 && (int?)Field(f2,"Cents") == 10005);
}
var observedBook = project.Invoke(null, [saved5])!;
var rejected = false;
try { _ = project.Invoke(null, [wrong8]); }
catch (TargetInvocationException e) when (e.InnerException is InvalidDataException) { rejected = true; }
Need(rejected);
Console.WriteLine("Two typed heads checked; coherent exact rebound r8 with wrong predecessor refused on first-open.");
Console.WriteLine("role\tphysical\tsource\tinstrument\tseq\teventUtc\treceivedUtc\tageMs\tnativeGate\tsha256RawLF");
for (int i=0;i<3;i++)
{
    var role = args[7+i*3]; var raw = Load(args[8+i*3],args[9+i*3]);
    var rows = (Array)quote.Invoke(null, [observedBook,raw,i==0?1:2])!;
    foreach (var row in rows)
    {
        var audit = Field(row!,"Audit")!; var evt = Field(audit,"Quote")!;
        var eventTime = (DateTimeOffset)Field(evt,"EventAtUtc")!;
        var recvTime = (DateTimeOffset)Field(evt,"ReceivedAtUtc")!;
        var age = (long)(recvTime-eventTime).TotalMilliseconds;
        string Utc(DateTimeOffset t) => t.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture);
        Console.WriteLine(string.Join("\t", role, Field(audit,"Line"), Field(evt,"Source"), Field(evt,"Instrument"),
            Field(evt,"Sequence"), Utc(eventTime), Utc(recvTime), age,
            JsonNamingPolicy.CamelCase.ConvertName(Field(audit,"Result")!.ToString()!), Field(row!,"RawPin")));
    }
}
"""


def model_probe(dotnet, authority, feed, out, corpus):
    root = out / "typed-probe"
    root.mkdir(mode=0o700)
    record(root/"Probe.csproj", b'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework><OutputType>Exe</OutputType><Nullable>enable</Nullable><TreatWarningsAsErrors>true</TreatWarningsAsErrors></PropertyGroup></Project>\n')
    record(root/"Program.cs", PROBE.encode())
    for label, args in (
        ("restore", ("restore", root/"Probe.csproj", "--configfile", feed, "-p:ArtifactsPath="+str(root/"artifacts"),
                     "-p:NuGetAudit=false", "-p:RestoreIgnoreFailedSources=false", "-m:1", "-nr:false")),
        ("build", ("build", root/"Probe.csproj", "-c", "Release", "--no-restore", "--artifacts-path", root/"artifacts",
                   "-p:UseSharedCompilation=false", "--warnaserror", "-m:1", "-nr:false")),
        ("typed", (root/"artifacts/bin/Probe/release/Probe.dll", authority,
                   REF/"received/committed-r5.json", OLD, REF/"received/committed-r8.json", NEW,
                   REF/"model-faults/coherent-r8-wrong-predecessor.json",
                   "bdf760cd768e330c386cf25dae241ae12bb27fd9fda028bd09d8d411a66ed4ee",
                   *(x for name in GATES for x in (name.removesuffix(".jsonl"), REF/"controls"/name,
                                                   sha(corpus["controls/"+name]))))),
    ):
        command = (dotnet, *args)
        r = subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        record(out/f"probe-{label}.stdout", r.stdout)
        record(out/f"probe-{label}.stderr", r.stderr)
        record(out/f"probe-{label}.status", f"{r.returncode}\n".encode())
        assert r.returncode == 0 and r.stderr == b"", (label, r.returncode, r.stdout, r.stderr)
        if label == "typed":
            expected = b"Two typed heads checked; coherent exact rebound r8 with wrong predecessor refused on first-open.\n"
            assert r.stdout == expected + corpus["expected/native-quote-rows.tsv"], r.stdout


def main():
    dotnet, authority, feed, out = (Path(a).resolve() for a in sys.argv[1:])
    assert dotnet.name == "dotnet" and authority.name == "PaperHydrationAuthority.dll" and out.is_absolute()
    os.umask(0o077)
    out.mkdir(mode=0o700)
    corpus = load()
    # This read-only production partial cannot call the mutation harness.
    product = (HERE / "PaperHydrationAuthority/PaperRecoveryStatus.cs").read_text()
    assert not re.search(r"\b(?:PaperOrderProcessor|Apply|ApplyEntryControl|Commit|CommitInitial|CommitIfExpected|Advance|Restore|Gate)\s*\(", product)
    assert "new StateStore(Path.Combine(root, request.Slot, \"hydration-book\"), readOnly: true)" in product
    rows = list(csv.DictReader(corpus["expected/cases.tsv"].decode().splitlines(), delimiter="\t"))
    assert len(rows) == 16
    assert sum(int(row["quoteCaptures"]) for row in rows) == 4
    assert sum(int(row["quoteRows"]) for row in rows) == 6
    assert all(row[k]=="0" for row in rows for k in ("ownerConstruction", "nativeApply", "nativeControl", "authorityWrites"))
    expected_opens = {
        "transition": book_reads("observed-r5") * 2 + quote_reads(GATES[0]) +
            book_reads("observed-r8") + book_reads("observed-r5") + book_reads("mismatch") + book_reads("observed-r8"),
        "quotes": book_reads("observed-r5") + [part for gate in GATES for part in (book_reads("observed-r5") + quote_reads(gate))],
        "quote-edge-missing": book_reads("observed-r5") + [f"quote-controls/{ENROLLMENT}"],
        "quote-edge-wrong-blob": book_reads("observed-r5") + quote_reads(GATES[2]),
        "first-r8": book_reads("observed-r8"),
        "no-trust": book_reads("mismatch"),
    }
    for name, opens in expected_opens.items():
        role = "quote-edge" if name.startswith("quote-edge-") else name
        plan = corpus[f"plans/{role}.json"]
        expected = corpus[f"expected/{role}.txt"]
        root = stage(out, name, plan, corpus, name.removeprefix("quote-edge-") if role=="quote-edge" else None)
        command = (dotnet, authority, "recovery-status", root, root/"selected-plan.json", sha(plan))
        run_checked(name, command, root, out, expected, b"", 0, ["selected-plan.json", *opens])
    faults = [name for name in corpus if name.startswith("plan-faults/")]
    assert len(faults) == 17
    for item in faults + ["plans/quotes.json"]:
        bad_pin = item.startswith("plans/")
        label = "wrong-external-pin" if bad_pin else Path(item).stem
        data = corpus[item]
        root = stage(out, label, data, corpus)
        command = (dotnet, authority, "recovery-status", root, root/"selected-plan.json", "0"*64 if bad_pin else sha(data))
        run_checked(label, command, root, out, b"", REFUSAL, 2, ["selected-plan.json"])
    model_probe(dotnet, authority, feed, out, corpus)
    print("Paper Recovery: 6 owned views / 16 exact cards / 4 captured quote checks / 6 native quote rows.")
    print("17 rebound plans plus one wrong outer pin refused before any book/quote read; no owner, Apply, control or store write.")
    print("Actual bounded input-read inventory and byte-equal unchanged private book verified; first-open predecessor tested independently.")


if __name__ == "__main__":
    main()
