using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

namespace Egm.ProtectedOrderRateEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-protected-order-rate-v1";
    private const int Count = 23, Cap = 6, Age = 250;
    private const long Window = 10_000_000;
    private static readonly DateTimeOffset Origin = Clock("2032-04-03T15:00:00.0000000Z");
    private static readonly BookScope Owned = new("fixture-book-1", "DEMO", "VENUE-DEMO", "scope-owner", "synthetic-protected-rate");
    private static readonly string[] PlanPins = [
        "703b562c3660fa57c57acadc0b3ba145263e9876a7a56533efce84bdc19bdeaf",
        "6589085dd7ab1ef5ee86b01e7c822db18070efa76eefba8b89587488e3d45388"
    ];
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions Wire = new() { AllowDuplicateProperties = false, MaxDepth = 12 };
    private sealed record BookScope(string Account, string Instrument, string Venue, string Owner, string Source);
    private sealed record Allowance(int OrdinaryEntry, int ProtectedReduction, int ProtectedReconciliation);
    private sealed record PriceFloor(string NativeOrderId, int MinBidCents);
    private sealed record FillLimits(int EntryAskDefaultCents, int ReducingBidDefaultCents, PriceFloor[] ReducingPerOrderBidFloors);
    private sealed record Policy(int SchemaVersion, string Domain, string OriginAtUtc, int QuoteAgeLimitMs,
        int NativeFixtureMaxPotentialUnits, int TickSizeNs, string ScopeKind, string WindowOrder, long WindowWidthTicks,
        int CountWindows, Allowance Allowances, string Authority, string DedupeScope, string QuoteCallback, FillLimits FillLimits,
        string[] AdmissionOrder, string[] ReadOrder, string InboundDuplicatesAndOrphans);
    private sealed record Opening(int OwnedHeldUnits, string? WorkingOrder);
    private sealed record Candidate(string AttemptId, string NativeOrderId, string NativeSubmitId, BookScope Scope,
        string Side, int Quantity, int OriginalPhysicalLine);
    private sealed record ReadCandidate(string AttemptId, int OriginalPhysicalLine);
    private sealed record Trust(int SchemaVersion, string Domain, BookScope Scope, string SourceAndClockAuthority,
        Opening VerifiedEmptyOpening, int[] UnavailableAuthorityAtPhysicalLines, int ScopeRestorationAtPhysicalLine,
        bool ProveNoBrokerAccount, Candidate[] AuthorizedCandidateProposals, ReadCandidate[] AuthorizedProjectionRequests);
    private sealed record Plan(int SchemaVersion, string Domain, string Run, string PolicySha256, string ScopeSha256,
        string QuoteSha256, string OperationSha256, int QuoteCount, string SourceAndReceiptGrid);
    private sealed record RawOperation(int SchemaVersion, string Domain, int PhysicalLine, string ReceiptAtUtc,
        string RawQuoteSha256, JsonElement Operation);
    private abstract record Operation(BookScope ClaimScope);
    private sealed record Submit(string Type, string AttemptId, string NativeOrderId, string NativeSubmitId, string Side,
        int Quantity, string RequestedLane, BookScope ClaimScope) : Operation(ClaimScope);
    private sealed record Read(string Type, string AttemptId, BookScope ClaimScope) : Operation(ClaimScope);
    private sealed record Offer(string Type, string CallbackId, string NativeOrderId, string Side, int Units,
        int OriginPhysicalLine, string OriginRawQuoteSha256, BookScope ClaimScope) : Operation(ClaimScope);
    private sealed record Cut(QuoteAudit Audit, string RawQuoteSha256, long ReceiptTick, long SourceTick, int Bucket,
        int Bid, int Ask, bool VerifiedScopeKnown, Operation? Operation)
    {
        internal int Line => checked((int)Audit.Line);
    }
    private sealed record Prepared(Plan Plan, string PlanPin, Policy Policy, Trust Trust, string[] Quotes, Cut[] Cuts);
    private static InvalidDataException Refuse() => new("Invalid sealed protected rate evidence.");
    private static void Need(bool valid) { if (!valid) throw Refuse(); }
    private static DateTimeOffset Clock(string? s)
    {
        if (s is not { Length: 28 } || !DateTimeOffset.TryParseExact(s, "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'",
            CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var t))
            throw Refuse();
        return t;
    }
    private static string[] Lines(byte[] bytes, int count, int perLine)
    {
        Need(bytes.Length > 1 && bytes[^1] == 10 && bytes.All(x => x is >= 32 and <= 126 or 10));
        string[] lines = Encoding.ASCII.GetString(bytes)[..^1].Split('\n');
        Need(lines.Length == count && lines.All(x => x.Length >= 1 && x.Length <= perLine));
        return lines;
    }
    private static T Parse<T>(string text) where T : class => JsonSerializer.Deserialize<T>(text, Json) ?? throw Refuse();
    private static T Parse<T>(JsonElement value) where T : class => value.Deserialize<T>(Json) ?? throw Refuse();
    private static int Cents(decimal price)
    {
        Need(price > 0 && price <= 10000 && price * 100 == decimal.Truncate(price * 100));
        return checked((int)(price * 100));
    }
    private static bool Name(string? id) => id is { Length: >= 1 and <= 40 } &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c == '-');
    private static bool Side(string id) => id is "buy" or "sell";
    private static bool Shaped(BookScope value) => Name(value.Account) && Name(value.Instrument) && Name(value.Venue)
        && Name(value.Owner) && Name(value.Source);

    private static Prepared Prepare(string[] args)
    {
        Need(args.Length == 10 && Enumerable.Range(0, 5).All(i => PinnedSyntheticInput.IsPin(args[i * 2 + 1])));
        string[] paths = Enumerable.Range(0, 5).Select(i => args[i * 2]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count() == 5 &&
            paths.All(p => Path.IsPathFullyQualified(p) && Path.GetFullPath(p) == p));
        byte[] FileAt(int i, int bound, string role) => PinnedSyntheticInput.Read(paths[i], bound, args[i * 2 + 1], role);
        var policy = Parse<Policy>(Lines(FileAt(0, 2048, "policy"), 1, 2048)[0]);
        var trust = Parse<Trust>(Lines(FileAt(1, 4096, "scope"), 1, 4096)[0]);
        var quotes = Lines(FileAt(2, 8192, "quotes"), Count, 512);
        var ops = Lines(FileAt(3, 16384, "operations"), Count, 1024);
        var plan = Parse<Plan>(Lines(FileAt(4, 1024, "plan"), 1, 1024)[0]);
        Need(plan is { SchemaVersion: 1, Domain: Domain + "/plan", Run: "early" or "delayed", QuoteCount: Count,
            SourceAndReceiptGrid: "100nsUTC" } && plan.PolicySha256 == args[1] && plan.ScopeSha256 == args[3] &&
            plan.QuoteSha256 == args[5] && plan.OperationSha256 == args[7]);

        Need(policy is { SchemaVersion: 1, Domain: Domain + "/contract", QuoteAgeLimitMs: Age,
            NativeFixtureMaxPotentialUnits: Cap, TickSizeNs: 100, ScopeKind: "exactOwnedSyntheticPaperBook",
            WindowOrder: "receiptThenPhysicalOrdinal", WindowWidthTicks: Window, CountWindows: 2,
            Allowances: { OrdinaryEntry: 1, ProtectedReduction: 1, ProtectedReconciliation: 1 },
            Authority: "oneSerializedSyntheticBookNoOtherWriter", DedupeScope: "exactTypedAttemptBodyAndOwnerAcrossWindowsNoNewDispatch",
            QuoteCallback: "genuineNativeReadyBoundSourceAndReceiptStrictlyAfterOriginalAcceptedSubmit",
            InboundDuplicatesAndOrphans: "neverChangeOutboundCreditOrReadCapacity",
            FillLimits: { EntryAskDefaultCents: 105, ReducingBidDefaultCents: 103, ReducingPerOrderBidFloors.Length: 1 } } &&
            Clock(policy.OriginAtUtc) == Origin &&
            policy.FillLimits.ReducingPerOrderBidFloors[0] == new PriceFloor("S3", 107));
        Need(policy.AdmissionOrder.SequenceEqual(["currentKnownScope", "typedRoleAndNonAuthoritativeLaneAgreement",
            "existingAttemptExactReplayOrConflictingBodyNoDisclosure", "independentlyApprovedNewCandidateAndOriginalOrdinal",
            "preApplyNativeReadyAndOwnedWorkingEvidence", "correspondingRateCapacity", "consumeOnceBeforeNativeApply"]) &&
            policy.ReadOrder.SequenceEqual(["currentKnownScope", "exactReplayOrConflict", "protectedReadCapacity",
                "consumeOnceBeforeDesignatedActualRead"]));

        Need(trust is { SchemaVersion: 1, Domain: Domain + "/scope", SourceAndClockAuthority: "independentlyAuthoredQuoteReceipt",
            VerifiedEmptyOpening: { OwnedHeldUnits: 0, WorkingOrder: null }, ScopeRestorationAtPhysicalLine: 17,
            ProveNoBrokerAccount: true, AuthorizedCandidateProposals.Length: 10, AuthorizedProjectionRequests.Length: 4 } &&
            trust.Scope == Owned && trust.UnavailableAuthorityAtPhysicalLines.SequenceEqual([16]));
        Need(trust.AuthorizedCandidateProposals.All(c => c is not null && c.Scope == Owned && Name(c.AttemptId) &&
            Name(c.NativeOrderId) && Name(c.NativeSubmitId) && Side(c.Side) && c.Quantity is >= 1 and <= Cap));
        Need(trust.AuthorizedProjectionRequests.All(c => c is not null && Name(c.AttemptId)));
        Need(trust.AuthorizedCandidateProposals.Select(c => c.AttemptId).Concat(
            trust.AuthorizedProjectionRequests.Select(c => c.AttemptId)).Distinct(StringComparer.Ordinal).Count() == 14 &&
            trust.AuthorizedCandidateProposals.Select(c => c.NativeOrderId).Distinct(StringComparer.Ordinal).Count() == 10 &&
            trust.AuthorizedCandidateProposals.Select(c => c.NativeSubmitId).Distinct(StringComparer.Ordinal).Count() == 10 &&
            trust.AuthorizedCandidateProposals.Select(c => c.OriginalPhysicalLine).SequenceEqual([2,4,5,6,10,11,12,13,15,19]) &&
            trust.AuthorizedProjectionRequests.Select(c => c.OriginalPhysicalLine).SequenceEqual([8,9,16,18]));

        foreach (var line in quotes)
        {
            using var raw = JsonDocument.Parse(line, Wire);
            var el = raw.RootElement;
            _ = Clock(el.GetProperty("eventAtUtc").GetString());
            _ = Clock(el.GetProperty("receivedAtUtc").GetString());
            Need(el.GetProperty("kind").GetString() is "snapshot" or "update" && el.GetProperty("marketStatus").GetString() == "open");
        }
        var audit = new QuoteReplayReader(Age).Read(quotes).ToArray();
        var hashes = quotes.Select(line => PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(line + "\n"))).ToArray();
        var cuts = new Cut[Count];
        for (int i = 0; i < Count; i++)
        {
            var a = audit[i];
            int line = i + 1;
            long rx = (a.Quote.ReceivedAtUtc - Origin).Ticks, ev = (a.Quote.EventAtUtc - Origin).Ticks;
            Need(a.Line == line && a.Quote.Sequence == line && a.Quote.Source == Owned.Source &&
                a.Quote.Instrument == Owned.Instrument && a.Quote.Kind == (i == 0 ? QuoteKind.Snapshot : QuoteKind.Update) &&
                a.Quote.MarketStatus == MarketStatus.Open && 0 <= ev && ev <= rx && rx < Window * 2 &&
                a.Result == (line == 11 ? QuoteResult.StaleQuote : QuoteResult.Ready));
            var obs = Parse<RawOperation>(ops[i]);
            Need(obs is { SchemaVersion: 1, Domain: Domain + "/observation" } && obs.PhysicalLine == line &&
                Clock(obs.ReceiptAtUtc) == a.Quote.ReceivedAtUtc && obs.RawQuoteSha256 == hashes[i]);
            var shape = obs.Operation;
            Operation? op = shape.GetProperty("type").GetString() switch
            {
                "proposeSubmit" => Parse<Submit>(shape),
                "requestReconciliation" => Parse<Read>(shape),
                "offerFillCallback" => Parse<Offer>(shape),
                "noOperation" when shape.EnumerateObject().Count() == 1 => null,
                _ => throw Refuse()
            };
            if (op is not null) Need(Shaped(op.ClaimScope));
            if (op is Submit sub)
            {
                Need(Name(sub.AttemptId) && Name(sub.NativeOrderId) && Name(sub.NativeSubmitId) && Side(sub.Side) &&
                    sub.Quantity is >= 1 and <= Cap && sub.RequestedLane is "ordinaryEntry" or "protectedReduction");
                var authorized = trust.AuthorizedCandidateProposals.SingleOrDefault(x => x.AttemptId == sub.AttemptId) ?? throw Refuse();
                Need(sub.NativeOrderId == authorized.NativeOrderId && sub.NativeSubmitId == authorized.NativeSubmitId &&
                    sub.Side == authorized.Side && (line == authorized.OriginalPhysicalLine ||
                    (sub.AttemptId == "R2" && line is 14 or 23)) &&
                    (sub.Quantity == authorized.Quantity || (sub.AttemptId == "R2" && line == 23 && sub.Quantity == 2)));
            }
            else if (op is Read read)
                Need(trust.AuthorizedProjectionRequests.Contains(new ReadCandidate(read.AttemptId, line)));
            else if (op is Offer offer)
                Need(Name(offer.CallbackId) && Name(offer.NativeOrderId) && Side(offer.Side) && offer.Units is >= 1 and <= Cap &&
                    1 <= offer.OriginPhysicalLine && offer.OriginPhysicalLine <= line &&
                    offer.OriginRawQuoteSha256 == hashes[offer.OriginPhysicalLine - 1]);

            cuts[i] = new(a, hashes[i], rx, ev, checked((int)(rx / Window)),
                Cents(a.Quote.Bid), Cents(a.Quote.Ask), !trust.UnavailableAuthorityAtPhysicalLines.Contains(line), op);
        }
        Need(cuts[10] is { SourceTick: 3_990_000, ReceiptTick: 6_500_000 } &&
            cuts[12].ReceiptTick == Window - 1 && cuts[13..19].All(c => c.ReceiptTick == Window) &&
            cuts[16].SourceTick == 9_000_000 && cuts[15].Operation is Read { AttemptId: "Q-UNKNOWN" });
        var change = plan.Run == "delayed";
        Need((change ? cuts[6].Operation is null && cuts[14].Operation is Submit { AttemptId: "R-WORKING" }
                : cuts[6].Operation is Offer { CallbackId: "FS1" } && cuts[14].Operation is null) &&
            cuts[16].Operation is Offer late && late.CallbackId == "FS1" && late.OriginPhysicalLine == (change ? 17 : 7));

        // All same-receipt roles must retain their originally authored physical identity.
        for (int i = 0; i < cuts.Length; ++i)
        {
            if (cuts[i].Operation is Offer offer && offer.OriginPhysicalLine != cuts[i].Line)
                Need(cuts[offer.OriginPhysicalLine - 1].Operation is Offer first &&
                    (offer == first || (cuts[i].Line == 22 && offer with { ClaimScope = Owned } == first)));
        }
        return new(plan, args[9], policy, trust, quotes, cuts);
    }
}
