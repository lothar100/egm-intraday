using System.Text.Json;

namespace Egm.Omarchy.Preview;

internal sealed record VerifiedPaperComparison(VerifiedPaperArchive Baseline, VerifiedPaperArchive Candidate,
    int SharedAnchors, int CombinedAnchors, int CommonPrefix, ArchivedOrderAction? BaselineNext, ArchivedOrderAction? CandidateNext);

internal static class ArchivedPaperComparison
{
    internal static VerifiedPaperComparison Load(string baselineDirectory, string baselinePin, string candidateDirectory, string candidatePin)
    {
        var baseline = ReadSide("Baseline", baselineDirectory, baselinePin);
        var candidate = ReadSide("Candidate", candidateDirectory, candidatePin);
        var left = baseline.Recap;
        var right = candidate.Recap;
        if (left.QuoteSha256 != right.QuoteSha256 || left.MaxQuoteAgeMs != right.MaxQuoteAgeMs ||
            left.QuoteCount != right.QuoteCount)
            throw new InvalidDataException("Archives must name the same quote bytes, quote age setting and quote count.");
        if (!left.QuoteGateCounts.SequenceEqual(right.QuoteGateCounts))
            throw new InvalidDataException("Archives disagree on recorded quote-gate counts.");

        var combinedGates = Anchors(baseline);
        int sharedAnchors = 0;
        foreach (var (line, gate) in Anchors(candidate))
        {
            if (combinedGates.TryAdd(line, gate)) continue;
            if (gate != combinedGates[line])
                throw new InvalidDataException(FormattableString.Invariant($"Archives disagree on the recorded gate for quote line {line}."));
            ++sharedAnchors;
        }
        var gateCounts = left.QuoteGateCounts.ToDictionary(g => g.Reason, g => g.Count, StringComparer.Ordinal);
        if (combinedGates.Values.GroupBy(g => g).Any(g => g.Count() > gateCounts[g.Key]))
            throw new InvalidDataException("Combined recorded gate anchors exceed the shared quote-gate counts.");

        int prefix = 0;
        while (prefix < baseline.Timeline.Length && prefix < candidate.Timeline.Length &&
            baseline.Timeline[prefix] == candidate.Timeline[prefix]) ++prefix;
        var leftNext = prefix < baseline.Timeline.Length ? baseline.Timeline[prefix] : null;
        var rightNext = prefix < candidate.Timeline.Length ? candidate.Timeline[prefix] : null;

        return new(baseline, candidate, sharedAnchors, combinedGates.Count, prefix, leftNext, rightNext);
    }

    internal static object Present(VerifiedPaperComparison comparison)
    {
        var (baseline, candidate, sharedAnchors, combinedAnchors, prefix, leftNext, rightNext) = comparison;
        var left = baseline.Recap;
        var right = candidate.Recap;
        return new
        {
            schemaVersion = 1, kind = "omarchyArchivedPaperComparison", status = "endedNotCurrent",
            syntheticOnly = true, readOnly = true, controlsAvailable = false, liveAvailable = false,
            performanceComparisonAvailable = false,
            sharedInput = new
            {
                left.QuoteSha256, left.MaxQuoteAgeMs, left.QuoteCount, left.QuoteGateCounts,
                jointlyAnchoredQuoteCount = sharedAnchors, combinedAnchoredQuoteCount = combinedAnchors
            },
            sameRecordedScenario = left.ReproductionScenarioSha256 == right.ReproductionScenarioSha256,
            sameRecordedBuildFingerprints = baseline.RecordedBuildSha256.SequenceEqual(candidate.RecordedBuildSha256),
            sameVerifiedArtifactBytes = left.LedgerSha256 == right.LedgerSha256 && baseline.RecapSha256 == candidate.RecapSha256 &&
                baseline.ReceiptSha256 == candidate.ReceiptSha256,
            comparisonBasis = "recordedActionIndex",
            commonRecordedActionPrefixCount = prefix,
            firstDifferentRecordedAction = leftNext is null && rightNext is null ? null :
                new { actionIndex = prefix + 1, baseline = leftNext, candidate = rightNext },
            baseline = Summary(baseline),
            candidate = Summary(candidate),
            note = "Checks saved artifacts and consistency of recorded gate anchors; does not rerun quote decisions, attest a build or authenticate the sender. Booked simulated cash is not profit or loss."
        };
    }

    private static Dictionary<long, string> Anchors(VerifiedPaperArchive a) =>
        a.Timeline.GroupBy(row => row.QuoteLine).ToDictionary(rows => rows.Key, rows => rows.First().QuoteGate);

    private static object Summary(VerifiedPaperArchive archive)
    {
        var s = archive.Recap;
        return new
        {
            archive.ManifestSha256, archive.FixtureCase, s.ReproductionScenarioSha256, archive.RecordedBuildSha256,
            s.LedgerSha256, archive.ReceiptSha256, archive.RecapSha256, s.ActionCount, fillCount = s.Fills.Length,
            rejectedActionCount = s.Rejections.Length,
            bookedSimulatedCash = s.BookedCash,
            finalRecordedExposure = new
            {
                disposition = s.PositionUnits == 0 && s.WorkingOrder is null ? "flatInReplay" : "unresolvedAtReplayEnd",
                heldUnits = s.PositionUnits,
                s.WorkingOrder
            }
        };
    }

    private static VerifiedPaperArchive ReadSide(string side, string directory, string pin)
    {
        try { return ArchivedPaperTimeline.Read(directory, pin); }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or OverflowException
            or InvalidDataException or ArgumentException or InvalidOperationException or FormatException or KeyNotFoundException)
        {
            throw new InvalidDataException($"{side} archive: {error.Message}", error);
        }
    }
}
