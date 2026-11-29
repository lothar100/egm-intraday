using System.Globalization;
using System.Text.Json;

namespace Egm.Replay;

internal static partial class StrategyStudy
{
    private const string SealedProtocol = "synthetic-sealed-strategy-phases-v1";
    private const string FixedCandidate = "trailingBid";
    private const string FixedRules = "fixedEntry";
    private const string FixedNoTrade = "noTrade";
    private const string SealedMetric = "matched-net-difference-after-existing-costs";
    private static readonly JsonSerializerOptions PhaseJson = new(QuoteReplayReader.Json) { MaxDepth = 9 };
    private static readonly JsonDocumentOptions PhaseDocument = new() { MaxDepth = 9, AllowDuplicateProperties = false };

    private sealed record PhaseCalendar(int SchemaVersion, string Protocol, DateTimeOffset CutoffAtUtc,
        PhaseWindow[] Development, PhaseWindow[] Holdout);
    private sealed record PhaseWindow(string Id, DateTimeOffset StartAtUtc);
    private sealed record AggregateComparison(string Baseline, int MatchedResolvedSessions, int UnresolvedSessions,
        string? MatchedNetDifference, string? CompleteNetDifference);

    internal static void WriteSealedPhase(string role, string studyPath, string studyPin, string calendarPath,
        string calendarPin, Stream output)
    {
        if (role is not ("development" or "holdout")) throw SealRefusal();
        byte[] calendar = PinnedSyntheticInput.Read(calendarPath, 16 << 10, calendarPin, "synthetic phase calendar");
        byte[] study = PinnedSyntheticInput.Read(studyPath, 256 << 10, studyPin, "synthetic phase study");

        // The role selects only its own input. No evaluation of the other
        // side, no route to old detailed serialization, and no ranking.
        var windows = PhaseWindows(calendar, role);
        using var doc = JsonDocument.Parse(study, PhaseDocument);
        if (doc.RootElement.Deserialize<StudyInput>(PhaseJson) is not { SchemaVersion: 1 } input ||
            input.Sessions.Length != windows.Length)
            throw SealRefusal();
        var data = new (StudySession Session, QuoteAudit[] Quotes)[windows.Length];
        var sessions = doc.RootElement.GetProperty("sessions");
        for (int i = 0; i < windows.Length; ++i)
        {
            if (input.Sessions[i] is not { Quotes.Length: >= 1 and <= 128 } session ||
                session.Id != windows[i].Id || session.Split != (role == "development" ? "dev" : "eval") ||
                session.StartAtUtc != windows[i].StartAtUtc || !ExactPhaseClock(sessions[i].GetProperty("startAtUtc")))
                throw SealRefusal();
            data[i] = (session, ReadSession(session, session.StartAtUtc.AddSeconds(15)));
        }

        var pairs = data.Select(e => new
        {
            Candidate = Simulate(FixedCandidate, e.Session.StartAtUtc, e.Quotes, LegacyCosts, null),
            Rules = Simulate(FixedRules, e.Session.StartAtUtc, e.Quotes, LegacyCosts, null),
            NoTrade = Simulate(FixedNoTrade, e.Session.StartAtUtc, e.Quotes, LegacyCosts, null)
        }).ToArray();
        var result = new
        {
            schemaVersion = 1, kind = "syntheticStrategyPhaseAggregate", protocol = SealedProtocol,
            role, studySha256 = studyPin, calendarSha256 = calendarPin, nativeProtocolSha256 = ProtocolSha256,
            candidateRecipe = FixedCandidate, metric = SealedMetric, sessionCount = pairs.Length,
            candidateResolvedSessions = pairs.Count(e => e.Candidate.ResolvedNet is not null),
            comparisons = new[] {
                MatchAggregate(FixedRules, pairs.Select(e => (e.Candidate.ResolvedNet, e.Rules.ResolvedNet)), pairs.Length),
                MatchAggregate(FixedNoTrade, pairs.Select(e => (e.Candidate.ResolvedNet, e.NoTrade.ResolvedNet)), pairs.Length)
            },
            feePerFillCents = 1, slippagePerFillCents = 1, maxQuoteAgeMs = QuoteAgeMs,
            syntheticOnly = true, blindedHoldout = false, rankingsComputed = false, promotionAllowed = false
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(result, PhaseJson));
        output.WriteByte((byte)'\n');
    }

    private static PhaseWindow[] PhaseWindows(byte[] material, string role)
    {
        using var doc = JsonDocument.Parse(material, PhaseDocument);
        var root = doc.RootElement;
        if (root.Deserialize<PhaseCalendar>(PhaseJson) is not
            { SchemaVersion: 1, Protocol: SealedProtocol, Development.Length: >= 1 and <= 8, Holdout.Length: >= 1 and <= 8 } calendar ||
            !ExactPhaseClock(root.GetProperty("cutoffAtUtc")))
            throw SealRefusal();
        var ids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        Check(calendar.Development, root.GetProperty("development"), development: true);
        Check(calendar.Holdout, root.GetProperty("holdout"), development: false);
        return role == "development" ? calendar.Development : calendar.Holdout;

        void Check(PhaseWindow[] rows, JsonElement raw, bool development)
        {
            DateTimeOffset? previousEnd = null;
            for (int i = 0; i < rows.Length; i++)
            {
                if (rows[i] is not { } window || window.Id.Length is < 1 or > 32 ||
                    !window.Id.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_') || !ids.Add(window.Id) ||
                    !ExactPhaseClock(raw[i].GetProperty("startAtUtc")) ||
                    window.StartAtUtc > DateTimeOffset.MaxValue.AddSeconds(-15) ||
                    window.StartAtUtc < previousEnd)
                    throw SealRefusal();
                var end = window.StartAtUtc.AddSeconds(15);
                if (development ? end > calendar.CutoffAtUtc : window.StartAtUtc < calendar.CutoffAtUtc)
                    throw SealRefusal();
                previousEnd = end;
            }
        }
    }

    private static bool ExactPhaseClock(JsonElement element)
    {
        // Explicit UTC, no overprecision even if DateTimeOffset would round it.
        string? s = element.GetString();
        return s is { Length: >= 20 and <= 28 } && s[^1] == 'Z' && s[10] == 'T' &&
            (s.Length == 20 || s.Length >= 22 && s[19] == '.' && s[20..^1].All(char.IsAsciiDigit)) &&
            element.TryGetDateTimeOffset(out var parsed) && parsed.Offset == TimeSpan.Zero;
    }

    private static AggregateComparison MatchAggregate(string baseline, IEnumerable<(decimal? Candidate, decimal? Baseline)> rows,
        int total)
    {
        int matched = 0;
        decimal net = 0;
        foreach (var (candidate, reference) in rows)
            if (candidate.HasValue && reference.HasValue)
            {
                matched++;
                net += candidate.Value - reference.Value;
            }
        string? known = matched == 0 ? null : (net == 0 ? 0m : net).ToString("F2", CultureInfo.InvariantCulture);
        return new(baseline, matched, total - matched, known, matched == total ? known : null);
    }

    private static InvalidDataException SealRefusal() => new("Invalid synthetic strategy phase.");
}
