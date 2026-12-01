using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

namespace Egm.PaperCausalStudy;

internal static partial class CausalStudy
{
    private const string Domain = "egm-causal-two-decision-v1";
    private const string Source = "synthetic-two-decision", Owner = "study-owner", Instrument = "DEMO";
    private const int Age = 250, Unit = 1;
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions Wire = new() { AllowDuplicateProperties = false, MaxDepth = 8 };
    private static readonly DateTimeOffset Origin = Clock("2032-04-02T15:00:00.0000000Z");
    private static readonly string[] Plans = [
        "55b1ef042442e41fde5fbdeb8ede7c1159ce1c05ed775ac665abc079824ba9d2",
        "b4a4a2d98a162adde8c6474ae36d8b5a52092d3517adb04e4e902862bfc9b986",
        "b6d06d1e380332f1cc705d03b940b08a4c1c48fe726e82cd43a4b94013912c7a",
        "432340461b6e3c9e39521baef1caab46b193162fe36232fec7289f48d68e5b35",
        "382d9d9cba192a10938e35b0619c474131f15d15b0b4fcd5a4100026d0552927"
    ];
    private static readonly string[] Runs = ["wait-complete", "wait-halted", "enter-complete", "enter-halted", "enter-unfilled"];

    private sealed record DecisionCut(string Decision, int PhysicalQuoteLine, string ReceiptAtUtc);
    private sealed record Bindings(string BuyOrderId, string BuySubmitId, string BuyFillId,
        string SellOrderId, string SellSubmitId, string SellFillId, string BuyOwner, string SellOwner,
        string BuySide, string SellSide, int Quantity);
    private sealed record EntryTerms(int AskLimitCents, string DeadlineAtUtc);
    private sealed record ReduceTerms(int BidLimitCents, string DeadlineAtUtc);
    private sealed record Contract(int SchemaVersion, string Domain, string NativeSource, string Instrument,
        string Venue, string FixtureOwner, int FixtureUnitCap, int MaxNativeQuoteAgeMs, string OriginAtUtc,
        int FeesPerActualFilledUnitCents, string CutoffOrder, string OutcomeBasis, DecisionCut[] Decisions,
        Bindings Bindings, EntryTerms Entry, ReduceTerms Reduce);
    private sealed record Proposal(string Decision, string Action);
    private sealed record Proposed(int SchemaVersion, string Domain, string Owner, Proposal[] Proposals);
    private sealed record Offers(int SchemaVersion, string Domain, string Owner, int? EntryBuyFillOfferLine,
        int[] ReduceSellFillOfferLines, int PerOfferUnits);
    private sealed record Plan(int SchemaVersion, string Domain, string Run, string Owner, string QuoteSha256,
        string DecisionContractSha256, string ProposalSha256, string ExecutionSha256);
    private sealed record QuoteRow(QuoteAudit Audit, int Bid, int Ask)
    {
        internal long Line => Audit.Line;
        internal DateTimeOffset SourceTime => Audit.Quote.EventAtUtc;
        internal DateTimeOffset Receipt => Audit.Quote.ReceivedAtUtc;
    }
    private sealed record Prepared(Plan Plan, string PlanSha256, Contract Contract, Proposed Proposed, Offers Offers,
        string[] Quotes, QuoteRow[] Rows);
    private static InvalidDataException Refuse() => new("Invalid sealed causal study evidence.");
    private static void Need(bool ok) { if (!ok) throw Refuse(); }
    private static DateTimeOffset Clock(string? value)
    {
        if (value is not { Length: 28 } || !DateTimeOffset.TryParseExact(value, "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'",
            CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var utc))
            throw Refuse();
        return utc;
    }
    private static string Ascii(byte[] bytes)
    {
        Need(bytes.Length > 1 && bytes[^1] == 10 && bytes.All(c => c is >= 32 and <= 126 or 10));
        return Encoding.ASCII.GetString(bytes);
    }
    private static T One<T>(byte[] bytes) where T : class
    {
        var s = Ascii(bytes);
        Need(s.IndexOf('\n') == s.Length - 1);
        return JsonSerializer.Deserialize<T>(bytes, Json) ?? throw Refuse();
    }
    private static int Cents(decimal price)
    {
        Need(price is > 0 and <= 10000 && decimal.Truncate(price * 100) == price * 100);
        return checked((int)(price * 100));
    }
    private static Prepared Prepare(string[] args)
    {
        Need(args.Length == 10 && Enumerable.Range(0, 5).All(i => PinnedSyntheticInput.IsPin(args[i * 2 + 1])));
        for (int i = 0; i < 10; i += 2)
            Need(Path.IsPathFullyQualified(args[i]) && Path.GetFullPath(args[i]) == args[i]);
        Need(Enumerable.Range(0, 5).Select(i => args[i * 2]).Distinct(StringComparer.Ordinal).Count() == 5);
        var quote = PinnedSyntheticInput.Read(args[0], 4096, args[1], "quotes");
        var contract = One<Contract>(PinnedSyntheticInput.Read(args[2], 2048, args[3], "contract"));
        var proposed = One<Proposed>(PinnedSyntheticInput.Read(args[4], 512, args[5], "proposals"));
        var offers = One<Offers>(PinnedSyntheticInput.Read(args[6], 512, args[7], "offers"));
        var plan = One<Plan>(PinnedSyntheticInput.Read(args[8], 1024, args[9], "plan"));
        int branch = Array.IndexOf(Runs, plan.Run);
        Need(branch >= 0 && plan is { SchemaVersion: 1, Domain: Domain + "/plan", Owner: Owner } &&
            plan.QuoteSha256 == args[1] && plan.DecisionContractSha256 == args[3] &&
            plan.ProposalSha256 == args[5] && plan.ExecutionSha256 == args[7]);
        Need(contract is { SchemaVersion: 1, Domain: Domain + "/contract", NativeSource: Source, Instrument: Instrument,
            Venue: "VENUE-DEMO", FixtureOwner: Owner, FixtureUnitCap: Unit, MaxNativeQuoteAgeMs: Age,
            FeesPerActualFilledUnitCents: Unit, CutoffOrder: "physicalLinePlusReceiptBeforeAction",
            OutcomeBasis: "actualDecodedNativeReceiptsOnly", Decisions.Length: 2, Entry.AskLimitCents: 100,
            Reduce.BidLimitCents: 104 } && Clock(contract.OriginAtUtc) == Origin);
        Need(contract.Bindings == new Bindings("B1", "SB1", "FB1", "S1", "SS1", "FS1", Owner, Owner, "buy", "sell", Unit));
        Need(proposed is { SchemaVersion: 1, Domain: Domain + "/proposals", Owner: Owner, Proposals.Length: 2 } &&
            proposed.Proposals[0] == new Proposal("D1", branch < 2 ? "wait" : "enterOne") &&
            proposed.Proposals[1] == new Proposal("D2", "reduceOne"));
        Need(offers is { SchemaVersion: 1, Domain: Domain + "/execution", Owner: Owner, PerOfferUnits: Unit } &&
            offers.EntryBuyFillOfferLine == (branch == 4 ? (int?)null : 3) &&
            offers.ReduceSellFillOfferLines.SequenceEqual([5, 6, 7]));

        string[] quotes = Ascii(quote)[..^1].Split('\n');
        Need(quotes.Length == 7 && quotes.All(line => line.Length is > 0 and <= 512));
        foreach (var line in quotes)
        {
            using var raw = JsonDocument.Parse(line, Wire);
            var row = raw.RootElement;
            _ = Clock(row.GetProperty("eventAtUtc").GetString());
            _ = Clock(row.GetProperty("receivedAtUtc").GetString());
            Need(row.GetProperty("marketStatus").GetString() is "open" or "halted" &&
                row.GetProperty("kind").GetString() is "snapshot" or "update");
        }
        var decoded = new QuoteReplayReader(Age).Read(quotes).Select(x => new QuoteRow(x, Cents(x.Quote.Bid), Cents(x.Quote.Ask))).ToArray();
        for (int i = 0; i < decoded.Length; ++i)
        {
            var row = decoded[i];
            var expected = i == 5 && (branch == 1 || branch == 3) ? QuoteResult.MarketHalted : QuoteResult.Ready;
            Need(row.Audit.Quote.Source == Source && row.Audit.Quote.Instrument == Instrument && row.Line == i + 1 &&
                row.Audit.Quote.Sequence == i + 1 && row.Audit.Result == expected &&
                row.Audit.Quote.Kind == (i is 0 or 6 ? QuoteKind.Snapshot : QuoteKind.Update));
        }
        Need(contract.Decisions[0] is { Decision: "D1", PhysicalQuoteLine: 2 } d1 &&
            Clock(d1.ReceiptAtUtc) == decoded[1].Receipt && decoded[1].Receipt == Origin.AddTicks(1_000_000));
        Need(contract.Decisions[1] is { Decision: "D2", PhysicalQuoteLine: 4 } d2 &&
            Clock(d2.ReceiptAtUtc) == decoded[3].Receipt && decoded[3].Receipt == Origin.AddTicks(2_200_000));
        var entryDeadline = Clock(contract.Entry.DeadlineAtUtc);
        var reduceDeadline = Clock(contract.Reduce.DeadlineAtUtc);
        Need(entryDeadline == Origin.AddTicks(1_200_000) && reduceDeadline == Origin.AddTicks(2_700_000) &&
            decoded[2].Receipt == entryDeadline && decoded[2].SourceTime > decoded[1].Receipt &&
            decoded[2].Ask == contract.Entry.AskLimitCents &&
            decoded[3].Bid < contract.Reduce.BidLimitCents &&
            decoded[4].Receipt == decoded[3].Receipt && decoded[4].SourceTime > decoded[3].SourceTime &&
            decoded[4].Bid >= contract.Reduce.BidLimitCents &&
            decoded[5].Receipt == reduceDeadline && decoded[5].SourceTime > decoded[3].Receipt &&
            decoded[5].Bid >= contract.Reduce.BidLimitCents &&
            decoded[6].Receipt == reduceDeadline.AddTicks(1) && decoded[6].SourceTime > decoded[3].Receipt &&
            decoded[6].Bid >= contract.Reduce.BidLimitCents);
        return new(plan, args[9], contract, proposed, offers, quotes, decoded);
    }
}
