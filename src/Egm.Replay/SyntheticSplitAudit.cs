using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Membership and timestamp audit only; no learner, scorer, holdout reader, or economic result.
internal static class SyntheticSplitAudit
{
    private const string CalendarSha256 = "d856b18dab2ecfca193dc09f3bd5e599413a384c1bde99ccee58c84dba150b56";
    private const int ByteLimit = 128 << 10;
    private const int MaxTick = 1_000_000;
    private sealed record CalendarEnvelope(int SchemaVersion, CalendarCase[] Calendars);
    private sealed record CalendarCase(string Id, Session[] Sessions, Fold[] Folds);
    private sealed record Session(string Id, int FromTick, int UntilExclusiveTick);
    private sealed record Fold(string Id, int TrainingCutoffTick, string[] TrainingSessions,
        string[] GapSessions, string[] EvaluationSessions);
    private sealed record RowEnvelope(int SchemaVersion, AuthoredRow[] Rows);
    private sealed record AuthoredRow(string RowId, string SessionId, int DecisionTick, int LabelFromTick,
        int LabelUntilExclusiveTick, int? LabelObservedAtTick, int? FixtureOutcomeCode);
    private sealed record TrainingMembership(string RowId, string SessionId, string PrimaryReason,
        bool EvidenceExtendsPastCutoff, bool EvidenceOverlapsEvaluationSession, bool ObservationMissing,
        bool ObservationAtOrAfterCutoff);
    private sealed record ExcludedMembership(string RowId, string SessionId, string Block, string PrimaryReason);
    private sealed record SessionSummary(string SessionId, string Block, int FromTick, int UntilExclusiveTick,
        int TotalRows, int TrainingKept, int TrainingPurged, int OutsideTraining);
    private sealed record FoldReport(string Id, int TrainingCutoffTick, SessionSummary[] SessionSummaries,
        TrainingMembership[] TrainingProjection, ExcludedMembership[] ExcludedProjection);

    internal static void Write(string calendarPath, string calendarId, string rowPath, Stream output)
    {
        // Trust is exact authored fixture content built into this release, not caller-supplied pins.
        var calendarBytes = PaperScenario.ReadBounded(calendarPath, "splitAuditCalendarLimit", ByteLimit);
        if (!Convert.ToHexStringLower(SHA256.HashData(calendarBytes)).Equals(CalendarSha256, StringComparison.Ordinal))
            throw new InvalidDataException("Calendar bytes do not match the frozen synthetic pin.");
        var calendars = JsonSerializer.Deserialize<CalendarEnvelope>(calendarBytes, QuoteReplayReader.Json);
        if (calendars is not { SchemaVersion: 1, Calendars.Length: >= 1 and <= 8 })
            throw new InvalidDataException("Invalid pinned chronological calendar.");
        var calendarIds = new HashSet<string>(StringComparer.Ordinal);
        foreach (var c in calendars.Calendars)
        {
            if (c is null || !Tag(c.Id) || !calendarIds.Add(c.Id))
                throw new InvalidDataException("Invalid or duplicate authored calendar.");
            Validate(c);
        }
        var calendar = calendars.Calendars.SingleOrDefault(c => c.Id == calendarId) ??
            throw new InvalidDataException("Unknown exact authored calendar ID.");

        var input = JsonSerializer.Deserialize<RowEnvelope>(
            PaperScenario.ReadBounded(rowPath, "splitAuditRowLimit", ByteLimit), QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Rows.Length: <= 256 })
            throw new InvalidDataException("Expected a bounded synthetic row tape.");
        var bySession = calendar.Sessions.ToDictionary(s => s.Id, _ => new List<AuthoredRow>(), StringComparer.Ordinal);
        var sessions = calendar.Sessions.ToDictionary(s => s.Id, StringComparer.Ordinal);
        var ids = new HashSet<string>(StringComparer.Ordinal);
        foreach (var r in input.Rows)
        {
            if (r is null || !Tag(r.RowId) || !ids.Add(r.RowId) || !Tag(r.SessionId) ||
                !sessions.TryGetValue(r.SessionId, out var session) ||
                r.DecisionTick < session.FromTick || r.DecisionTick >= session.UntilExclusiveTick ||
                !Tick(r.LabelFromTick) || r.LabelFromTick < r.DecisionTick || !Tick(r.LabelUntilExclusiveTick) ||
                r.LabelUntilExclusiveTick <= r.LabelFromTick ||
                r.LabelObservedAtTick is { } observed &&
                    (!Tick(observed) || observed < r.LabelUntilExclusiveTick - 1))
                throw new InvalidDataException("Invalid decision/session or incoherent label-evidence clock envelope.");
            bySession[r.SessionId].Add(r);
        }

        var folds = calendar.Folds.Select(f => Review(calendar.Sessions, f, bySession)).ToArray();
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticChronologicalSplitAudit", syntheticOnly = true,
            calendarId, calendarSha256 = CalendarSha256, clock = "authoredIntegerTicks",
            trainingEligibility = "wholeSessionBlockThenCausalLabelEvidence",
            modelTrained = false, scoresComputed = false, untouchedHoldoutVerified = false,
            empiricalUncertaintyEstimated = false, selectionBasedOnOutcome = false, arbitraryEmbargoApplied = false,
            folds
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static void Validate(CalendarCase calendar)
    {
        if (calendar.Sessions.Length is < 2 or > 48 || calendar.Folds.Length is < 1 or > 12)
            throw new InvalidDataException("Invalid authored session and fold bounds.");
        var sessionIds = new HashSet<string>(StringComparer.Ordinal);
        var foldIds = new HashSet<string>(StringComparer.Ordinal);
        int previousEnd = 0;
        foreach (var s in calendar.Sessions)
        {
            if (s is null || !Tag(s.Id) || !sessionIds.Add(s.Id) || !Tick(s.FromTick) ||
                !Tick(s.UntilExclusiveTick) || s.FromTick < previousEnd || s.FromTick >= s.UntilExclusiveTick)
                throw new InvalidDataException("Authored sessions must be unique chronological non-overlapping periods.");
            previousEnd = s.UntilExclusiveTick;
        }
        int priorCut = -1;
        foreach (var f in calendar.Folds)
        {
            if (f is null || !Tag(f.Id) || !foldIds.Add(f.Id) || f.TrainingSessions.Length < 1 ||
                f.EvaluationSessions.Length < 1)
                throw new InvalidDataException("Invalid authored fold identity or empty train/evaluation block.");
            // Lists partition an exact chronological prefix into named whole-session blocks.
            // Only the remaining suffix can count as future; omitted or moved prior IDs are not legal.
            var declared = f.TrainingSessions.Concat(f.GapSessions).Concat(f.EvaluationSessions).ToArray();
            if (declared.Length > calendar.Sessions.Length ||
                !declared.SequenceEqual(calendar.Sessions.Take(declared.Length).Select(s => s.Id), StringComparer.Ordinal) ||
                f.TrainingCutoffTick != calendar.Sessions[f.TrainingSessions.Length + f.GapSessions.Length].FromTick ||
                f.TrainingCutoffTick <= priorCut)
                throw new InvalidDataException("Each fold must bind chronological whole blocks and the first evaluation tick.");
            priorCut = f.TrainingCutoffTick;
        }
    }

    private static FoldReport Review(Session[] sessions, Fold fold, Dictionary<string, List<AuthoredRow>> bySession)
    {
        var training = new List<TrainingMembership>();
        var excluded = new List<ExcludedMembership>();
        var summary = new List<SessionSummary>();
        int nTrain = fold.TrainingSessions.Length, nGap = fold.GapSessions.Length, nEval = fold.EvaluationSessions.Length;
        var eval = sessions.AsSpan(nTrain + nGap, nEval).ToArray();
        for (int pos = 0; pos < sessions.Length; pos++)
        {
            var session = sessions[pos];
            var rows = bySession[session.Id].OrderBy(r => r.DecisionTick).ThenBy(r => r.RowId, StringComparer.Ordinal);
            int count = bySession[session.Id].Count;
            // Block membership comes only from the independent calendar after its prefix check.
            // All data outside training stays excluded before consulting its label evidence.
            var block = pos < nTrain ? "training" : pos < nTrain + nGap ? "gap" :
                pos < nTrain + nGap + nEval ? "evaluation" : "future";
            if (block != "training")
            {
                var reason = block switch
                {
                    "gap" => "excludedGapBlock",
                    "evaluation" => "excludedEvaluationBlock",
                    _ => "excludedFutureBlock"
                };
                foreach (var r in rows) excluded.Add(new(r.RowId, r.SessionId, block, reason));
                summary.Add(new(session.Id, block, session.FromTick, session.UntilExclusiveTick, count, 0, 0, count));
                continue;
            }

            int kept = 0;
            foreach (var r in rows)
            {
                bool beyond = r.LabelUntilExclusiveTick > fold.TrainingCutoffTick;
                bool overlap = eval.Any(e => r.LabelFromTick < e.UntilExclusiveTick && r.LabelUntilExclusiveTick > e.FromTick);
                bool absent = !r.LabelObservedAtTick.HasValue;
                bool late = r.LabelObservedAtTick >= fold.TrainingCutoffTick;
                string reason = beyond ? "labelEvidenceBeyondCutoff" : absent ? "labelObservationMissing" :
                    late ? "labelObservedAtOrAfterCutoff" : "trainingKept";
                if (reason == "trainingKept") kept++;
                training.Add(new(r.RowId, r.SessionId, reason, beyond, overlap, absent, late));
            }
            summary.Add(new(session.Id, block, session.FromTick, session.UntilExclusiveTick, count, kept, count - kept, 0));
        }
        return new(fold.Id, fold.TrainingCutoffTick, summary.ToArray(), training.ToArray(), excluded.ToArray());
    }

    private static bool Tick(int n) => n is >= 0 and <= MaxTick;
    private static bool Tag(string? value) => value is { Length: >= 1 and <= 48 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
}
