using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// A causal accounting rehearsal, never proof of unseen decisions, outcomes or actual human exposure.
internal static class SyntheticResearchLookAudit
{
    private const string CatalogSha256 = "b6ce476b8b31900cf73b594185e5def1c39b4d9b166f711e3442e1ca003d44f9";
    private const int ByteLimit = 128 << 10;
    private const int MaxTick = 1_000_000;
    private sealed record Catalog(int SchemaVersion, Batch[] Batches);
    private sealed record Batch(string Id, string BatchFingerprint, string ReferenceFixtureFingerprint);
    private sealed record Input(int SchemaVersion, Query[] Queries, Receipt[] Receipts);
    private sealed record Query(string Id, int AsOfTick);
    private sealed record Receipt(string ReceiptId, int PhysicalOrdinal, int ObserverTick, AttemptStart? Start,
        AttemptEnd? End, Exposure? Look, Copy? Copy, Coverage? Coverage);
    private sealed record AttemptStart(string AttemptId, string BatchId, string IntentKind);
    private sealed record AttemptEnd(string AttemptId, string Disposition);
    private sealed record Exposure(string OccurrenceId, string AttemptId, string ChoiceKind, string DependenceLabel,
        string? ArtifactFingerprint, bool MetricChanged, bool CostModelChanged);
    private sealed record Copy(string CopyId, string OccurrenceId, string CopyKind, string? ArtifactFingerprint);
    private sealed record Coverage(string State, int ThroughObserverTick, int PriorPhysicalOrdinal);
    private sealed record AttemptFact(AttemptStart Submitted, string ReceiptId, int FirstObservedAtTick, int FirstObservedOrdinal);
    private sealed record ClosureFact(AttemptEnd End, string ReceiptId, int FirstObservedAtTick, int FirstObservedOrdinal);
    private sealed record LookFact(Exposure Evidence, string BatchId, string ReceiptId, int FirstObservedAtTick, int FirstObservedOrdinal);
    private sealed record CopyFact(Copy Evidence, string ReceiptId, int FirstObservedAtTick, int FirstObservedOrdinal);
    private sealed record CoverageFact(Coverage Evidence, string ReceiptId, int FirstObservedAtTick, int PhysicalOrdinal);
    private sealed record AttemptView(AttemptFact Start, ClosureFact? End, string[] ObservedOccurrenceIds);
    private sealed record BatchCount(string BatchId, int AttemptCount, int KnownObservedOccurrenceCount);
    private sealed record LabelCount(string DependenceLabel, int KnownObservedOccurrenceCount);
    private sealed record Cut(string QueryId, int AsOfTick, string CoverageAssessment, int KnownObservedOccurrenceCount,
        int? ExactCapturedOccurrenceCount, int AttemptCount, int NonCountingCopyCount,
        CoverageFact? CoverageEvidence, AttemptView[] Attempts, LookFact[] Looks, CopyFact[] Copies,
        BatchCount[] BatchCounts, LabelCount[] DependenceLabels);

    internal static void Write(string catalogPath, string tapePath, Stream output)
    {
        var catalogBytes = PaperScenario.ReadBounded(catalogPath, "researchLookCatalogLimit", ByteLimit);
        if (!Convert.ToHexStringLower(SHA256.HashData(catalogBytes)).Equals(CatalogSha256, StringComparison.Ordinal))
            throw new InvalidDataException("Expected exact authored multi-batch catalog bytes.");
        var catalog = JsonSerializer.Deserialize<Catalog>(catalogBytes, QuoteReplayReader.Json);
        if (catalog is not { SchemaVersion: 1, Batches.Length: >= 2 and <= 8 })
            throw new InvalidDataException("Invalid authored batch catalog.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var fingerprints = new HashSet<string>(StringComparer.Ordinal);
        if (catalog.Batches.Any(b => b is null || !Tag(b.Id) || !ids.Add(b.Id) ||
            !Fingerprint(b.BatchFingerprint) || !fingerprints.Add(b.BatchFingerprint) ||
            !Fingerprint(b.ReferenceFixtureFingerprint)))
            throw new InvalidDataException("Invalid or duplicate authored batch identity.");

        var input = JsonSerializer.Deserialize<Input>(
            PaperScenario.ReadBounded(tapePath, "researchLookTapeLimit", ByteLimit), QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Queries.Length: >= 1 and <= 40, Receipts.Length: <= 256 })
            throw new InvalidDataException("Expected a bounded authored research-look tape.");
        var queryIds = new HashSet<string>(StringComparer.Ordinal);
        foreach (var q in input.Queries)
            if (q is null || !Tag(q.Id) || !queryIds.Add(q.Id) || !Tick(q.AsOfTick))
                throw new InvalidDataException("Invalid or duplicate research-look historical cutoff.");

        // Validate even malformed hidden suffixes. No valid later receipt may alter earlier knowledge.
        var full = new Prefix(catalog.Batches);
        foreach (var e in input.Receipts) full.Consume(e);
        var cuts = input.Queries.Select(q =>
        {
            var prefix = new Prefix(catalog.Batches);
            foreach (var e in input.Receipts)
            {
                if (e.ObserverTick > q.AsOfTick) break;
                prefix.Consume(e);
            }
            return prefix.Project(q);
        }).ToArray();
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticResearchLookAudit", syntheticOnly = true,
            catalogSha256 = CatalogSha256, predeclaredBatches = catalog.Batches,
            cutoffBasis = "inclusiveObserverTickThenRecordedPhysicalOrder",
            countedUnit = "distinctAuthoredDecisionExposureOccurrence",
            actualResearchCompletenessVerified = false, actualHumanExposureVerified = false, holdoutVerified = false,
            performanceComputed = false, effectiveSampleSizeInferred = false, decisionsAuthorized = false,
            cuts
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private sealed class Prefix(Batch[] batches)
    {
        private readonly Dictionary<string, Receipt> receipts = new(StringComparer.Ordinal);
        private readonly Dictionary<string, AttemptFact> attempts = new(StringComparer.Ordinal);
        private readonly Dictionary<string, ClosureFact> closures = new(StringComparer.Ordinal);
        private readonly Dictionary<string, LookFact> looks = new(StringComparer.Ordinal);
        private readonly Dictionary<string, CopyFact> copies = new(StringComparer.Ordinal);
        private CoverageFact? coverage;
        private int lastTick = 0, physicalOrdinal = 0;

        internal void Consume(Receipt e)
        {
            if (e is null || !Tag(e.ReceiptId) || !Tick(e.ObserverTick) || e.ObserverTick < lastTick ||
                e.PhysicalOrdinal != physicalOrdinal + 1 ||
                (e.Start is null ? 0 : 1) + (e.End is null ? 0 : 1) + (e.Look is null ? 0 : 1) +
                (e.Copy is null ? 0 : 1) + (e.Coverage is null ? 0 : 1) != 1)
                throw new InvalidDataException("Malformed research evidence or physical receipt chronology.");
            lastTick = e.ObserverTick;
            physicalOrdinal = e.PhysicalOrdinal;
            if (receipts.TryGetValue(e.ReceiptId, out var original))
            {
                if (original != e with { PhysicalOrdinal = original.PhysicalOrdinal, ObserverTick = original.ObserverTick })
                    throw new InvalidDataException("Changed reuse of a research-look receipt identity.");
                return;
            }
            receipts.Add(e.ReceiptId, e);
            if (e.Start is { } start) Start(e, start);
            else if (e.End is { } end) End(e, end);
            else if (e.Look is { } look) Look(e, look);
            else if (e.Copy is { } copy) Copy(e, copy);
            else if (e.Coverage is { } proof)
            {
                if (proof.State is not ("completeAuthoredCapture" or "incompleteAuthoredCapture") ||
                    !Tick(proof.ThroughObserverTick) || proof.ThroughObserverTick > e.ObserverTick ||
                    proof.PriorPhysicalOrdinal != e.PhysicalOrdinal - 1)
                    throw new InvalidDataException("Coverage evidence must bind its prior physical prefix and nonfuture tick.");
                coverage = new(proof, e.ReceiptId, e.ObserverTick, e.PhysicalOrdinal);
            }
        }

        private void Start(Receipt r, AttemptStart s)
        {
            if (!Tag(s.AttemptId) || !batches.Any(b => b.Id == s.BatchId) ||
                s.IntentKind is not ("candidateTrial" or "methodTrial" or "interimReview"))
                throw new InvalidDataException("Invalid authored batch-attempt identity or kind.");
            if (attempts.TryGetValue(s.AttemptId, out var known))
            {
                if (known.Submitted != s) throw new InvalidDataException("An attempt identity cannot change.");
                return;
            }
            attempts.Add(s.AttemptId, new(s, r.ReceiptId, r.ObserverTick, r.PhysicalOrdinal));
        }

        private void End(Receipt r, AttemptEnd e)
        {
            if (!Tag(e.AttemptId) || !attempts.ContainsKey(e.AttemptId) || e.Disposition is not
                ("completed" or "abortedBeforeExposure" or "abortedAfterExposure" or "abortedExposureUncertain"))
                throw new InvalidDataException("Invalid observed attempt disposition.");
            if (closures.TryGetValue(e.AttemptId, out var known))
            {
                if (known.End != e) throw new InvalidDataException("An observed terminal disposition cannot be rewritten.");
                return;
            }
            bool looked = looks.Values.Any(l => l.Evidence.AttemptId == e.AttemptId);
            if ((e.Disposition == "abortedBeforeExposure" && looked) ||
                (e.Disposition == "abortedAfterExposure" && !looked))
                throw new InvalidDataException("Attempt disposition contradicts its observed exposure prefix.");
            closures.Add(e.AttemptId, new(e, r.ReceiptId, r.ObserverTick, r.PhysicalOrdinal));
        }

        private void Look(Receipt r, Exposure e)
        {
            if (!Tag(e.OccurrenceId) || !Tag(e.AttemptId) || !attempts.TryGetValue(e.AttemptId, out var attempt) ||
                !Tag(e.DependenceLabel) ||
                !(e.ChoiceKind switch
                {
                    "candidatePreview" or "interimDashboardView" =>
                        !e.MetricChanged && !e.CostModelChanged && Fingerprint(e.ArtifactFingerprint),
                    "methodSelection" => (e.MetricChanged || e.CostModelChanged) && e.ArtifactFingerprint is null,
                    _ => false
                }))
                throw new InvalidDataException("Invalid authored decision-exposure occurrence.");
            if (looks.TryGetValue(e.OccurrenceId, out var known))
            {
                if (known.Evidence != e) throw new InvalidDataException("An observed occurrence cannot be changed or rebound.");
                return;
            }
            if (closures.ContainsKey(e.AttemptId))
                throw new InvalidDataException("A fresh exposure cannot be assigned after its attempt has closed.");
            looks.Add(e.OccurrenceId, new(e, attempt.Submitted.BatchId, r.ReceiptId, r.ObserverTick, r.PhysicalOrdinal));
        }

        private void Copy(Receipt r, Copy c)
        {
            if (!Tag(c.CopyId) || !Tag(c.OccurrenceId) || !looks.TryGetValue(c.OccurrenceId, out var look) ||
                c.CopyKind is not ("deliveryCopy" or "exportCopy") ||
                !Fingerprint(c.ArtifactFingerprint) || c.ArtifactFingerprint != look.Evidence.ArtifactFingerprint)
                throw new InvalidDataException("A copy must bind the exact known observed occurrence and artifact.");
            if (copies.TryGetValue(c.CopyId, out var known))
            {
                if (known.Evidence != c) throw new InvalidDataException("A copy identity cannot change.");
                return;
            }
            copies.Add(c.CopyId, new(c, r.ReceiptId, r.ObserverTick, r.PhysicalOrdinal));
        }

        internal Cut Project(Query query)
        {
            bool hasUncertainAttempt = closures.Values.Any(c => c.End.Disposition == "abortedExposureUncertain");
            string assessment = hasUncertainAttempt ? "attemptExposureUncertain" :
                coverage is null ? "noCoverageEvidence" :
                coverage.Evidence.State == "incompleteAuthoredCapture" ? "incompleteAuthoredCapture" :
                coverage.Evidence.ThroughObserverTick != query.AsOfTick || coverage.PhysicalOrdinal != physicalOrdinal
                    ? "completeMarkerDoesNotCoverCurrentCut" : "completeAuthoredCaptureAtCut";
            int? exact = assessment == "completeAuthoredCaptureAtCut" ? looks.Count : null;
            var observedLooks = looks.Values.OrderBy(r => r.FirstObservedOrdinal).ToArray();
            var attemptViews = attempts.Values.OrderBy(r => r.FirstObservedOrdinal).Select(a => new AttemptView(a,
                closures.GetValueOrDefault(a.Submitted.AttemptId),
                observedLooks.Where(l => l.Evidence.AttemptId == a.Submitted.AttemptId)
                    .Select(l => l.Evidence.OccurrenceId).ToArray())).ToArray();
            var batchCounts = batches.Select(b => new BatchCount(b.Id,
                attemptViews.Count(a => a.Start.Submitted.BatchId == b.Id),
                observedLooks.Count(l => l.BatchId == b.Id))).ToArray();
            var labels = observedLooks.GroupBy(l => l.Evidence.DependenceLabel, StringComparer.Ordinal)
                .OrderBy(g => g.Key, StringComparer.Ordinal).Select(g => new LabelCount(g.Key, g.Count())).ToArray();
            return new(query.Id, query.AsOfTick, assessment, observedLooks.Length, exact, attemptViews.Length,
                copies.Count, coverage, attemptViews, observedLooks, copies.Values.OrderBy(r => r.FirstObservedOrdinal).ToArray(),
                batchCounts, labels);
        }
    }

    private static bool Tick(int value) => value is >= 0 and <= MaxTick;
    private static bool Tag(string? value) => value is { Length: >= 1 and <= 48 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');
    private static bool Fingerprint(string? value) => value is { Length: 64 } &&
        value.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f');
}
