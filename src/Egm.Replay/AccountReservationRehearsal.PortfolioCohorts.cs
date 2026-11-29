using System.Numerics;
using System.Text.Json;

namespace Egm.Replay;

internal static partial class AccountReservationRehearsal
{
    // Narrow one-way adapter: the separate reservation demonstration receives
    // only native, checked fixture evidence, never an earlier JSON report.
    internal readonly struct CohortSymbol(string instrument, int? multiplier, long? heldUnits, long? openingBuyLeaves,
        long? openingSellLeaves, long? markCents, string? quoteStatus, string? nativeQuoteVerdict,
        long? physicalQuoteLine, long? quoteSequence, DateTimeOffset? quoteSourceAtUtc,
        DateTimeOffset? quoteReceivedAtUtc, long? askCents)
    {
        internal readonly string Instrument = instrument;
        internal readonly int? Multiplier = multiplier;
        internal readonly long? HeldUnits = heldUnits, OpeningBuyLeaves = openingBuyLeaves, OpeningSellLeaves = openingSellLeaves,
            MarkCents = markCents, PhysicalQuoteLine = physicalQuoteLine, QuoteSequence = quoteSequence, AskCents = askCents;
        internal readonly string? QuoteStatus = quoteStatus, NativeQuoteVerdict = nativeQuoteVerdict;
        internal readonly DateTimeOffset? QuoteSourceAtUtc = quoteSourceAtUtc, QuoteReceivedAtUtc = quoteReceivedAtUtc;
    }

    internal sealed class CohortLeg
    {
        public required int Cohort { get; init; }
        public required string Id { get; init; }
        public required string Instrument { get; init; }
        public required string Strategy { get; init; }
        public required string Bias { get; init; }
        public required int Units { get; init; }
        public required string? LimitCents { get; init; }
    }

    private sealed class CohortPlan
    {
        public required int SchemaVersion { get; init; }
        public required string Kind { get; init; }
        public required PortfolioScope Scope { get; init; }
        public required OpeningPins OpeningPins { get; init; }
        public required string QuoteInventorySha256 { get; init; }
        public required string PriceBasis { get; init; }
        public required string AccountCapCents { get; init; }
        public required int NativeMaxQuoteAgeMs { get; init; }
        public required AgeLimit QuoteAge { get; init; }
        public required QuoteExpectation[] ExpectedTapes { get; init; }
        public required CohortLeg[] Legs { get; init; }
    }

    internal static (PortfolioScope Scope, string AccountCapCents, BigInteger Cap, BigInteger? OpeningTotal,
        string[] UnavailableInstruments, CohortSymbol[] Symbols, CohortLeg[] Legs) ReadCohortEvidence(string[] paths, string[] pins)
    {
        if (paths.Length != 6 || pins.Length != 6 || pins.Any(p => !PinnedSyntheticInput.IsPin(p)) ||
            pins.Distinct(StringComparer.Ordinal).Count() != 6)
            throw new InvalidDataException("Expected six separately pinned bounded fixture inputs.");

        T Read<T>(int index) where T : class =>
            JsonSerializer.Deserialize<T>(PinnedSyntheticInput.Read(paths[index], PortfolioDocumentLimit, pins[index],
                "portfolio cohort input"), QuoteReplayReader.Json)
            ?? throw new InvalidDataException("Expected a versioned fixture input.");
        var opening = ReconcilePortfolioOpening(Read<PortfolioRoster>(0), Read<PortfolioTruth>(1),
            Read<PortfolioDetail>(2), Read<PortfolioMarks>(3));
        var plan = Read<CohortPlan>(4);
        var inventory = Read<ScenarioTapes>(5);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticPortfolioCohortPlan", Legs.Length: >= 1 and <= ScenarioMaxProposals })
            throw new InvalidDataException("Expected a bounded cohort plan.");
        int ordinal = 0;
        foreach (var item in plan.Legs)
        {
            if (item is null || item.Cohort < Math.Max(1, ordinal) || item.Cohort > ordinal + 1
                || !Identifier(item.Strategy) || item.Strategy.Equals("manual", StringComparison.OrdinalIgnoreCase)
                || item.Bias is not ("long" or "short")
                || item.Bias == "long" && item.LimitCents is null || item.Bias == "short" && item.LimitCents is not null)
                throw new InvalidDataException("Invalid cohort order, identity or bias.");
            ordinal = item.Cohort;
        }

        // Bearish rows only join inventory/identity validation; they carry no
        // proposed executable price and never reach the monetary allocator.
        var contract = new PortfolioScenario(1, "syntheticPortfolioCapScenario", plan.Scope, plan.OpeningPins,
            plan.QuoteInventorySha256, plan.PriceBasis, plan.AccountCapCents, plan.NativeMaxQuoteAgeMs,
            plan.QuoteAge, plan.ExpectedTapes, plan.Legs.Select(row => new ScenarioProposal(row.Id,
                row.Instrument, row.Units, row.LimitCents!)).ToArray());
        ValidateScenario(opening, new(pins[0], pins[1], pins[2], pins[3]), contract, inventory, pins[5], allowUnpricedRows: true);
        var quotes = ReadScenarioQuotes(contract, inventory);

        var symbols = opening.Rows.Select(row =>
        {
            quotes.TryGetValue(row.Member.Instrument, out var quote);
            return new CohortSymbol(row.Member.Instrument, row.Member.Multiplier, row.Units?.HeldUnits,
                row.Units?.WorkingBuyLeaves, row.Units?.WorkingSellLeaves, row.Mark.CentsPerUnderlyingUnit,
                quote?.Status, quote?.NativeVerdict, quote?.PhysicalLine, quote?.Sequence,
                quote?.Clock?.SourceAtUtc, quote?.Clock?.ReceivedAtUtc, quote?.AskCents);
        }).ToArray();
        return (opening.Roster.Scope,
            plan.AccountCapCents, ReadScenarioInteger(plan.AccountCapCents, 64, false), opening.Total?.Combined,
            opening.UnavailableInstruments, symbols, plan.Legs);
    }
}
