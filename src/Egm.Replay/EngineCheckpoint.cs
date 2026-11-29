using Egm.Snapshot;
using System.Text.Json;

namespace Egm.Replay;

internal enum EngineCheckpointOutput { Receipt, Inspection, ResumeReport, ResumePipe }

internal static class EngineCheckpoint
{
    internal static bool Write(string quotes, string scenarioPath, string policyPath, int age,
        int? requestedCut, string? checkpointPath, string? restartEpoch, EngineCheckpointOutput mode, Stream output) =>
        WriteCore(quotes, scenarioPath, policyPath, age, requestedCut, checkpointPath, restartEpoch, mode, output, null);

    internal static bool WriteObserved(string quotes, string scenarioPath, string policyPath, int age,
        int? requestedCut, string? checkpointPath, string? restartEpoch, EngineCheckpointOutput mode, Stream output,
        EngineCheckpointTiming.Observer timing) =>
        WriteCore(quotes, scenarioPath, policyPath, age, requestedCut, checkpointPath, restartEpoch, mode, output, timing);

    private static bool WriteCore(string quotes, string scenarioPath, string policyPath, int age,
        int? requestedCut, string? checkpointPath, string? restartEpoch, EngineCheckpointOutput mode, Stream output,
        EngineCheckpointTiming.Observer? timing)
    {
        long phase = timing?.Start() ?? 0;
        byte[]? saved = checkpointPath is null ? null : PaperScenario.ReadBounded(checkpointPath, "engineCheckpointByteLimit", 4096);
        if (saved is not null)
        {
            timing?.Observe("boundedReceiptFileRead", phase);
            if (timing is not null) timing.ReceiptSha256 = SnapshotCodec.Hash(saved);
        }
        phase = timing?.Start() ?? 0;
        int cut;
        string? savedRun = null;
        if (saved is null) cut = requestedCut!.Value;
        else
        {
            using var doc = JsonDocument.Parse(saved, new JsonDocumentOptions { AllowDuplicateProperties = false });
            var obj = doc.RootElement;
            if (obj.ValueKind != JsonValueKind.Object || !obj.TryGetProperty("afterActions", out var n) ||
                n.ValueKind != JsonValueKind.Number || !n.TryGetInt32(out cut) || cut is < 0 or > 1000 ||
                !obj.TryGetProperty("runId", out var run) || run.ValueKind != JsonValueKind.String ||
                run.GetString() is not { } value || !SnapshotCodec.IsDigest(value))
                throw new InvalidDataException("invalidEngineCheckpoint: expected a bounded cursor and run ID.");
            savedRun = value;
        }
        var (scenario, policy) = RiskRehearsal.LoadPinned(quotes, scenarioPath, policyPath);
        if (timing is not null) EngineCheckpointTiming.RequireFixture(scenario, policy, age);
        if (cut < 0 || cut > scenario.Actions.Length)
            throw new InvalidDataException("engineCheckpointBoundary: cut is outside the scenario.");
        using var engine = new IncrementalRiskAuthority(scenario, policy, age);
        if (savedRun is not null && savedRun != engine.Current.RunId)
            throw new InvalidDataException("engineCheckpointMismatch: different frozen run.");
        for (var i = 0; i < cut; i++)
            if (engine.Advance() != EngineStep.ActionPublished)
                throw new InvalidDataException($"engineCheckpointPrefixFault at action {i + 1}: {engine.FaultReason}");

        var beforeBytes = engine.Read()!;
        var before = SnapshotCodec.Decode(beforeBytes);
        long quoteLine = engine.LastQuoteLine;
        if (saved is null) phase = timing?.Start() ?? 0;
        var canonical = EncodeReceipt(engine.Current.RunId, cut, quoteLine, engine.Current.Epoch, before.SnapshotSha256);
        if (saved is null)
        {
            Write(output, canonical);
            timing?.Observe("receiptJsonEncodeAndMemoryWrite", phase);
            return true;
        }
        if (saved.Length != canonical.Length + 1 || saved[^1] != (byte)'\n' ||
            !saved.AsSpan(0, canonical.Length).SequenceEqual(canonical))
            throw new InvalidDataException("engineCheckpointMismatch: receipt differs from the verified prefix.");

        timing?.Observe("parseFrozenInputsRebuildPrefixAndVerifyReceipt", phase);
        if (timing is not null)
        {
            timing.Cut = cut;
            timing.Prefix = before;
        }

        if (mode == EngineCheckpointOutput.Inspection)
        {
            var inspection = new
            {
                schemaVersion = 1, kind = "incrementalEngineCheckpointInspection", status = "checkpointNotCurrent",
                current = false, readOnly = true, terminalStateVerified = false,
                afterActions = cut, quoteLineRead = quoteLine, checkpoint = before
            };
            Write(output, JsonSerializer.SerializeToUtf8Bytes(inspection, QuoteReplayReader.Json));
            return true;
        }

        phase = timing?.Start() ?? 0;
        var observer = new SnapshotView();
        observer.Attach(engine.Current.RunId);
        Require(observer.Receive(observer.Request(), beforeBytes) == ReadDisposition.Applied, "prior frame");
        engine.RebindEpoch(restartEpoch!);
        var restoredBytes = engine.Read()!;
        Require(observer.Receive(observer.Request(), restoredBytes) == ReadDisposition.ResetRequired && observer.Stale,
            "attach on epoch change");
        observer.Attach(engine.Current.RunId);
        Require(observer.Receive(observer.Request(), restoredBytes) == ReadDisposition.Applied, "verify restarted frame");
        var restored = observer.Current!;
        Require((restored.Snapshot with { Epoch = before.Snapshot.Epoch }) == before.Snapshot &&
            engine.LastQuoteLine == quoteLine, "restore mutated the verified prefix");
        observer.Disconnect();
        timing?.Observe("epochRebindAndDecodedObserverFrameVerification", phase);

        // Publish only after verifying the receipt and proving the restored state is unchanged.
        if (mode == EngineCheckpointOutput.ResumePipe) return SnapshotPipe.Write(engine, output);

        var suffix = new List<SnapshotFrame>();
        EngineStep result;
        while (true)
        {
            bool first = timing is not null && suffix.Count == 0;
            phase = first ? timing!.Start() : 0;
            result = engine.Advance();
            if (result is not (EngineStep.ActionPublished or EngineStep.Completed)) break;
            var frame = SnapshotCodec.Decode(engine.Read()!);
            if (first && result == EngineStep.ActionPublished)
            {
                timing!.Observe("firstResumedActionAdvanceAndFrameDecode", phase);
                timing.FirstAction = frame;
            }
            suffix.Add(frame);
            if (result == EngineStep.Completed) break;
        }
        bool completed = result == EngineStep.Completed;
        Require(engine.Advance() == EngineStep.Terminal, "resume did not stop at its terminal boundary");
        long line = engine.LastQuoteLine;
        observer.Attach(engine.Current.RunId);
        Require(observer.Receive(observer.Request(), engine.Read()) == (completed ? ReadDisposition.Applied : ReadDisposition.Offline) &&
            (completed ? observer.Current?.Snapshot == engine.Current && !observer.Stale :
             observer.Current == restored && observer.Stale && !engine.Current.State.Complete),
            "resume supplied misleading state after a fault");
        var resultReport = new
        {
            schemaVersion = 1, kind = "incrementalEngineResume", engine.Current.RunId,
            runStatus = completed ? "completed" : "faulted", checkpoint = before, restored,
            afterActions = cut, quoteLineReadAtCheckpoint = quoteLine, lastQuoteLine = line,
            engine.Current.Revision, engine.FinalRiskReportSha256, fault = engine.FaultReason,
            observerStale = observer.Stale, suffix
        };
        Write(output, JsonSerializer.SerializeToUtf8Bytes(resultReport, QuoteReplayReader.Json));
        return completed;
    }

    internal static byte[] EncodeReceipt(string runId, int afterActions, long quoteLineRead, string verificationEpoch,
        string snapshotSha256) => JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "incrementalEngineCheckpoint", runId, afterActions, quoteLineRead,
            verificationEpoch, snapshotSha256
        }, QuoteReplayReader.Json);

    private static void Write(Stream output, byte[] bytes)
    {
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static void Require(bool condition, string invariant)
    {
        if (!condition) throw new InvalidDataException($"Engine resume failed invariant: {invariant}.");
    }
}
