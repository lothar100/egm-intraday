using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal static class SyntheticReplayTechnicalEvidence
{
    private const int MaxAgeMs = 250;
    private static readonly (string Id, string Sha, int Rows)[] Accepted =
    [
        ("published-23-row-replay", "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e", 23),
        ("100ns-age-boundaries", "34d407bc42ad8a95910c7fcd52ef967df1b14702d21853119c1ea2c5375c00eb", 7)
    ];

    private sealed record Quantiles(int SampleCount, long? Min, long? P50, long? P95, long? P99, long? Max);
    private sealed record PhysicalTiming(long Line, long Sequence, QuoteKind QuoteKind, QuoteResult GateResult,
        long SignedSourceToReceiptTicks, long? PreviousPhysicalReceiptDeltaTicks);
    private sealed record Jump(long Line, long PriorHighWater, long NewSequence, long SkippedAtArrivalCount,
        QuoteKind QuoteKind, QuoteResult GateResult);
    private sealed record LowerArrival(long Line, long PriorHighWater, long Sequence, QuoteResult GateResult);
    private sealed record LocalSample(long Line, long StopwatchTicks);
    private sealed record LocalProcessing(string Clock, long FrequencyHz, string MeasurementScope, string Exclusions,
        bool PerformanceThresholdApplied, bool LivePathMeasured, LocalSample[] Samples, Quantiles DecodeAndGateTicks);

    internal static void Write(string path, bool measureLocally, Stream output)
    {
        var raw = PaperScenario.ReadBounded(path, "replayTechnicalByteLimit");
        var inputSha = Convert.ToHexStringLower(SHA256.HashData(raw));
        var selected = Accepted.SingleOrDefault(x => x.Sha == inputSha);
        if (selected.Id is null)
            throw new InvalidDataException("Expected an exact pinned synthetic technical replay tape.");
        var tape = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true).GetString(raw);
        using var input = new StringReader(tape);
        var reader = new QuoteReplayReader(MaxAgeMs);
        using var replay = reader.Read(Lines(input)).GetEnumerator();
        var rows = new List<QuoteAudit>(selected.Rows);
        var elapsed = new List<LocalSample>(selected.Rows);
        while (true)
        {
            long started = measureLocally ? Stopwatch.GetTimestamp() : 0;
            if (!replay.MoveNext()) break;
            // Only the successful MoveNext is measured: physical line retrieval, JSON decode and existing gate.
            long ended = measureLocally ? Stopwatch.GetTimestamp() : 0;
            var row = replay.Current;
            rows.Add(row);
            if (measureLocally)
            {
                if (ended < started) throw new InvalidOperationException("Local stopwatch regressed.");
                elapsed.Add(new(row.Line, ended - started));
            }
        }
        if (rows.Count != selected.Rows) throw new InvalidDataException("Unexpected physical row inventory in pinned replay.");

        var timings = new List<PhysicalTiming>(rows.Count);
        var jumps = new List<Jump>();
        var lower = new List<LowerArrival>();
        using var legacy = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        long? highWater = null;
        DateTimeOffset? previousReceipt = null;
        foreach (var row in rows)
        {
            var q = row.Quote;
            legacy.AppendData(JsonSerializer.SerializeToUtf8Bytes(row, QuoteReplayReader.Json));
            legacy.AppendData([(byte)'\n']); // Existing Linux legacy audit uses LF per physical row.
            timings.Add(new(row.Line, q.Sequence, q.Kind, row.Result, (q.ReceivedAtUtc - q.EventAtUtc).Ticks,
                previousReceipt is { } prior ? (q.ReceivedAtUtc - prior).Ticks : null));
            previousReceipt = q.ReceivedAtUtc;
            if (highWater is { } high)
            {
                if (q.Sequence < high) lower.Add(new(row.Line, high, q.Sequence, row.Result));
                if (q.Sequence > high && q.Sequence - high > 1)
                    jumps.Add(new(row.Line, high, q.Sequence, q.Sequence - high - 1, q.Kind, row.Result));
            }
            highWater = highWater is { } previousHigh ? Math.Max(previousHigh, q.Sequence) : q.Sequence;
        }

        var semantic = new
        {
            tapeId = selected.Id,
            inputSha256 = inputSha,
            legacyAuditSha256 = Convert.ToHexStringLower(legacy.GetHashAndReset()),
            source = rows[0].Quote.Source,
            instrument = rows[0].Quote.Instrument,
            clock = "authoredSyntheticComparableUtc",
            timestampTickNanoseconds = 100,
            quantileMethod = "nearestRankCeilNPercent",
            maxQuoteAgeMs = MaxAgeMs,
            maxQuoteAgeTicks = TimeSpan.FromMilliseconds(MaxAgeMs).Ticks,
            physicalRowCount = rows.Count,
            readyRowCount = rows.Count(r => r.EntryDataReady),
            blockedRowCount = rows.Count(r => !r.EntryDataReady),
            firstPhysicalSequence = rows[0].Quote.Sequence,
            lastPhysicalSequence = rows[^1].Quote.Sequence,
            observedSequenceHighWater = highWater,
            gateResultCounts = rows.GroupBy(r => r.Result).OrderBy(g => g.Key)
                .Select(g => new { result = g.Key, count = g.Count() }).ToArray(),
            sourceToReceiptSigned100Ns = Summarize(timings.Select(r => r.SignedSourceToReceiptTicks)),
            sourceToReceiptNonnegative100Ns = Summarize(timings.Where(r => r.SignedSourceToReceiptTicks >= 0)
                .Select(r => r.SignedSourceToReceiptTicks)),
            sourceToReceiptReadyOnly100Ns = Summarize(timings.Where(r => r.GateResult == QuoteResult.Ready)
                .Select(r => r.SignedSourceToReceiptTicks)),
            futureTimestampLines = timings.Where(r => r.SignedSourceToReceiptTicks < 0).Select(r => r.Line).ToArray(),
            atExactAgeLimitLines = timings.Where(r => r.SignedSourceToReceiptTicks == TimeSpan.FromMilliseconds(MaxAgeMs).Ticks)
                .Select(r => r.Line).ToArray(),
            adjacentPhysicalReceiptSpacing100Ns = Summarize(timings.Where(r => r.PreviousPhysicalReceiptDeltaTicks.HasValue)
                .Select(r => r.PreviousPhysicalReceiptDeltaTicks!.Value)),
            tiedAdjacentReceipts = timings.Count(r => r.PreviousPhysicalReceiptDeltaTicks == 0),
            observedForwardJumps = jumps,
            observedLowerSequenceArrivals = lower,
            completeCaptureEstablished = false,
            physicalArrivalCoverage = jumps.Count == 0 ? "notEstablished" : "observedForwardJumpsHistoryNotHealed",
            timingRows = timings
        };
        LocalProcessing? localProcessing = measureLocally
            ? new("monotonicStopwatch", Stopwatch.Frequency, "inProcessPhysicalRowMoveNextDecodeAndGate",
                "excludesFileCaptureHashOutputEofAndAnyTransport", false, false, elapsed.ToArray(),
                Summarize(elapsed.Select(r => r.StopwatchTicks)))
            : null;

        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticReplayTechnicalEvidence", syntheticOnly = true,
            establishesUptime = false, establishesPerformanceSla = false, establishesLivePath = false,
            establishesFullOperationalTrack = false, makesTradingDecision = false,
            semantic, localProcessing
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static IEnumerable<string> Lines(TextReader text)
    {
        while (text.ReadLine() is { } line) yield return line;
    }

    private static Quantiles Summarize(IEnumerable<long> samples)
    {
        var sorted = samples.Order().ToArray();
        if (sorted.Length == 0) return new(0, null, null, null, null, null);
        long Rank(int p) => sorted[(sorted.Length * p + 99) / 100 - 1]; // Exact one-based ceiling N*p/100.
        return new(sorted.Length, sorted[0], Rank(50), Rank(95), Rank(99), sorted[^1]);
    }
}
