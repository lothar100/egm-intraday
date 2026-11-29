using System.Globalization;
using System.Text.Json;

namespace Egm.Replay;

internal sealed class SyntheticBarRefusal(string message) : IOException(message);

// Historical visibility over invented revisions only. No quote gate or simulator
// consumes this report, and interval extremes never define an intrabar path.
internal static class SyntheticBarAvailability
{
    private const string TapeKind = "syntheticBarAvailabilityTape";
    internal const string Source = "synthetic-bar-fixture";
    internal const string Instrument = "BAR-DEMO";
    private const int InputByteLimit = 128 << 10;
    private const int ReportByteLimit = 64 << 10;
    private const int ObservationLimit = 256;
    private const int SlotLimit = 64;
    private const int SessionLimit = 8;
    private const long MaxTick = 1_000_000_000_000;
    private const long MaxPrice = 1_000_000_000_000;
    private const long MaxDenominator = 1_000_000_000;

    private enum RevisionState { Partial, Closed, Retracted }
    internal enum WindowState { NoObservation, Partial, Complete, CorrectedComplete, Retracted }
    private enum FeatureState { InsufficientEndedSlots, AdjacentPairUnavailable, Computed }
    internal sealed record Slot(string SessionId, long StartTick, long EndExclusiveTick);
    private sealed record Session(string Id, long StartTick, Slot[] Slots);
    private sealed record Calendar(long LastCutTick, Session[] Sessions, Dictionary<(string, long), Slot> BySlot);
    internal sealed record Ohlc(long OpenRaw, long HighRaw, long LowRaw, long CloseRaw);
    private sealed record Revision(string SessionId, long BarStartTick, string VersionId, string? PriorVersionId,
        long SourcePublicationTick, RevisionState State, Ohlc? Prices);
    private sealed record FirstCapture(Revision Revision, long ReceiptTick, int Ordinal, bool CorrectedComplete);
    internal sealed record Origin(string VersionId, string? PriorVersionId,
        long SourcePublicationTick, long FirstLocalReceiptTick, int FirstPhysicalOrdinal);
    internal sealed record VisibleBar(Slot Slot, bool EndedByCut, WindowState State, Origin? VisibleOrigin, Ohlc? CompletePrices);
    private sealed record CloseRatio(long NumeratorRaw, long DenominatorRaw);
    private sealed record AdjacentCloseChange(string SessionId, FeatureState State, Slot[] RequiredScheduledSlots,
        long? CloseDeltaRaw, CloseRatio? SimpleReturn);
    private readonly record struct Cut(long LocalReceiptTick, int ThroughPhysicalOrdinalAtTick)
    {
        internal bool Includes(FirstCapture row) => row.ReceiptTick < LocalReceiptTick ||
            row.ReceiptTick == LocalReceiptTick && row.Ordinal <= ThroughPhysicalOrdinalAtTick;
    }

    internal static void Write(string path, string expectedSha256, string cutTick, string ordinal, Stream output)
    {
        var (calendar, denominator, captured, cut) = Capture(path, expectedSha256, cutTick, ordinal);
        var report = Project(calendar, denominator, captured, cut);
        var serialized = JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json);
        if (serialized.Length >= ReportByteLimit)
            throw new SyntheticBarRefusal("bar availability report exceeded its byte budget");
        output.Write(serialized);
        output.WriteByte((byte)'\n');
    }

    // Typed reuse of the existing verifier and visibility fold; the opt-in
    // feature never reads prices from an unverified serialized old report.
    internal static (string SessionId, long PriceDenominator, long LocalReceiptTick, int ThroughPhysicalOrdinalAtTick,
        VisibleBar[] Slots) LatestEndedWindow(string path, string expectedSha256, string cutTick, string ordinal, int count)
    {
        var (calendar, denominator, captured, cut) = Capture(path, expectedSha256, cutTick, ordinal);
        var (bars, session) = VisibleAt(calendar, captured, cut);
        var scheduled = bars.Where(b => b.EndedByCut && b.Slot.SessionId == session.Id).TakeLast(count).ToArray();
        return (session.Id, denominator, cut.LocalReceiptTick, cut.ThroughPhysicalOrdinalAtTick, scheduled);
    }

    private static (Calendar Calendar, long Denominator, List<FirstCapture> Captured, Cut Cut)
        Capture(string path, string expectedSha256, string cutTick, string ordinal)
    {
        if (!PinnedSyntheticInput.IsPin(expectedSha256))
            throw new SyntheticBarRefusal("expected an independently retained lowercase tape SHA-256");
        var cut = new Cut(ParseQuery(cutTick, MaxTick), (int)ParseQuery(ordinal, ObservationLimit));
        var raw = PinnedSyntheticInput.Read(path, InputByteLimit, expectedSha256, "bar tape");
        using var doc = JsonDocument.Parse(raw, new JsonDocumentOptions { AllowDuplicateProperties = false, MaxDepth = 8 });
        var root = doc.RootElement;
        if (!Fields(root, "schemaVersion", "kind", "source", "instrument", "priceDenominator", "calendar", "observations") ||
            Whole(root.GetProperty("schemaVersion"), 1, 1) != 1 || !Matches(root, "kind", TapeKind) ||
            !Matches(root, "source", Source) || !Matches(root, "instrument", Instrument))
            throw new SyntheticBarRefusal("unexpected synthetic bar tape shape or scope");
        long denominator = Whole(root.GetProperty("priceDenominator"), 1, MaxDenominator);
        var calendar = ReadCalendar(root.GetProperty("calendar"));
        if (cut.LocalReceiptTick < calendar.Sessions[0].StartTick || cut.LocalReceiptTick > calendar.LastCutTick)
            throw new SyntheticBarRefusal("query clock is outside the authored calendar domain");
        // Validate the entire input, including any suffix the projection cannot
        // expose. Invalid-input status is not an online/noninterference promise.
        var captured = ReadTape(root.GetProperty("observations"), calendar);
        return (calendar, denominator, captured, cut);
    }

    private static long ParseQuery(string token, long maximum)
    {
        if (!long.TryParse(token, NumberStyles.None, CultureInfo.InvariantCulture, out var value) ||
            value < 0 || value > maximum || token != value.ToString(CultureInfo.InvariantCulture))
            throw new SyntheticBarRefusal("expected a bounded canonical query tick and physical ordinal");
        return value;
    }

    private static bool Fields(JsonElement value, params string[] expected) =>
        value.ValueKind == JsonValueKind.Object && value.EnumerateObject().Count() == expected.Length &&
        expected.All(name => value.TryGetProperty(name, out _));

    private static bool Matches(JsonElement value, string name, string expected) =>
        value.GetProperty(name).ValueKind == JsonValueKind.String && value.GetProperty(name).GetString() == expected;

    private static long Whole(JsonElement element, long min, long max)
    {
        if (element.ValueKind != JsonValueKind.Number || !element.TryGetInt64(out var value) ||
            value < min || value > max || element.GetRawText() != value.ToString(CultureInfo.InvariantCulture))
            throw new SyntheticBarRefusal("expected bounded whole integers in the bar tape");
        return value;
    }

    private static string Id(JsonElement value)
    {
        if (value.ValueKind != JsonValueKind.String || value.GetString() is not { } id ||
            id.Length is < 1 or > 48 || id[0] is < 'a' or > 'z' ||
            id.Any(c => c is not (>= 'a' and <= 'z' or >= '0' and <= '9' or '-')))
            throw new SyntheticBarRefusal("expected a canonical synthetic session or version ID");
        return id;
    }

    private static Calendar ReadCalendar(JsonElement json)
    {
        if (!Fields(json, "slotWidthTicks", "lastCutTick", "sessions") ||
            json.GetProperty("sessions") is not { ValueKind: JsonValueKind.Array } sessions ||
            sessions.GetArrayLength() is < 1 or > SessionLimit)
            throw new SyntheticBarRefusal("unexpected bounded bar calendar");
        long width = Whole(json.GetProperty("slotWidthTicks"), 1, MaxTick);
        long lastCut = Whole(json.GetProperty("lastCutTick"), 0, MaxTick);
        var result = new List<Session>(sessions.GetArrayLength());
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var slots = new Dictionary<(string, long), Slot>();
        long priorEnd = -1;
        foreach (var piece in sessions.EnumerateArray())
        {
            if (!Fields(piece, "id", "startTick", "slotCount"))
                throw new SyntheticBarRefusal("unexpected bar session declaration");
            var id = Id(piece.GetProperty("id"));
            long start = Whole(piece.GetProperty("startTick"), 0, MaxTick);
            int count = (int)Whole(piece.GetProperty("slotCount"), 1, SlotLimit);
            long end = checked(start + width * count);
            if (!ids.Add(id) || start < priorEnd || end > lastCut || slots.Count + count > SlotLimit)
                throw new SyntheticBarRefusal("bar sessions must be distinct, ordered, nonoverlapping and within the authored calendar");
            var group = new Slot[count];
            for (int i = 0; i < count; i++)
            {
                long begin = checked(start + width * i);
                var slot = new Slot(id, begin, checked(begin + width));
                group[i] = slot;
                slots.Add((id, begin), slot);
            }
            result.Add(new(id, start, group));
            priorEnd = end;
        }
        return new(lastCut, result.ToArray(), slots);
    }

    private static List<FirstCapture> ReadTape(JsonElement json, Calendar calendar)
    {
        if (json.ValueKind != JsonValueKind.Array || json.GetArrayLength() > ObservationLimit)
            throw new SyntheticBarRefusal("expected a bounded bar observation array");
        var result = new List<FirstCapture>(json.GetArrayLength());
        var byId = new Dictionary<string, FirstCapture>(StringComparer.Ordinal);
        var current = new Dictionary<Slot, FirstCapture>();
        long previousReceipt = -1;
        int ordinal = 0;
        foreach (var row in json.EnumerateArray())
        {
            ordinal++;
            if (!Fields(row, "physicalOrdinal", "localReceiptTick", "version") ||
                Whole(row.GetProperty("physicalOrdinal"), 1, ObservationLimit) != ordinal)
                throw new SyntheticBarRefusal("bar observations must preserve exact one-based physical ordinals");
            long receipt = Whole(row.GetProperty("localReceiptTick"), calendar.Sessions[0].StartTick, calendar.LastCutTick);
            if (receipt < previousReceipt)
                throw new SyntheticBarRefusal("bar observation receipt clock regressed");
            previousReceipt = receipt;
            var version = ReadRevision(row.GetProperty("version"), receipt, calendar, out var slot);
            if (byId.TryGetValue(version.VersionId, out var first))
            {
                if (first.Revision != version)
                    throw new SyntheticBarRefusal("changed reuse of an immutable bar version");
                // Transport retries never become a newest version or resupply a clock.
                continue;
            }

            current.TryGetValue(slot, out var replaced);
            if (version.PriorVersionId != replaced?.Revision.VersionId ||
                replaced is null && version.State == RevisionState.Retracted ||
                replaced is not null && (version.SourcePublicationTick < replaced.Revision.SourcePublicationTick ||
                replaced.Revision.State == RevisionState.Retracted ||
                replaced.Revision.State == RevisionState.Closed && version.State == RevisionState.Partial))
                throw new SyntheticBarRefusal("invalid bar revision lineage or terminal transition");

            var capture = new FirstCapture(version, receipt, ordinal,
                version.State == RevisionState.Closed && replaced?.Revision.State == RevisionState.Closed);
            byId.Add(version.VersionId, capture);
            current[slot] = capture;
            result.Add(capture);
        }
        return result;
    }

    private static Revision ReadRevision(JsonElement json, long receipt, Calendar calendar, out Slot slot)
    {
        if (!Fields(json, "sessionId", "barStartTick", "versionId", "priorVersionId", "sourcePublicationTick", "state", "prices"))
            throw new SyntheticBarRefusal("unexpected synthetic bar revision");
        var session = Id(json.GetProperty("sessionId"));
        long start = Whole(json.GetProperty("barStartTick"), 0, MaxTick);
        if (!calendar.BySlot.TryGetValue((session, start), out var scheduled))
            throw new SyntheticBarRefusal("bar revision does not name a scheduled slot in its session");
        slot = scheduled;
        var id = Id(json.GetProperty("versionId"));
        var parentToken = json.GetProperty("priorVersionId");
        var prior = parentToken.ValueKind == JsonValueKind.Null ? null : Id(parentToken);
        var token = json.GetProperty("state");
        if (token.ValueKind != JsonValueKind.String)
            throw new SyntheticBarRefusal("expected partial, closed or retracted bar revision");
        var state = token.GetString() switch
        {
            "partial" => RevisionState.Partial,
            "closed" => RevisionState.Closed,
            "retracted" => RevisionState.Retracted,
            _ => throw new SyntheticBarRefusal("expected partial, closed or retracted bar revision")
        };
        long published = Whole(json.GetProperty("sourcePublicationTick"), slot.StartTick, receipt);
        if (state == RevisionState.Closed && published < slot.EndExclusiveTick)
            throw new SyntheticBarRefusal("a closed bar cannot be published before its scheduled end");
        var values = json.GetProperty("prices");
        if (state == RevisionState.Retracted)
        {
            if (values.ValueKind != JsonValueKind.Null)
                throw new SyntheticBarRefusal("a retraction must explicitly carry null prices");
            return new(session, start, id, prior, published, state, null);
        }
        if (!Fields(values, "openRaw", "highRaw", "lowRaw", "closeRaw"))
            throw new SyntheticBarRefusal("expected exact OHLC fields in a nonretracted bar revision");
        long open = Whole(values.GetProperty("openRaw"), 1, MaxPrice);
        long high = Whole(values.GetProperty("highRaw"), 1, MaxPrice);
        long low = Whole(values.GetProperty("lowRaw"), 1, MaxPrice);
        long close = Whole(values.GetProperty("closeRaw"), 1, MaxPrice);
        if (low > Math.Min(open, close) || high < Math.Max(open, close))
            throw new SyntheticBarRefusal("bar OHLC values do not have coherent extrema");
        return new(session, start, id, prior, published, state, new(open, high, low, close));
    }

    private static (VisibleBar[] Bars, Session Latest) VisibleAt(Calendar calendar, List<FirstCapture> captured, Cut cut)
    {
        var newest = new Dictionary<(string, long), FirstCapture>();
        foreach (var row in captured)
        {
            if (!cut.Includes(row))
                break;
            newest[(row.Revision.SessionId, row.Revision.BarStartTick)] = row;
        }

        var startedSessions = calendar.Sessions.Where(s => s.StartTick <= cut.LocalReceiptTick).ToArray();
        var bars = startedSessions.SelectMany(s => s.Slots).Where(slot => slot.StartTick <= cut.LocalReceiptTick)
            .Select(slot => Show(slot, newest.GetValueOrDefault((slot.SessionId, slot.StartTick)), cut.LocalReceiptTick)).ToArray();
        return (bars, startedSessions[^1]);
    }

    private static object Project(Calendar calendar, long priceDenominator, List<FirstCapture> captured, Cut cut)
    {
        var (bars, session) = VisibleAt(calendar, captured, cut);
        // Select scheduled operands first: never choose two older available
        // values instead, and never cross a session boundary.
        var required = session.Slots.Where(s => s.EndExclusiveTick <= cut.LocalReceiptTick).TakeLast(2).ToArray();
        var change = new AdjacentCloseChange(session.Id, FeatureState.InsufficientEndedSlots, required, null, null);
        if (required.Length == 2)
        {
            var prior = bars.Single(b => b.Slot == required[0]).CompletePrices;
            var next = bars.Single(b => b.Slot == required[1]).CompletePrices;
            if (prior is null || next is null)
                change = change with { State = FeatureState.AdjacentPairUnavailable };
            else
            {
                long difference = checked(next.CloseRaw - prior.CloseRaw);
                change = change with { State = FeatureState.Computed, CloseDeltaRaw = difference,
                    SimpleReturn = new(difference, prior.CloseRaw) };
            }
        }

        return new
        {
            schemaVersion = 1, kind = "syntheticBarAvailabilityAtCut", source = Source, instrument = Instrument,
            clock = "authoredLocalReceiptThenPhysicalOrdinal", nanosecondsPerTick = 100, priceDenominator,
            cut, bars, adjacentCloseChange = change, syntheticOnly = true, descriptiveOnly = true,
            completenessVerified = false, intrabarPathInferred = false, strategyExecuted = false, fillsInferred = false
        };
    }

    private static VisibleBar Show(Slot slot, FirstCapture? capture, long cutTick)
    {
        bool ended = slot.EndExclusiveTick <= cutTick;
        if (capture is null)
            return new(slot, ended, WindowState.NoObservation, null, null);
        var row = capture.Revision;
        var origin = new Origin(row.VersionId, row.PriorVersionId, row.SourcePublicationTick, capture.ReceiptTick, capture.Ordinal);
        var state = row.State switch
        {
            RevisionState.Partial => WindowState.Partial,
            RevisionState.Closed when capture.CorrectedComplete => WindowState.CorrectedComplete,
            RevisionState.Closed => WindowState.Complete,
            _ => WindowState.Retracted
        };
        // Do not emit any partial prices or a digest of those hidden values.
        return new(slot, ended, state, origin, ended && row.State == RevisionState.Closed ? row.Prices : null);
    }
}
