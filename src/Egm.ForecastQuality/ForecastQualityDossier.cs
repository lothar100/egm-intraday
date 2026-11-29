using System.Buffers.Binary;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

using Egm.Replay;
using ForecastQualityNative = Egm.Replay.StrategyStudy.ForecastQualityNative;

namespace Egm.ForecastQuality;

internal static class ForecastQualityDossier
{
    private const string BarrierProtocol = ForecastQualityNative.BarrierProtocol;
    private const long LabelHorizon = ForecastQualityNative.HorizonTicks;
    private const long LabelWindow = ForecastQualityNative.WindowTicks;
    private const string QualityProtocol = "synthetic-chronological-forecast-quality-v1";
    private const string QualityResponse = "authored-executable-barrier-vector-v1";
    private const string QualitySource = "synthetic-strategy";
    private const string QualityInstrument = "DEMO";
    private const string QualitySide = "long";
    private const int QualityPpm = 1_000_000;
    private const int QualityAgeTicks = 2_500_000; // Fixed synthetic 250 ms, including equality.
    private const int QualityPayloadBytes = 4 << 10;
    private static readonly string[] QualityClasses = ["TARGET_FIRST", "STOP_FIRST", "TIMEOUT"];
    private static readonly int[] QualityEdges = [0, 250_000, 500_000, 750_000, QualityPpm];
    private static readonly UTF8Encoding QualityUtf8 = new(false, true);
    private static readonly JsonSerializerOptions QualityJson = new(QuoteReplayReader.Json) { MaxDepth = 9 };
    private static readonly JsonDocumentOptions QualityDocument = new() { MaxDepth = 9, AllowDuplicateProperties = false };

    private sealed record QualityPlan(int SchemaVersion, string Protocol, string RunId, DateTimeOffset ReferenceFrozenAtUtc,
        QualityCase[] Cases);
    private sealed record QualityCase(string Id, string Split, DateTimeOffset StartAtUtc, string RequestId,
        long InputCutoffOffsetTicks, long RequestOffsetTicks, long DeadlineOffsetTicks, long ObserverCutOffsetTicks,
        long? CaptureCompleteThroughOffsetTicks, DateTimeOffset? LabelAvailableAtUtc);
    private sealed record QualityCaptures(int SchemaVersion, string Protocol, string RunId, QualityCapture[] Cases);
    private sealed record QualityCapture(string Id, string RequestId, long? ObserverReceivedOffsetTicks, string? RawPayload);
    private sealed record QualityPayload(int SchemaVersion, string Contract, string RequestSha256, JsonElement DistributionPpm);
    private sealed record QualityVector(int[] Counts, int Denominator);
    private sealed record QualityResult(int? ObservedClass, string LabelReason, string ForecastState, QualityVector? Forecast,
        bool InFrozenReference = false);
    private sealed record QualityPair(int ObservedClass, QualityVector Forecast);
    private sealed record QualityRatio(long Numerator, long Denominator);
    private sealed record QualityLog(string State, int MatchedCount, int ZeroObservedProbabilityCount, string? MeanNaturalLogLoss);

    internal static void WriteForecastQuality(string studyPath, string studyPin, string planPath, string planPin,
        string capturesPath, string capturesPin, Stream output)
    {
        var study = PinnedSyntheticInput.Read(studyPath, 512 << 10, studyPin, "synthetic quality study");
        var plan = PinnedSyntheticInput.Read(planPath, 64 << 10, planPin, "synthetic quality plan");
        var captures = PinnedSyntheticInput.Read(capturesPath, 160 << 10, capturesPin, "synthetic quality captures");
        using var studyDocument = JsonDocument.Parse(study, QualityDocument);
        using var planDocument = JsonDocument.Parse(plan, QualityDocument);
        using var captureDocument = JsonDocument.Parse(captures, QualityDocument);
        if (studyDocument.RootElement.Deserialize<StudyInput>(QualityJson) is not { SchemaVersion: 1, Sessions.Length: >= 2 and <= 32 } input ||
            planDocument.RootElement.Deserialize<QualityPlan>(QualityJson) is not { SchemaVersion: 1, Protocol: QualityProtocol } schedule ||
            captureDocument.RootElement.Deserialize<QualityCaptures>(QualityJson) is not { SchemaVersion: 1, Protocol: QualityProtocol } received ||
            !QualityId(schedule.RunId) || schedule.RunId != received.RunId ||
            schedule.Cases.Length != input.Sessions.Length || received.Cases.Length != input.Sessions.Length ||
            !ForecastQualityNative.ExactUtcClock(planDocument.RootElement.GetProperty("referenceFrozenAtUtc")))
            throw QualityRefusal();

        var results = new List<QualityResult>[2] { [], [] };
        var caseIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var requestIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        DateTimeOffset? priorEnd = null;
        bool evaluationSeen = false;
        var studyRows = studyDocument.RootElement.GetProperty("sessions");
        var caseRows = planDocument.RootElement.GetProperty("cases");
        var captureRows = captureDocument.RootElement.GetProperty("cases");
        for (int i = 0; i < input.Sessions.Length; i++)
        {
            if (input.Sessions[i] is not { Quotes.Length: >= 1 and <= 128 } session ||
                schedule.Cases[i] is not { } row || received.Cases[i] is not { } capture ||
                !QualityId(row.Id) || !caseIds.Add(row.Id) || !QualityId(row.RequestId) || !requestIds.Add(row.RequestId) ||
                session.Id != row.Id || capture.Id != row.Id || capture.RequestId != row.RequestId ||
                session.Split != row.Split || row.Split is not ("dev" or "eval") || session.StartAtUtc != row.StartAtUtc ||
                !ForecastQualityNative.ExactUtcClock(studyRows[i].GetProperty("startAtUtc")) || !ForecastQualityNative.ExactUtcClock(caseRows[i].GetProperty("startAtUtc")) ||
                row.StartAtUtc > DateTimeOffset.MaxValue.AddSeconds(-15) || row.StartAtUtc < priorEnd)
                throw QualityRefusal();
            var end = row.StartAtUtc.AddSeconds(15);
            priorEnd = end;
            bool development = row.Split == "dev";
            if (development && (evaluationSeen || end > schedule.ReferenceFrozenAtUtc) ||
                !development && row.StartAtUtc < schedule.ReferenceFrozenAtUtc)
                throw QualityRefusal();
            if (!development) evaluationSeen = true;

            var rawCase = caseRows[i];
            if (!QualityTicks(rawCase, "inputCutoffOffsetTicks", row.InputCutoffOffsetTicks) ||
                !QualityTicks(rawCase, "requestOffsetTicks", row.RequestOffsetTicks) ||
                !QualityTicks(rawCase, "deadlineOffsetTicks", row.DeadlineOffsetTicks) ||
                !QualityTicks(rawCase, "observerCutOffsetTicks", row.ObserverCutOffsetTicks) ||
                !QualityTicks(rawCase, "captureCompleteThroughOffsetTicks", row.CaptureCompleteThroughOffsetTicks) ||
                !QualityTicks(captureRows[i], "observerReceivedOffsetTicks", capture.ObserverReceivedOffsetTicks) ||
                row.InputCutoffOffsetTicks > row.RequestOffsetTicks || row.RequestOffsetTicks > row.ObserverCutOffsetTicks ||
                row.ObserverCutOffsetTicks >= row.DeadlineOffsetTicks ||
                capture.ObserverReceivedOffsetTicks.HasValue != (capture.RawPayload is not null))
                throw QualityRefusal();
            if (row.LabelAvailableAtUtc.HasValue &&
                (!ForecastQualityNative.ExactUtcClock(rawCase.GetProperty("labelAvailableAtUtc")) ||
                 row.CaptureCompleteThroughOffsetTicks is not { } through ||
                 row.LabelAvailableAtUtc < row.StartAtUtc.AddTicks(through)))
                throw QualityRefusal();

            var native = ForecastQualityNative.ReadSession(session, end);
            var (status, vector) = QualityForecast(schedule.RunId, row, capture, session, native);
            // Development uses a separate declared label-assay cut, not a claim of a response.
            // In evaluation, never turn a missing or different receipt into an anchor.
            if (!development && capture.ObserverReceivedOffsetTicks != row.ObserverCutOffsetTicks)
            {
                results[1].Add(new(null, "noObservedResponseAtPlannedCut", status, vector));
                continue;
            }

            var label = ForecastQualityNative.LabelSession(session, row.ObserverCutOffsetTicks,
                row.CaptureCompleteThroughOffsetTicks, native);
            int? observed = label.Label is null ? null : Array.IndexOf(QualityClasses, label.Label);
            if (observed is < 0 || observed.HasValue && (label.TerminalOffsetTicks is not { } terminal ||
                row.LabelAvailableAtUtc < row.StartAtUtc.AddTicks(terminal)))
                throw QualityRefusal();
            bool inReference = development && observed.HasValue && row.LabelAvailableAtUtc < schedule.ReferenceFrozenAtUtc;
            if (!development && observed.HasValue && row.LabelAvailableAtUtc is null)
                results[1].Add(new(null, "labelAvailabilityUnattested", status, vector));
            else
                results[development ? 0 : 1].Add(new(observed, label.Reason, status, vector, inReference));
        }
        if (results[0].Count == 0 || results[1].Count == 0) throw QualityRefusal();

        var earlierClasses = Enumerable.Range(0, QualityClasses.Length)
            .Select(k => results[0].Count(r => r.InFrozenReference && r.ObservedClass == k)).ToArray();
        int earlierCount = earlierClasses.Sum();
        QualityVector? reference = earlierCount == 0 ? null : new(earlierClasses, earlierCount);
        var overlaps = results[1].Where(r => r.ObservedClass.HasValue && r.Forecast is not null)
            .Select(r => new QualityPair(r.ObservedClass!.Value, r.Forecast!)).ToArray();
        QualityPair[] pairs = reference is null ? [] : overlaps;
        var report = new
        {
            schemaVersion = 1, protocol = QualityProtocol, kind = "syntheticChronologicalForecastQuality",
            syntheticOnly = true, providerCalled = false, calibratorFitted = false, calibrationClaim = false,
            tradingAuthority = false, economicsComputed = false, blinded = false,
            barrierProtocol = BarrierProtocol, responseContract = QualityResponse, classes = QualityClasses,
            studySha256 = studyPin, planSha256 = planPin, capturesSha256 = capturesPin,
            syntheticMaxSourceAgeTicks = QualityAgeTicks, horizonTicksFromAnchorReceipt = LabelHorizon,
            referenceDefinition = "native-development-label-with-attested-availability-strictly-before-freeze-independent-of-response",
            referenceFrozenAtUtc = schedule.ReferenceFrozenAtUtc,
            development = new
            {
                opportunities = results[0].Count,
                nativeResolved = results[0].Count(r => r.ObservedClass.HasValue),
                attestedBeforeFreeze = earlierCount,
                classCounts = earlierClasses, reference
            },
            evaluation = new
            {
                opportunities = results[1].Count, eligibleAndResolved = overlaps.Length,
                eligibleUnresolved = results[1].Count(r => r.ObservedClass is null && r.Forecast is not null),
                abstainedResolved = results[1].Count(r => r.ObservedClass.HasValue && r.Forecast is null),
                abstainedUnresolved = results[1].Count(r => r.ObservedClass is null && r.Forecast is null),
                forecastStates = QualityCounts(results[1].Select(r => r.ForecastState)),
                unresolvedReasons = QualityCounts(results[1].Where(r => r.ObservedClass is null).Select(r => r.LabelReason)),
                resolvedClassCounts = Enumerable.Range(0, QualityClasses.Length)
                    .Select(k => results[1].Count(r => r.ObservedClass == k)).ToArray(),
                matchedPairs = pairs.Length,
                matchedClassCounts = Enumerable.Range(0, QualityClasses.Length)
                    .Select(k => pairs.Count(r => r.ObservedClass == k)).ToArray(),
                forecast = QualityScores(pairs, r => r.Forecast, QualityPpm),
                earlierReference = QualityScores(pairs, _ => reference!, earlierCount)
            },
            reliabilityEdgesPpm = QualityEdges
        };
        byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(report, QualityJson);
        if (bytes.Length >= 32 << 10) throw QualityRefusal();
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static bool QualityId(string text) => text.Length is >= 1 and <= 32 && char.IsAsciiLetter(text[0]) &&
        text.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');

    private static bool QualityTicks(JsonElement obj, string field, long? ticks)
    {
        var value = obj.GetProperty(field);
        return ticks.HasValue
            ? ticks is >= 0 and < LabelWindow && value.GetRawText() == ticks.Value.ToString(CultureInfo.InvariantCulture)
            : value.ValueKind == JsonValueKind.Null;
    }

    private static (string Status, QualityVector? Forecast) QualityForecast(string run, QualityCase row,
        QualityCapture capture, StudySession session, QuoteAudit[] native)
    {
        if (capture.ObserverReceivedOffsetTicks is not { } arrived) return ("missingResponse", null);
        if (arrived < row.RequestOffsetTicks) return ("receiptBeforeRequest", null);
        if (arrived >= row.DeadlineOffsetTicks) return ("lateResponse", null);
        if (arrived != row.ObserverCutOffsetTicks) return ("observerCutMismatch", null);

        var prefix = native.TakeWhile(a => (a.Quote.ReceivedAtUtc - session.StartAtUtc).Ticks <= row.InputCutoffOffsetTicks).ToArray();
        var effective = prefix.LastOrDefault(a => a.Result is not (QuoteResult.Duplicate or QuoteResult.OutOfOrder));
        if (effective is null || !effective.EntryDataReady) return ("inputNotReady", null);
        long available = (effective.Quote.ReceivedAtUtc - session.StartAtUtc).Ticks;
        long source = (effective.Quote.EventAtUtc - session.StartAtUtc).Ticks;
        if (arrived - source > QualityAgeTicks) return ("staleInput", null);
        string expected = QualityRequest(run, row, source, available, QualityPrefix(session, prefix.Length));
        string packet = capture.RawPayload!;
        try
        {
            byte[] raw = QualityUtf8.GetBytes(packet);
            if (raw.Length is 0 or > QualityPayloadBytes) return ("malformedResponse", null);
            using var doc = JsonDocument.Parse(raw, QualityDocument);
            if (doc.RootElement.Deserialize<QualityPayload>(QualityJson) is not { SchemaVersion: 1 } payload)
                return ("malformedResponse", null);
            if (payload.Contract != QualityResponse || payload.RequestSha256 != expected)
                return ("requestBindingMismatch", null);
            var values = ProbabilityReceiptRehearsal.Decode(payload.DistributionPpm);
            if (values is null) return ("invalidDistribution", null);
            return ("eligibleAuthoredResponse", new([values.TargetFirst, values.StopFirst, values.Timeout], QualityPpm));
        }
        catch (Exception error) when (error is JsonException or InvalidOperationException or EncoderFallbackException)
        {
            return ("malformedResponse", null);
        }
    }

    private static string QualityPrefix(StudySession session, int count)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        hash.AppendData("egm:quality-quote-prefix:v1\0"u8);
        Span<byte> prefixSize = stackalloc byte[4];
        for (int i = 0; i < count; i++)
        {
            var raw = QualityUtf8.GetBytes(session.Quotes[i].GetRawText());
            BinaryPrimitives.WriteInt32BigEndian(prefixSize, raw.Length);
            hash.AppendData(prefixSize);
            hash.AppendData(raw);
        }
        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }

    private static string QualityRequest(string run, QualityCase row, long source, long available, string prefix)
    {
        static string Number(long n) => n.ToString(CultureInfo.InvariantCulture);
        // ASCII, NUL-delimited, with exact UTC ticks and the completed inclusive receipt prefix.
        // Neither an outcome, the full tape pin, nor any case outside this prefix enters the digest.
        return PinnedSyntheticInput.Hash(QualityUtf8.GetBytes(string.Join('\0', "egm:quality-request:v1", QualityProtocol,
            QualityResponse, BarrierProtocol, QualitySource, QualityInstrument, QualitySide, Number(LabelHorizon), run,
            row.Id, row.Split, Number(row.StartAtUtc.UtcTicks), row.RequestId, Number(row.InputCutoffOffsetTicks),
            Number(row.RequestOffsetTicks), Number(row.DeadlineOffsetTicks), Number(row.ObserverCutOffsetTicks),
            Number(source), Number(available), prefix)));
    }

    private static object[] QualityCounts(IEnumerable<string> states) => states.GroupBy(x => x, StringComparer.Ordinal)
        .OrderBy(x => x.Key, StringComparer.Ordinal).Select(x => (object)new { state = x.Key, count = x.Count() }).ToArray();

    private static object QualityScores(QualityPair[] pairs, Func<QualityPair, QualityVector> choose, int denominator)
    {
        long sum = 0;
        double logs = 0;
        int impossible = 0;
        foreach (var row in pairs)
        {
            var vector = choose(row);
            for (int k = 0; k < QualityClasses.Length; k++)
            {
                long error = vector.Counts[k] - (k == row.ObservedClass ? denominator : 0);
                sum = checked(sum + error * error);
            }
            int observedProbability = vector.Counts[row.ObservedClass];
            if (observedProbability == 0) impossible++;
            else logs += Math.Log((double)denominator / observedProbability);
        }
        return new
        {
            brierMean = pairs.Length == 0 ? null : new QualityRatio(sum, checked((long)pairs.Length * denominator * denominator)),
            logLoss = new QualityLog(pairs.Length == 0 ? "empty" : impossible == 0 ? "finite" : "unbounded",
                pairs.Length, impossible, pairs.Length == 0 || impossible != 0 ? null :
                (logs / pairs.Length).ToString("F9", CultureInfo.InvariantCulture)),
            reliability = Enumerable.Range(0, QualityClasses.Length).Select(k => new
            {
                outcome = QualityClasses[k],
                bands = Enumerable.Range(0, QualityEdges.Length - 1).Select(j =>
                {
                    int low = QualityEdges[j], high = QualityEdges[j + 1], count = 0, observed = 0;
                    long predicted = 0;
                    foreach (var pair in pairs)
                    {
                        int p = choose(pair).Counts[k];
                        long scaled = p * (long)QualityPpm;
                        if (scaled < low * (long)denominator ||
                            (high == QualityPpm ? scaled > high * (long)denominator : scaled >= high * (long)denominator))
                            continue;
                        count++;
                        observed += pair.ObservedClass == k ? 1 : 0;
                        predicted += p;
                    }
                    return new
                    {
                        lowPpm = low, highPpm = high, highInclusive = high == QualityPpm,
                        count, observed, predictedMean = count == 0 ? null : new QualityRatio(predicted, count * (long)denominator),
                        observedRate = count == 0 ? null : new QualityRatio(observed, count)
                    };
                }).ToArray()
            }).ToArray()
        };
    }

    private static InvalidDataException QualityRefusal() => new("Invalid synthetic forecast-quality evidence.");
}
