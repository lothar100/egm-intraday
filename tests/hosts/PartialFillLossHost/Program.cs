using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Loader;
using System.Text.Json;
using Egm.Snapshot;

// Closed fixture test host for real worker loss during a synchronous Flush.
// Nothing here is callable in the normal Replay entry point, and no producer is resumed after r5.
internal static class Program
{
    private const string Epoch = "partial-fill-loss-fixture";
    private const string GateId = "test-stream-flush-sigstop-v1";
    private const string CheckpointPin = "cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e";
    private const string QuotePin = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioPin = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee";
    private const string PolicyPin = "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057";
    private static readonly string[] ReleaseMembers = [
        "Egm.Replay.dll", "Egm.Replay.deps.json", "Egm.Replay.runtimeconfig.json", "Egm.Snapshot.dll"
    ];
    private sealed record BuildIndex(int SchemaVersion, Dictionary<string, string> Files);
    private sealed record EvidenceScope(string GateId, string CheckpointSha256, string BuildIndexSha256,
        string QuoteSha256, string ScenarioSha256, string PolicySha256);
    private sealed record FixturePaths(string Quotes, string Scenario, string Policy, string Checkpoint);
    private sealed record Witness(int SchemaVersion, string Kind, EvidenceScope Scope,
        byte[] RestoredR4Frame, byte[] ObservedR5Frame);
    private sealed record ProcessLoss(int SchemaVersion, string Kind, string WitnessSha256,
        int StoppedAfterRevision, int StopSignal, int ExitSignal, bool SameChildStoppedAndReaped,
        int FramedObservationCount, bool NoTrailingBytes, bool CheckpointWasByteIdentical);
    private sealed record Historic(int Revision, string Epoch, string SnapshotSha256, int HeldUnits,
        int ReservedBuyUnits, int PotentialUnits, string? WorkingOrderId, SnapshotAction? LastAction);

    internal static int Main(string[] args)
    {
        try
        {
            Require(OperatingSystem.IsLinux(), "Linux test host only.");
            Require(args.Length is 8 or 12, "Expected test mode and exact inputs.");
            var mode = args[0];
            Require(mode == "gate" && args.Length == 8 || mode == "reconcile" && args.Length == 12,
                "Unsupported test mode.");
            var replay = LoadVerifiedRelease(args[1], args[2], args[3]);
            var fixtures = CheckFixtures(args[4], args[5], args[6]);
            var scope = new EvidenceScope(GateId, CheckpointPin, args[3], QuotePin, ScenarioPin, PolicyPin);
            if (mode == "gate")
            {
                Require(int.TryParse(args[7], out int stopSignal) && stopSignal == 19,
                    "Missing Linux test stop signal.");
                using var gated = new StopAtR5Flush(Console.OpenStandardOutput(), stopSignal);
                RunNative(replay, fixtures, "ResumePipe", Epoch, gated);
                throw new InvalidDataException("Gated native child returned without its required process loss.");
            }
            Require(args[7] == Epoch, "Expected the fixed witness epoch.");
            Reconcile(replay, fixtures, scope, args[8], args[9], args[10], args[11]);
            return 0;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or
            InvalidOperationException or ArgumentException or JsonException or TargetInvocationException or BadImageFormatException or InvalidDataException)
        {
            Console.Error.WriteLine($"Partial-fill-loss test host refused: {error.GetBaseException().Message}");
            return 1;
        }
    }

    private static Assembly LoadVerifiedRelease(string folder, string indexPath, string digest)
    {
        var indexBytes = Bound(indexPath, 8192);
        Require(SnapshotCodec.IsDigest(digest) && SnapshotCodec.Hash(indexBytes) == digest,
            "External Release index pin did not verify.");
        var index = JsonSerializer.Deserialize<BuildIndex>(indexBytes, SnapshotCodec.Json);
        Require(index is { SchemaVersion: 1 } && index.Files.Count == ReleaseMembers.Length &&
            ReleaseMembers.All(p => index.Files.TryGetValue(p, out string? pin) && SnapshotCodec.IsDigest(pin)),
            "Incomplete Release index.");
        byte[]? executable = null;
        foreach (string member in ReleaseMembers)
        {
            var raw = Bound(Path.Combine(folder, member), 5 << 20);
            Require(SnapshotCodec.Hash(raw) == index!.Files[member], "Release member did not verify.");
            if (member == "Egm.Replay.dll") executable = raw;
        }
        // The test project imports only this pinned dependency built by the regular offline runner.
        string actualDependency = typeof(SnapshotCodec).Assembly.Location;
        Require(SnapshotCodec.Hash(Bound(actualDependency, 5 << 20)) == index!.Files["Egm.Snapshot.dll"],
            "Loaded Snapshot dependency does not match verified Release bytes.");
        using var captured = new MemoryStream(executable!, writable: false);
        return AssemblyLoadContext.Default.LoadFromStream(captured);
    }

    private static FixturePaths CheckFixtures(string folder, string checkpoint, string checkpointPin)
    {
        var paths = new FixturePaths(Path.Combine(folder, "synthetic-quotes.jsonl"),
            Path.Combine(folder, "synthetic-risk-scenario.json"), Path.Combine(folder, "synthetic-risk-policy.json"),
            checkpoint);
        Require(checkpointPin == CheckpointPin && SnapshotCodec.Hash(Bound(checkpoint, 4096)) == CheckpointPin &&
            SnapshotCodec.Hash(Bound(paths.Quotes, 128 << 10)) == QuotePin &&
            SnapshotCodec.Hash(Bound(paths.Scenario, 64 << 10)) == ScenarioPin &&
            SnapshotCodec.Hash(Bound(paths.Policy, 64 << 10)) == PolicyPin, "Fixed tape or durable r4 pin differs.");
        return paths;
    }

    private static void RunNative(Assembly replay, FixturePaths files, string mode, string? epoch, Stream stream)
    {
        // Exact known type/method/signature only. Links to the actual frozen Release; no copied engine.
        var open = replay.GetType("Egm.Replay.EngineCheckpoint", throwOnError: true)!;
        var enumType = replay.GetType("Egm.Replay.EngineCheckpointOutput", throwOnError: true)!;
        var signature = new[] { typeof(string), typeof(string), typeof(string), typeof(int), typeof(int?),
            typeof(string), typeof(string), enumType, typeof(Stream) };
        MethodInfo? method = open.GetMethod("Write", BindingFlags.Static | BindingFlags.NonPublic, null, signature, null);
        Require(method?.ReturnType == typeof(bool), "Missing exact native checkpoint signature.");
        object? result = method!.Invoke(null, [files.Quotes, files.Scenario, files.Policy, 250, null,
            files.Checkpoint, epoch, Enum.Parse(enumType, mode), stream]);
        Require(result is true, "Native checkpoint operation did not succeed.");
    }

    private static void Reconcile(Assembly replay, FixturePaths fixtures, EvidenceScope scope,
        string witnessPath, string witnessPin, string lossPath, string lossPin)
    {
        // Existing inspection verifies/reconstructs only the durable prefix, not F2 or a later step.
        using var inspected = new MemoryStream();
        RunNative(replay, fixtures, "Inspection", null, inspected);
        using var doc = JsonDocument.Parse(inspected.ToArray());
        var root = doc.RootElement;
        Require(root.GetProperty("status").GetString() == "checkpointNotCurrent" &&
            root.GetProperty("afterActions").GetInt32() == 4 && root.GetProperty("quoteLineRead").GetInt32() == 4 &&
            !root.GetProperty("current").GetBoolean() && !root.GetProperty("terminalStateVerified").GetBoolean(),
            "Native checkpoint inspection was not the historical r4.");
        var old = SnapshotCodec.Decode(System.Text.Encoding.UTF8.GetBytes(root.GetProperty("checkpoint").GetRawText()));
        var original = old.Snapshot;
        Require(original is { Revision: 4, Epoch: "incremental-fixture-epoch",
            State: { Complete: false, HeldUnits: 2, ContingentBuyUnits: 2, PotentialUnits: 4, MaxPotentialUnits: 4,
                WorkingOrderId: "B", LastAction: { Index: 4, Line: 4, Id: "C2", Type: "requestCancel", Outcome: "accepted" } } },
            "Unexpected native durable r4 state.");
        // This is independent fixture arithmetic/identity, not execution or an authority advance.
        var restored = original with { Epoch = Epoch };
        var expectedNext = restored with { Revision = 5, State = restored.State with
            { HeldUnits = 3, ContingentBuyUnits = 1, LastAction = new(5, 7, "F2", "fill", "accepted", null) } };

        string witnessStatus = "witnessMissing";
        Historic? observed = null;
        if (witnessPath != "-" && lossPath != "-")
        {
            try
            {
                var witnessBytes = Bound(witnessPath, 8192);
                var lossBytes = Bound(lossPath, 4096);
                witnessStatus = "independentWitnessOrLossPinMismatch";
                if (SnapshotCodec.IsDigest(witnessPin) && SnapshotCodec.IsDigest(lossPin) &&
                    SnapshotCodec.Hash(witnessBytes) == witnessPin && SnapshotCodec.Hash(lossBytes) == lossPin)
                {
                    witnessStatus = "witnessOrLossProvenanceRejected";
                    var w = JsonSerializer.Deserialize<Witness>(witnessBytes, SnapshotCodec.Json);
                    var death = JsonSerializer.Deserialize<ProcessLoss>(lossBytes, SnapshotCodec.Json);
                    if (w is { SchemaVersion: 1, Kind: "syntheticUncheckpointedFillWitness" } && w.Scope == scope &&
                        death is { SchemaVersion: 1, Kind: "syntheticFlushGateProcessLoss", StoppedAfterRevision: 5,
                            StopSignal: 19, ExitSignal: 9, SameChildStoppedAndReaped: true, FramedObservationCount: 2,
                            NoTrailingBytes: true, CheckpointWasByteIdentical: true } && death.WitnessSha256 == witnessPin)
                    {
                        var seenOld = SnapshotCodec.Decode(w.RestoredR4Frame);
                        var seenNext = SnapshotCodec.Decode(w.ObservedR5Frame);
                        witnessStatus = "wrongOrStaleSuccessor";
                        if (seenOld.Snapshot == restored && seenNext.Snapshot == expectedNext &&
                            w.RestoredR4Frame.AsSpan().SequenceEqual(SnapshotCodec.Encode(restored)) &&
                            w.ObservedR5Frame.AsSpan().SequenceEqual(SnapshotCodec.Encode(expectedNext)))
                        {
                            observed = Historical(seenNext);
                            witnessStatus = "exactObservedUncheckpointedFill";
                        }
                    }
                }
            }
            catch (Exception ex) when (ex is FileNotFoundException or DirectoryNotFoundException) { witnessStatus = "witnessMissing"; }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or
                ArgumentException or InvalidOperationException or InvalidDataException)
            {
                witnessStatus = "invalidWitnessBytes";
            }
        }

        var report = new
        {
            schemaVersion = 1, kind = "syntheticPartialFillLossEvidence", syntheticOnly = true,
            testHostGate = GateId, checkpointSha256 = CheckpointPin,
            recoveryLock = true, entryAuthorized = false, serviceOrBrokerAuthorityVerified = false,
            current = (Historic?)null, historicalDurableCheckpoint = Historical(old),
            historicalObservedUncheckpointedFill = observed, witnessStatus,
            verifiedHistoricalProcessLoss = observed is not null, cancellationAcknowledgmentVerified = false,
            newlyCommittedEngineCheckpoint = false, nativeAdvancesBeyondDurablePrefix = 0
        };
        using var output = Console.OpenStandardOutput();
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, SnapshotCodec.Json));
        output.WriteByte((byte)'\n');
    }

    private static Historic Historical(SnapshotFrame frame) => new(frame.Snapshot.Revision, frame.Snapshot.Epoch,
        frame.SnapshotSha256, frame.Snapshot.State.HeldUnits, frame.Snapshot.State.ContingentBuyUnits,
        frame.Snapshot.State.PotentialUnits, frame.Snapshot.State.WorkingOrderId, frame.Snapshot.State.LastAction);

    private static byte[] Bound(string path, int max)
    {
        using var stream = File.OpenRead(path);
        var raw = new byte[max + 1];
        int n = stream.ReadAtLeast(raw, raw.Length, throwOnEndOfStream: false);
        Require(n is > 0 && n <= max, "Invalid bounded fixture input.");
        return raw[..n];
    }

    private static void Require(bool pass, string reason)
    {
        if (!pass) throw new InvalidDataException(reason);
    }

    private sealed class StopAtR5Flush(Stream destination, int sigStop) : Stream
    {
        private readonly MemoryStream frameBuffer = new();
        private int frames;
        public override bool CanRead => false;
        public override bool CanWrite => true;
        public override bool CanSeek => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override void SetLength(long value) => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => Write(buffer.AsSpan(offset, count));
        public override void Write(ReadOnlySpan<byte> buffer)
        {
            Require(frameBuffer.Length + buffer.Length <= SnapshotCodec.ByteLimit + 4, "Excess test frame bytes.");
            frameBuffer.Write(buffer);
        }

        public override void Flush()
        {
            var wire = frameBuffer.ToArray();
            frameBuffer.Position = 0;
            var (status, raw) = SnapshotFraming.Read(frameBuffer);
            Require(status == FrameReadStatus.Message && frameBuffer.Position == frameBuffer.Length, "Incomplete test flush.");
            var decoded = SnapshotCodec.Decode(raw!);
            Require(frames < 2 && decoded.Snapshot.Revision == 4 + frames && decoded.Snapshot.Epoch == Epoch &&
                raw!.AsSpan().SequenceEqual(SnapshotCodec.Encode(decoded.Snapshot)), "Unexpected test frame order or bytes.");
            frameBuffer.SetLength(0);
            frameBuffer.Position = 0;
            destination.Write(wire);
            destination.Flush(); // Actual pipe receives the whole r5 before the host-only gate.
            if (++frames == 2)
            {
                Console.Error.WriteLine($"test-r5-synchronous-flush-gate:{SnapshotCodec.Hash(raw)}");
                Console.Error.Flush();
                if (Kill(Environment.ProcessId, sigStop) != 0)
                    throw new InvalidOperationException("Could not stop the isolated test child at its Flush callback.");
                // Even an external SIGCONT cannot let this test ever call Advance after the observed r5.
                throw new InvalidOperationException("The stopped fixture host was resumed instead of reaped.");
            }
        }
    }

    [DllImport("libc", EntryPoint = "kill", SetLastError = true)]
    private static extern int Kill(int process, int signal);
}
