using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.SyntheticCorporateActionEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-corporate-action-feature-v1";
    private const string Refusal = "Invalid sealed synthetic corporate-action feature evidence.";
    private const string PolicyPin = "6d92726d4977c258a518e0bd650d8d5c4d69f386d781de28573587fb1ccdd1c9";
    private const int Count = 6, Age = 250;
    private static readonly string[] EnrolledPlans = [
        "e82f83752ed8b1a1c919b2a51c20dff6cb01fe1b51da82dc5a14e16e1fea1ed0",
        "7966ecac702877b8aab9d043fbb3967bc548c679cd6656376f4e5922c035bc16",
        "a4f3700f65cbfd87bcf2483760f3a8d24abcd2e42e36b59e0f865789bd26da63",
        "6dd382d0f42b1029a5ba07b5a00ad72c4759ee551da7418ca611bfe1c6a92f02",
        "e0c1eddbb6eaf7921e89c904c99f88f4b76f7bd6326365bfa528b377d5ec42c7",
        "3b8dc0c4e715217f01c856261079c5ef286e3996d92ef766e89b8b02bcb0c2ab"
    ];
    private static readonly Scope Identity = new("SYNTH-SPLIT-LINK", "research-epoch-1", "synthetic-price-split",
        "synthetic-basis-observer", "synthetic-factor-observer", "fictionalCents");
    private const string OriginUtc = "2032-04-09T15:00:00.0000000Z";
    private static readonly DateTimeOffset Origin = Clock(OriginUtc);
    private static readonly JsonSerializerOptions Wire = new(QuoteReplayReader.Json) { MaxDepth = 10 };
    private static readonly JsonDocumentOptions RawOptions = new() { MaxDepth = 10, AllowDuplicateProperties = false };
    private static readonly Regex RawPrice = new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z", RegexOptions.CultureInvariant);

    private sealed record Scope(string Instrument, string CaptureScope, string QuoteSource, string BasisSource, string ActionSource, string Currency);
    private sealed record Plan(int SchemaVersion, string Domain, string Profile, Scope Scope, string ContractSha256,
        string ReferenceRequestsSha256, string BasisCaptureSha256, string FactorCaptureSha256, string RawQuotesSha256,
        int FirstPhysicalCut, int LastPhysicalCut);
    private sealed record Request(int SchemaVersion, string Domain, Scope Scope, int PhysicalCut, long ExpectedQuoteReceiptOffsetTicks, int? ReferencePhysicalCut);
    private sealed record Basis(int SchemaVersion, string Domain, Scope Scope, string ReceiptId, string BasisId,
        long EffectiveFromOffsetTicks, long? EffectiveUntilExclusiveOffsetTicks, long BasisSourceEventOffsetTicks, long ObserverReceiptOffsetTicks);
    private sealed record Factor(int SchemaVersion, string Domain, Scope Scope, string ObservationId, string ActionId, string OldBasisId,
        string NewBasisId, string ActionKind, int NewSharesNumerator, int OldSharesDenominator, long EffectiveEventOffsetTicks,
        long AnnouncedSourceEventOffsetTicks, long ObserverReceiptOffsetTicks);
    private sealed record Raw(int PhysicalCut, long Sequence, string Source, string Instrument, long EventOffsetTicks,
        long ReceiptOffsetTicks, int BidCents, int AskCents, string QuoteRawLfSha256);
    private sealed record Prepared(Request[] Requests, Basis[] Bases, Factor Factor, Raw[] Quotes);

    private static void Need(bool ok) { if (!ok) throw new InvalidDataException(Refusal); }
    private static DateTimeOffset Clock(string? value)
    {
        if (value is not { Length: 28 } || !DateTimeOffset.TryParseExact(value,
            "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'", CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var ts))
            throw new InvalidDataException(Refusal);
        return ts;
    }
    private static bool Token(string s) => s.Length is >= 1 and <= 40 &&
        s.All(c => char.IsAsciiLetterOrDigit(c) || c == '-');
    private static int Cents(decimal price)
    {
        decimal c = price * 100;
        Need(c is > 0 and <= 100_000 && decimal.Truncate(c) == c);
        return checked((int)c);
    }
    private static string[] Lines(byte[] data, int count, int maxLine)
    {
        Need(data.Length > 1 && data[^1] == '\n' && data.All(b => b is (>= 32 and <= 126) or 10));
        var lines = Encoding.ASCII.GetString(data)[..^1].Split('\n');
        Need(lines.Length == count && lines.All(s => s.Length > 0 && s.Length <= maxLine));
        return lines;
    }
    private static T Parse<T>(string text) where T : class =>
        JsonSerializer.Deserialize<T>(text, Wire) ?? throw new InvalidDataException(Refusal);

    // The two independent evidence streams are admitted as distinct pinned physical roles.
    // No feature row is produced while validation still has unconsumed physical input.
    private static Prepared Prepare(string[] args, bool requireEnrolledPlan)
    {
        Need(args.Length == 12 && Enumerable.Range(0, 6).All(i => PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths = Enumerable.Range(0, 6).Select(i => args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count() == 6 && paths.All(p => Path.IsPathFullyQualified(p) &&
            Path.GetFullPath(p) == p && !p.Contains("//", StringComparison.Ordinal)));
        if (requireEnrolledPlan) Need(EnrolledPlans.Contains(args[11], StringComparer.Ordinal));
        byte[] Capture(int i, int limit, string role) => PinnedSyntheticInput.Read(paths[i], limit, args[2*i+1], role);

        var plan = Parse<Plan>(Lines(Capture(5, 1024, "plan"), 1, 1024)[0]);
        Need(plan is { SchemaVersion: 1, Domain: Domain + "/plan", FirstPhysicalCut: 1, LastPhysicalCut: Count } &&
            plan.Scope == Identity && Token(plan.Profile) &&
            plan.ContractSha256 == PolicyPin && plan.ContractSha256 == args[1] &&
            plan.ReferenceRequestsSha256 == args[3] && plan.BasisCaptureSha256 == args[5] &&
            plan.FactorCaptureSha256 == args[7] && plan.RawQuotesSha256 == args[9]);
        // The independently enrolled version hashes the entire closed contract, not a subset.
        _ = Lines(Capture(0, 2048, "contract"), 1, 2048);
        var requests = Lines(Capture(1, 4096, "reference requests"), Count, 512).Select(Parse<Request>).ToArray();
        var bases = Lines(Capture(2, 2048, "basis observations"), 2, 768).Select(Parse<Basis>).ToArray();
        var factor = Parse<Factor>(Lines(Capture(3, 1024, "factor observation"), 1, 1024)[0]);
        var raw = Lines(Capture(4, 4096, "raw quotes"), Count, 512);

        for (int i = 0; i < Count; ++i)
        {
            var r = requests[i];
            Need(r is { SchemaVersion: 1, Domain: Domain + "/request" } && r.Scope == Identity &&
                r.PhysicalCut == i + 1 && r.ExpectedQuoteReceiptOffsetTicks == 1_000_000L * r.PhysicalCut &&
                (i == 0 ? r.ReferencePhysicalCut is null : r.ReferencePhysicalCut is >= 1 && r.ReferencePhysicalCut < r.PhysicalCut));
        }
        foreach (var b in bases)
            Need(b is { SchemaVersion: 1, Domain: Domain + "/basis-observation" } && b.Scope == Identity &&
                Token(b.ReceiptId) && Token(b.BasisId) && b.EffectiveFromOffsetTicks is >= 0 and <= 6_000_000 &&
                (b.EffectiveUntilExclusiveOffsetTicks is null ||
                    b.EffectiveUntilExclusiveOffsetTicks > b.EffectiveFromOffsetTicks &&
                    b.EffectiveUntilExclusiveOffsetTicks <= 6_000_000) &&
                b.BasisSourceEventOffsetTicks > 0 && b.BasisSourceEventOffsetTicks <= b.ObserverReceiptOffsetTicks &&
                b.ObserverReceiptOffsetTicks <= 6_000_000);
        Need(bases[0].ReceiptId != bases[1].ReceiptId && bases[0].BasisId != bases[1].BasisId &&
            bases[0].EffectiveFromOffsetTicks == 0 && bases[0].EffectiveUntilExclusiveOffsetTicks == bases[1].EffectiveFromOffsetTicks &&
            bases[1].EffectiveUntilExclusiveOffsetTicks is null &&
            bases[0].ObserverReceiptOffsetTicks < bases[1].ObserverReceiptOffsetTicks);
        Need(factor is { SchemaVersion: 1, Domain: Domain + "/factor-observation" } && factor.Scope == Identity &&
            Token(factor.ObservationId) && Token(factor.ActionId) &&
            factor.OldBasisId == bases[0].BasisId && factor.NewBasisId == bases[1].BasisId &&
            factor.EffectiveEventOffsetTicks == bases[1].EffectiveFromOffsetTicks &&
            factor.NewSharesNumerator is >= 1 and <= 1000 && factor.OldSharesDenominator is >= 1 and <= 1000 &&
            (factor.ActionKind switch { "forwardSplit" => factor.NewSharesNumerator > factor.OldSharesDenominator,
                "reverseSplit" => factor.NewSharesNumerator < factor.OldSharesDenominator, _ => false }) &&
            factor.AnnouncedSourceEventOffsetTicks > 0 &&
            factor.AnnouncedSourceEventOffsetTicks <= factor.EffectiveEventOffsetTicks &&
            factor.AnnouncedSourceEventOffsetTicks <= factor.ObserverReceiptOffsetTicks &&
            factor.ObserverReceiptOffsetTicks <= 6_000_000);

        for (int i = 0; i < Count; ++i)
        {
            using var doc = JsonDocument.Parse(raw[i], RawOptions);
            var r = doc.RootElement;
            _ = Clock(r.GetProperty("eventAtUtc").GetString());
            _ = Clock(r.GetProperty("receivedAtUtc").GetString());
            Need(r.GetProperty("kind").GetString() == (i == 0 ? "snapshot" : "update") &&
                r.GetProperty("marketStatus").GetString() == "open" &&
                RawPrice.IsMatch(r.GetProperty("bid").GetRawText()) && RawPrice.IsMatch(r.GetProperty("ask").GetRawText()));
        }
        // Reuse the existing native lossless quote reader and require physical EOF plus the complete admitted clock.
        var quotes = new QuoteReplayReader(Age).Read(raw).Select((a, i) =>
        {
            var q = a.Quote;
            long ev = (q.EventAtUtc - Origin).Ticks, rx = (q.ReceivedAtUtc - Origin).Ticks;
            int bid = Cents(q.Bid), ask = Cents(q.Ask);
            Need(a.Line == i + 1 && a.EntryDataReady && a.Result == QuoteResult.Ready && q.MarketStatus == MarketStatus.Open &&
                q.Sequence == i + 1 && q.Source == Identity.QuoteSource && q.Instrument == Identity.Instrument &&
                rx == requests[i].ExpectedQuoteReceiptOffsetTicks && ev > 0 && rx - ev == 100_000 && bid < ask);
            return new Raw(i + 1, q.Sequence, q.Source, q.Instrument, ev, rx, bid, ask,
                PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(raw[i] + "\n")));
        }).ToArray();
        Need(quotes.Length == Count);
        return new(requests, bases, factor, quotes);
    }
}
