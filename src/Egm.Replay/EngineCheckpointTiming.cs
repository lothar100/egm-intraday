using System.Diagnostics;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

internal static class EngineCheckpointTiming
{
    private const int Trials = 3;

    internal sealed class Observer(Dictionary<string, List<long>> stages)
    {
        internal string? ReceiptSha256 { get; set; }
        internal int Cut { get; set; }
        internal SnapshotFrame? Prefix { get; set; }
        internal SnapshotFrame? FirstAction { get; set; }

        internal long Start() => Stopwatch.GetTimestamp();
        internal void Observe(string stage, long start)
        {
            long elapsed = Stopwatch.GetTimestamp() - start;
            if (elapsed < 0) throw new InvalidDataException("Local monotonic timing clock regressed.");
            stages[stage].Add(elapsed);
        }
    }

    internal static void RequireFixture(PaperScenario scenario, RiskPolicy policy, int age)
    {
        if (scenario.QuoteSha256 != "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e" ||
            scenario.ScenarioSha256 != "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee" ||
            policy.MaxPotentialUnits != 4 || age != 250)
            throw new InvalidDataException("Timing accepts only the frozen synthetic risk fixture and its fixed policy.");
    }

    internal static void Write(string quotes, string scenarioPath, string policyPath, int age,
        string receipt, string restartEpoch, Stream output)
    {
        Dictionary<string, List<long>> stages = new(StringComparer.Ordinal)
        {
            ["receiptJsonEncodeAndMemoryWrite"] = [],
            ["boundedReceiptFileRead"] = [],
            ["parseFrozenInputsRebuildPrefixAndVerifyReceipt"] = [],
            ["epochRebindAndDecodedObserverFrameVerification"] = [],
            ["firstResumedActionAdvanceAndFrameDecode"] = [],
            ["firstUninterruptedActionAdvanceAndFrameDecode"] = []
        };
        Observer? original = null;
        string? uninterruptedFrameSha = null;
        for (int trial = 0; trial < Trials; trial++)
        {
            var observe = new Observer(stages);
            using var resumed = new MemoryStream();
            if (!EngineCheckpoint.WriteObserved(quotes, scenarioPath, policyPath, age, null, receipt, restartEpoch,
                    EngineCheckpointOutput.ResumeReport, resumed, observe))
                throw new InvalidDataException("Timing run faulted; no successful measurement report produced.");
            if (observe.Prefix is null || observe.ReceiptSha256 is null ||
                original is not null && (original.ReceiptSha256 != observe.ReceiptSha256 ||
                    original.Prefix != observe.Prefix || original.FirstAction != observe.FirstAction))
                throw new InvalidDataException("Checkpoint timing run changed its verified input or frame.");
            original ??= observe;

            using var memory = new MemoryStream();
            EngineCheckpoint.WriteObserved(quotes, scenarioPath, policyPath, age, observe.Cut, null, null,
                EngineCheckpointOutput.Receipt, memory, observe);
            if (SnapshotCodec.Hash(memory.ToArray()) != observe.ReceiptSha256)
                throw new InvalidDataException("Timed in-memory receipt differs from verified disk receipt.");

            var (scenario, policy) = RiskRehearsal.LoadPinned(quotes, scenarioPath, policyPath);
            RequireFixture(scenario, policy, age);
            using var uninterrupted = new IncrementalRiskAuthority(scenario, policy, age);
            for (int i = 0; i < observe.Cut; i++)
                if (uninterrupted.Advance() != EngineStep.ActionPublished)
                    throw new InvalidDataException("Uninterrupted timing comparator failed before the cut.");
            if (SnapshotCodec.Decode(uninterrupted.Read()!) != observe.Prefix)
                throw new InvalidDataException("Uninterrupted timing comparator changed the prefix.");
            long start = observe.Start();
            var step = uninterrupted.Advance();
            if (observe.FirstAction is { } first)
            {
                if (step != EngineStep.ActionPublished)
                    throw new InvalidDataException("Uninterrupted timing comparator has no matching action.");
                var reference = SnapshotCodec.Decode(uninterrupted.Read()!);
                observe.Observe("firstUninterruptedActionAdvanceAndFrameDecode", start);
                if (reference.Snapshot != (first.Snapshot with { Epoch = reference.Snapshot.Epoch }))
                    throw new InvalidDataException("Resumed first action differs from the uninterrupted native frame.");
                if (uninterruptedFrameSha is not null && uninterruptedFrameSha != reference.SnapshotSha256)
                    throw new InvalidDataException("Uninterrupted timing comparator changed across trials.");
                uninterruptedFrameSha = reference.SnapshotSha256;
            }
            else if (step != EngineStep.Completed)
                throw new InvalidDataException("No suffix action sample requires a completed native scope.");
        }

        var verified = original!;
        var report = new
        {
            schemaVersion = 1, kind = "offlineCheckpointTiming", offlineOnly = true,
            clock = "localMonotonicStopwatch", frequencyHz = Stopwatch.Frequency, highResolution = Stopwatch.IsHighResolution,
            eventClock = "recordedFixtureUtcNotStopwatch", quantileMethod = "nearestRankCeilNPercent",
            filesystemDurabilityMeasured = false, trials = Trials, afterActions = verified.Cut,
            checkpointReceiptSha256 = verified.ReceiptSha256,
            prefixFrameSha256 = verified.Prefix!.SnapshotSha256,
            resumedFirstActionFrameSha256 = verified.FirstAction?.SnapshotSha256,
            uninterruptedFirstActionFrameSha256 = uninterruptedFrameSha,
            firstActionComparison = verified.FirstAction is null ? "noSuffixAction" : "equalAfterEpochNormalization",
            stages = stages.Select(stage =>
            {
                long[] sorted = stage.Value.Order().ToArray();
                long? Rank(int percent) => sorted.Length == 0 ? null : sorted[(sorted.Length * percent + 99) / 100 - 1];
                return new { stage = stage.Key, sampleCount = sorted.Length, samples = stage.Value,
                    min = sorted.Length == 0 ? (long?)null : sorted[0], p50 = Rank(50), p95 = Rank(95), p99 = Rank(99), max = Rank(100) };
            }).ToArray()
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }
}
