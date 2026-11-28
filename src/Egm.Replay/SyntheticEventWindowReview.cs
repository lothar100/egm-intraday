using System.Text.Json;

namespace Egm.Replay;

// A synthetic context veto/read-only review, never an entry admission gate or news collector.
internal static class SyntheticEventWindowReview
{
    private const string Scope = "DEMO-CALENDAR-FIXTURE";
    private const string CalendarType = "scheduleCalendar";
    private const string ReleaseType = "actualRelease";
    private const string PostType = "postReleaseInput";
    private const long MaxTick = 1_000_000_000;
    private const int ByteLimit = 128 << 10;
    private sealed record Input(int SchemaVersion, FixturePolicy FixturePolicy, Case[] Cases);
    internal sealed record FixturePolicy(int BeforeScheduleTicks, int AfterScheduleTicks, int MaxCalendarAgeTicks,
        int MaxPostInputAgeTicks);
    private sealed record Case(string Id, string Mode, Query[] Queries, Observation[] Observations);
    private sealed record Query(string Id, long AsOfTick, long FromTick, long UntilExclusiveTick);
    internal sealed record Observation(string ReceiptId, int Sequence, long PublishedTick, long ObserverReceivedTick,
        string Scope, string EvidenceType, string Fact, int CalendarVersion, int? ReplacesCalendarVersion,
        long? CoverageFromTick, long? CoverageUntilExclusiveTick, long? ScheduledTick,
        long? ActualReleaseTick, long? PostInputSourceTick);
    private sealed record Prefix(Observation? Calendar, Observation? Actual, Observation? Post, Observation? FirstConflict);
    private sealed record Decision(string QueryId, long AsOfTick, long FromTick, long UntilExclusiveTick,
        string ContextStatus, string EntryEffect, Observation? ObservedCalendar, Observation? ObservedActualRelease,
        Observation? ObservedPostInput, Observation? FirstObservedConflict, long? WindowFromTick, long? WindowUntilExclusiveTick,
        bool AuditReviewSuppressed, bool ReducingEvidenceReviewSuppressed, bool EntriesAuthorized);
    private sealed record CaseResult(string Id, string Mode, Decision[] Decisions);

    internal static void Write(string path, Stream output)
    {
        var bytes = PaperScenario.ReadBounded(path, "eventWindowFixtureByteLimit", ByteLimit);
        var input = JsonSerializer.Deserialize<Input>(bytes, QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 16, FixturePolicy:
            { BeforeScheduleTicks: >= 1 and <= 10000, AfterScheduleTicks: >= 1 and <= 10000,
              MaxCalendarAgeTicks: >= 1 and <= 10000, MaxPostInputAgeTicks: >= 1 and <= 10000 } })
            throw new InvalidDataException("Expected bounded authored event-window fixture and explicit fixture-only policy.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var cases = input.Cases.Select(c =>
        {
            if (c is null || !Tag(c.Id) || !ids.Add(c.Id) || c.Mode is not ("required" or "optional") ||
                c.Queries.Length is < 1 or > 32 || c.Observations.Length > 128)
                throw new InvalidDataException("Invalid or duplicate synthetic event-window case.");
            _ = Fold(c.Observations, null); // Malformed input is rejected as a whole; learned facts remain prefix-only.
            var queries = new HashSet<string>(StringComparer.Ordinal);
            var decisions = c.Queries.Select(q =>
            {
                if (q is null || !Tag(q.Id) || !queries.Add(q.Id) || !Tick(q.AsOfTick) || !Tick(q.FromTick) ||
                    !Tick(q.UntilExclusiveTick) || q.FromTick > q.AsOfTick || q.AsOfTick >= q.UntilExclusiveTick)
                    throw new InvalidDataException("Invalid decision cutoff or queried half-open fixture coverage interval.");
                return Evaluate(c.Mode, q, input.FixturePolicy, Fold(c.Observations, q.AsOfTick));
            }).ToArray();
            return new CaseResult(c.Id, c.Mode, decisions);
        }).ToArray();

        // Do not hash or report future-bearing fixture content, clocks, inventory, or hidden versions.
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticEventWindowReview", syntheticOnly = true, scope = Scope,
            requiredEvidenceType = CalendarType, thresholdScope = "authoredFixtureOnly", timeBasis = "historicalObserverReceipt",
            actualCalendarVerified = false, providerCallsMade = 0, executionActionsGenerated = false, tradingAuthority = false,
            input.FixturePolicy, cases
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    internal readonly record struct PaperCut(string ContextStatus, string EntryEffect, string? CalendarReceiptId);

    internal static void ValidatePaperTape(FixturePolicy policy, string mode, Observation[] observations)
    {
        if (policy is not { BeforeScheduleTicks: >= 1 and <= 10000, AfterScheduleTicks: >= 1 and <= 10000,
                MaxCalendarAgeTicks: >= 1 and <= 10000, MaxPostInputAgeTicks: >= 1 and <= 10000 } ||
            mode is not ("required" or "optional") || observations.Length > 128)
            throw new InvalidDataException("Invalid authored paper event-window evidence.");
        _ = Fold(observations, null);
    }

    internal static PaperCut InspectBeforePaperAnchor(FixturePolicy policy, string mode, Observation[] observations,
        long cutoff, long from, long until)
    {
        if (!Tick(cutoff) || !Tick(from) || !Tick(until) || from > cutoff || cutoff >= until)
            throw new InvalidDataException("Paper anchor is outside the authored event-window query.");
        // There is no cross-stream order attested for calendar receipts tied with a paper action.
        // Optional context still cannot change eligibility, even when its order is unknown.
        if (observations.Any(o => o.ObserverReceivedTick == cutoff))
            return new("calendarReceiptOrderUnproved", mode == "optional" ? "unchanged" : "vetoNewRiskFromThisContext", null);
        var review = Evaluate(mode, new Query("paper-anchor", cutoff, from, until), policy, Fold(observations, cutoff - 1));
        return new(review.ContextStatus, review.EntryEffect, review.ObservedCalendar?.ReceiptId);
    }

    private static Prefix Fold(Observation[] observations, long? asOf)
    {
        var byId = new Dictionary<string, Observation>(StringComparer.Ordinal);
        var calendarVersions = new Dictionary<int, Observation>();
        var releaseByVersion = new Dictionary<int, Observation>();
        var postByVersion = new Dictionary<int, Observation>();
        Observation? latestCalendar = null;
        Observation? firstConflict = null;
        long lastReceipt = 0;
        foreach (var e in observations)
        {
            if (e is null || !Tag(e.ReceiptId) || e.Scope != Scope || !Tick(e.PublishedTick) ||
                !Tick(e.ObserverReceivedTick) || e.PublishedTick > e.ObserverReceivedTick || e.CalendarVersion < 1)
                throw new InvalidDataException("Invalid or foreign authored event observation.");
            if (asOf is { } cut && e.ObserverReceivedTick > cut) continue;
            if (byId.TryGetValue(e.ReceiptId, out var old))
            {
                if (e != old) throw new InvalidDataException("Conflicting event receipt ID reuse.");
                continue; // A repeat cannot re-date a version or advance its cursor.
            }
            if (e.Sequence != byId.Count + 1 || e.ObserverReceivedTick < lastReceipt)
                throw new InvalidDataException("Event observation sequence or receipt time regressed.");
            byId.Add(e.ReceiptId, e);
            lastReceipt = e.ObserverReceivedTick;
            switch (e.EvidenceType)
            {
                case CalendarType:
                    ValidateCalendar(e);
                    if (calendarVersions.TryGetValue(e.CalendarVersion, out var already))
                    {
                        if (!SameFact(already, e)) firstConflict ??= e; // Keep the original fact only.
                        break;
                    }
                    if (e.CalendarVersion != (latestCalendar?.CalendarVersion ?? 0) + 1 ||
                        e.ReplacesCalendarVersion != latestCalendar?.CalendarVersion)
                        throw new InvalidDataException("Calendar correction does not follow the immutable version lineage.");
                    calendarVersions.Add(e.CalendarVersion, e);
                    latestCalendar = e; // Incomplete/unavailable newer evidence never falls back to earlier empty proof.
                    if (e.Fact == "conflicted") firstConflict ??= e;
                    break;
                case ReleaseType:
                    if (e.Fact != "observedActualRelease" || !NoCalendarFields(e) || !Tick(e.ActualReleaseTick) ||
                        e.ActualReleaseTick > e.PublishedTick || e.PostInputSourceTick.HasValue ||
                        !calendarVersions.TryGetValue(e.CalendarVersion, out var calendar) || calendar.Fact != "completeSchedule")
                        throw new InvalidDataException("Actual release must independently bind a known scheduled version.");
                    if (!releaseByVersion.TryAdd(e.CalendarVersion, e) &&
                        !SameFact(releaseByVersion[e.CalendarVersion], e)) firstConflict ??= e;
                    break;
                case PostType:
                    if (e.Fact != "observedPostInput" || !NoCalendarFields(e) || e.ActualReleaseTick.HasValue ||
                        !Tick(e.PostInputSourceTick) || e.PostInputSourceTick > e.PublishedTick ||
                        !releaseByVersion.TryGetValue(e.CalendarVersion, out var release) ||
                        e.PostInputSourceTick <= release.ActualReleaseTick)
                        throw new InvalidDataException("Post-event evidence must bind the independently observed actual release.");
                    if (postByVersion.TryGetValue(e.CalendarVersion, out var prior) &&
                        e.PostInputSourceTick < prior.PostInputSourceTick)
                        throw new InvalidDataException("Regressing post-event source evidence does not replace newer facts.");
                    if (!postByVersion.TryGetValue(e.CalendarVersion, out prior) || !SameFact(prior, e))
                        postByVersion[e.CalendarVersion] = e;
                    break;
                default:
                    throw new InvalidDataException("Unsupported event evidence type.");
            }
        }
        int version = latestCalendar?.CalendarVersion ?? 0;
        return new(latestCalendar, releaseByVersion.GetValueOrDefault(version),
            postByVersion.GetValueOrDefault(version), firstConflict);
    }

    private static void ValidateCalendar(Observation e)
    {
        // Even a second receipt about an already known version must carry its declared immutable
        // predecessor. A malformed suffix is not a domain-level competing calendar fact.
        int? expectedPredecessor = e.CalendarVersion == 1 ? null : e.CalendarVersion - 1;
        if (e.ReplacesCalendarVersion != expectedPredecessor)
            throw new InvalidDataException("Calendar receipt does not bind its immutable version predecessor.");
        bool covered = e.Fact is "completeEmpty" or "completeSchedule";
        if (e.Fact is not ("completeEmpty" or "completeSchedule" or "incomplete" or "unavailable" or "conflicted") ||
            e.ActualReleaseTick.HasValue || e.PostInputSourceTick.HasValue ||
            (covered
                ? !Tick(e.CoverageFromTick) || !Tick(e.CoverageUntilExclusiveTick) ||
                  e.CoverageFromTick >= e.CoverageUntilExclusiveTick
                : e.CoverageFromTick.HasValue || e.CoverageUntilExclusiveTick.HasValue) ||
            (e.Fact == "completeSchedule"
                ? !Tick(e.ScheduledTick) || e.ScheduledTick < e.CoverageFromTick || e.ScheduledTick >= e.CoverageUntilExclusiveTick
                : e.ScheduledTick.HasValue))
            throw new InvalidDataException("Calendar coverage and schedule facts must be explicit and correctly typed.");
    }

    private static Decision Evaluate(string mode, Query q, FixturePolicy policy, Prefix p)
    {
        var calendar = p.Calendar;
        long? lower = calendar?.ScheduledTick - policy.BeforeScheduleTicks;
        long? upper = calendar?.ScheduledTick + policy.AfterScheduleTicks;
        string status;
        if (p.FirstConflict is not null) status = "conflicted";
        else if (calendar is null) status = "missingScheduleCalendar";
        else if (calendar.Fact is "incomplete" or "unavailable") status = calendar.Fact;
        else if (q.AsOfTick - calendar.ObserverReceivedTick > policy.MaxCalendarAgeTicks) status = "staleScheduleCalendar";
        else if (calendar.CoverageFromTick > q.FromTick || calendar.CoverageUntilExclusiveTick < q.UntilExclusiveTick)
            status = "queriedIntervalNotFullyCovered";
        else if (calendar.Fact == "completeEmpty") status = "explicitCompleteEmpty";
        else if (q.AsOfTick < lower) status = p.Actual is null ? "beforeObservedEventWindow" : "actualReleaseBeforeScheduledWindow";
        else if (q.AsOfTick < upper) status = "withinObservedEventWindow";
        else if (p.Actual is null) status = "actualReleaseNotObserved";
        else if (p.Post is null) status = "postReleaseInputNotObserved";
        else if (q.AsOfTick - p.Post.PostInputSourceTick > policy.MaxPostInputAgeTicks) status = "stalePostReleaseInput";
        else status = "postReleaseInputFreshInFixture";

        bool noVeto = status is "explicitCompleteEmpty" or "beforeObservedEventWindow" or "postReleaseInputFreshInFixture";
        string effect = mode == "optional" ? "unchanged" : noVeto ? "noVetoFromThisContextOnly" : "vetoNewRiskFromThisContext";
        return new(q.Id, q.AsOfTick, q.FromTick, q.UntilExclusiveTick, status, effect, calendar, p.Actual, p.Post, p.FirstConflict,
            lower, upper, false, false, false);
    }

    private static bool SameFact(Observation a, Observation b) =>
        a == b with { ReceiptId = a.ReceiptId, Sequence = a.Sequence, ObserverReceivedTick = a.ObserverReceivedTick };
    private static bool NoCalendarFields(Observation e) => !e.ReplacesCalendarVersion.HasValue &&
        !e.CoverageFromTick.HasValue && !e.CoverageUntilExclusiveTick.HasValue && !e.ScheduledTick.HasValue;
    private static bool Tick(long? value) => value is >= 0 and <= MaxTick;
    private static bool Tag(string? value) => value is { Length: >= 1 and <= 64 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');
}
