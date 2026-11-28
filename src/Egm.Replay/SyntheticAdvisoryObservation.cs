using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

// A sealed non-executing experiment. Quote readiness is a data verdict, not permission to act.
internal static class SyntheticAdvisoryObservation
{
    private const string FixtureSha = "4de5ff155dbafe4c0749e5f936cb1f9f99bbec75a4f26d6c5b3b1f3e5a50e400";
    private const string RequestId = "advisory-timing";
    private const string Protocol = "advisory-observation-v1";
    private const long InputCut = 3, Request = 5, Deadline = 50, LastInspection = 80;
    private sealed record Fixture(string[] Quotes, Dictionary<string, Capture> Cases);
    private sealed record Capture(long? ReceivedTick, string? RawPayload, long CoveredThroughTick);
    private sealed record Observation(long PhysicalLine, long Sequence, long EventTick, long ReceiptTick);

    internal static void Write(string path, string sample, long cut, Stream output)
    {
        byte[] raw = PaperScenario.ReadBounded(path, "syntheticAdvisoryObservationFixture");
        if (SnapshotCodec.Hash(raw) != FixtureSha)
            throw new InvalidDataException("Expected the exact sealed synthetic advisory observation fixture.");
        var fixture = JsonSerializer.Deserialize<Fixture>(raw, QuoteReplayReader.Json)
            ?? throw new InvalidDataException("Missing sealed synthetic advisory observation fixture.");
        if (!fixture.Cases.TryGetValue(sample, out var capture) || cut < Request || cut > LastInspection)
            throw new InvalidDataException("Unknown sample or unsupported observer cut.");
        var audits = new QuoteReplayReader(1).Read(fixture.Quotes).ToArray();
        var anchor = audits[0];
        if (!anchor.EntryDataReady || anchor.Quote.EventAtUtc != anchor.Quote.ReceivedAtUtc)
            throw new InvalidDataException("Invalid frozen native anchor.");
        long origin = anchor.Quote.ReceivedAtUtc.UtcTicks;
        var anchorSha = SnapshotCodec.Hash(Encoding.UTF8.GetBytes(fixture.Quotes[0]));
        var inputSha = SnapshotCodec.Hash(Encoding.UTF8.GetBytes(FormattableString.Invariant(
            $"{Protocol}\n{anchorSha}\n{RequestId}\n0:{InputCut}:{Request}:{Deadline}:{LastInspection}")));
        long? seen = capture.ReceivedTick is { } received && received <= cut ? received : null;
        ProbabilityReceiptRehearsal.Result? validation = cut < Deadline ? null :
            ProbabilityReceiptRehearsal.CheckSameRun(RequestId, inputSha, origin, origin + Request,
                origin + Deadline, origin + LastInspection, seen is { } receipt ? origin + receipt : null,
                seen.HasValue ? capture.RawPayload : null);

        var status = cut < Deadline ? "validationNotYetAvailable" : validation!.EvidenceStatus;
        string? reason = validation?.AbstainReason;
        Observation? first = null;
        if (validation?.EvidenceStatus == "eligibleSyntheticEvidence" && seen is { } observed)
        {
            if (capture.CoveredThroughTick < cut)
                (status, reason) = ("unknown", "incompleteObservedCoverage");
            else
            {
                var eligible = audits.Where(q => q.EntryDataReady &&
                    q.Quote.ReceivedAtUtc.UtcTicks - origin >= observed &&
                    q.Quote.ReceivedAtUtc.UtcTicks - origin <= cut);
                var candidate = eligible.FirstOrDefault();
                if (candidate is null)
                    (status, reason) = ("notObserved", "noReadyQuoteThroughCut");
                else if (candidate.Quote.ReceivedAtUtc.UtcTicks - origin == observed)
                    (status, reason) = ("unknown", "sharedTickOrderUnproved");
                else
                {
                    status = "firstStrictlyAfterObserved";
                    first = new(candidate.Line, candidate.Quote.Sequence, candidate.Quote.EventAtUtc.UtcTicks - origin,
                        candidate.Quote.ReceivedAtUtc.UtcTicks - origin);
                }
            }
        }
        var report = new
        {
            schemaVersion = 1, kind = "syntheticAdvisoryObservation", protocol = Protocol,
            clock = "sharedAuthoredObserver100nsTicksFromAnchor", sourceTick = 0, inputCutTick = InputCut,
            requestTick = Request, deadlineExclusiveTick = Deadline, observerCutTick = cut,
            frozenInputSha256 = inputSha, anchorSha256 = anchorSha, observedReceiptTick = seen,
            observedPayloadSha256 = validation?.ObservedPayloadSha256, status, reason,
            firstNativeReadyObservation = first, syntheticOnly = true, actionGenerated = false
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }
}
