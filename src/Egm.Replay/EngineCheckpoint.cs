using Egm.Snapshot;
using System.Text.Json;

namespace Egm.Replay;

internal enum EngineCheckpointOutput { Receipt, Inspection, ResumeReport, ResumePipe }

internal static class EngineCheckpoint
{
    internal static bool Write(string quotes, string scenarioPath, string policyPath, int age,
        int? requestedCut, string? checkpointPath, string? restartEpoch, EngineCheckpointOutput mode, Stream output)
    {
        byte[]? saved = checkpointPath is null ? null : PaperScenario.ReadBounded(checkpointPath, "engineCheckpointByteLimit", 4096);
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
        var receipt = new
        {
            schemaVersion = 1, kind = "incrementalEngineCheckpoint", engine.Current.RunId, afterActions = cut,
            quoteLineRead = quoteLine, verificationEpoch = engine.Current.Epoch, before.SnapshotSha256
        };
        var canonical = JsonSerializer.SerializeToUtf8Bytes(receipt, QuoteReplayReader.Json);
        if (saved is null)
        {
            Write(output, canonical);
            return true;
        }
        if (saved.Length != canonical.Length + 1 || saved[^1] != (byte)'\n' ||
            !saved.AsSpan(0, canonical.Length).SequenceEqual(canonical))
            throw new InvalidDataException("engineCheckpointMismatch: receipt differs from the verified prefix.");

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

        // Publish only after verifying the receipt and proving the restored state is unchanged.
        if (mode == EngineCheckpointOutput.ResumePipe) return SnapshotPipe.Write(engine, output);

        var suffix = new List<SnapshotFrame>();
        EngineStep result;
        while ((result = engine.Advance()) is EngineStep.ActionPublished or EngineStep.Completed)
        {
            suffix.Add(SnapshotCodec.Decode(engine.Read()!));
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
