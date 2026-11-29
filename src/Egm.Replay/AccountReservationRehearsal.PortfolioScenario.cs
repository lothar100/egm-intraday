using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace Egm.Replay;

internal static partial class AccountReservationRehearsal
{
    private const string ScenarioPriceBasis = "syn-major-units-per-underlying-v1";
    private const int ScenarioMaxRowsPerTape = 64;
    private const int ScenarioMaxBytesPerTape = 16 << 10;
    private const int ScenarioMaxAllTapeBytes = 64 << 10;
    private const int ScenarioMaxBytesPerLine = 1024;
    private const int ScenarioMaxProposals = 32;
    private static readonly UTF8Encoding ScenarioUtf8 = new(false, true);
    private static readonly Regex ExactNativePrice = new(@"^-?(?:0|[1-9][0-9]{0,16})(?:[.][0-9]{1,2})?$",
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);

    private sealed record OpeningPins(string RosterSha256, string AccountTruthSha256, string DetailSha256, string MarksSha256);
    private sealed record QuoteExpectation(string Instrument, string Source, string TapeIdentity, string TapeSha256,
        int PhysicalRows, long FinalSequence,
        [property: JsonConverter(typeof(PortfolioUtcTimestampConverter))] DateTimeOffset FinalReceiptAtUtc);
    private sealed record ScenarioProposal(string Id, string Instrument, int Units, string LimitCents);
    private sealed record PortfolioScenario(int SchemaVersion, string Kind, PortfolioScope Scope, OpeningPins OpeningPins,
        string QuoteInventorySha256, string PriceBasis, string AccountCapCents, int NativeMaxQuoteAgeMs, AgeLimit QuoteAge,
        QuoteExpectation[] ExpectedTapes, ScenarioProposal[] HypotheticalBuys);
    private sealed record CapturedTape(PortfolioScope Scope, string Instrument, string Source, string TapeIdentity,
        string TapeSha256, int PhysicalRows, bool CompleteThroughCut, string NativeJsonlBase64);
    private sealed record ScenarioTapes(int SchemaVersion, string Kind, PortfolioScope Scope, string PriceBasis, CapturedTape[] Tapes);
    private sealed record ScenarioQuote(string Status, string? NativeVerdict, long? PhysicalLine, long? Sequence,
        CaptureClock? Clock, long? BidCents, long? AskCents);
    private sealed record ScenarioRow(string Instrument, ScenarioQuote Quote, string Status, long HypotheticalBuyUnits,
        string? FixtureMarkCents, string? CommonBasisCents, string? HypotheticalGrossCents);

    internal static void WritePortfolioScenario(string rosterPath, string rosterPin, string truthPath, string truthPin,
        string detailPath, string detailPin, string marksPath, string marksPin, string scenarioPath, string scenarioPin,
        string capturePath, string capturePin, Stream output)
    {
        var opening = ReadPortfolioOpening(rosterPath, rosterPin, truthPath, truthPin, detailPath, detailPin, marksPath, marksPin);
        var scenario = ReadPortfolio<PortfolioScenario>(scenarioPath, scenarioPin);
        var inventory = ReadPortfolio<ScenarioTapes>(capturePath, capturePin);
        var openingPins = new OpeningPins(rosterPin, truthPin, detailPin, marksPin);
        ValidateScenario(opening, openingPins, scenario, inventory, capturePin);
        var cap = ReadScenarioInteger(scenario.AccountCapCents, 64, false);
        var proposals = scenario.HypotheticalBuys.ToLookup(p => p.Instrument, StringComparer.Ordinal);
        var quoteProofs = ReadScenarioQuotes(scenario, inventory);

        BigInteger? hypothetical = opening.Total is not null ? BigInteger.Zero : null;
        var rows = new List<ScenarioRow>();
        foreach (var row in opening.Rows)
        {
            string instrument = row.Member.Instrument;
            if (!quoteProofs.TryGetValue(instrument, out var quote))
            {
                if (hypothetical is { } current && row.Value is { } existing)
                    hypothetical = current + existing.Combined;
                continue;
            }

            var legs = proposals[instrument].ToArray();
            long quantity = legs.Sum(p => (long)p.Units);
            var highest = legs.Max(p => ReadScenarioInteger(p.LimitCents, 40, true));
            string status;
            BigInteger? commonBasis = null;
            BigInteger? gross = null;
            if (opening.Total is null || row.Units is null || row.Member.Multiplier is null)
                status = "openingUnavailable";
            else if (row.Mark.CentsPerUnderlyingUnit is not { } mark)
                status = "proposedSymbolMarkUnavailable";
            else if (quote.AskCents is not { } ask)
                status = "proposalQuoteUnavailable";
            else if (legs.Any(p => ReadScenarioInteger(p.LimitCents, 40, true) < ask))
                status = "hypotheticalLimitBelowObservedAsk";
            else
            {
                commonBasis = BigInteger.Max(mark, BigInteger.Max(ask, highest));
                var grossUnits = new BigInteger(row.Units.HeldUnits) + row.Units.WorkingBuyLeaves +
                    row.Units.WorkingSellLeaves + quantity;
                gross = grossUnits * row.Member.Multiplier.Value * commonBasis.Value;
                status = "fixtureBasisAvailable";
            }

            hypothetical = hypothetical is { } partial && gross is { } legGross ? partial + legGross : null;
            rows.Add(new(instrument, quote, status, quantity,
                row.Mark.CentsPerUnderlyingUnit?.ToString(CultureInfo.InvariantCulture), ScenarioWire(commonBasis), ScenarioWire(gross)));
        }

        // Do not surface an individual mark/quote estimate as a partial cap comparison.
        var report = new
        {
            SchemaVersion = 1,
            Kind = "syntheticPortfolioScenarioCapReview",
            Basis = "historical fixture revaluation of held plus gross working leaves plus hypothetical buys",
            SyntheticOnly = true,
            ActualAccountVerified = false,
            EntryAuthority = false,
            OrdersGenerated = false,
            BuyingPowerVerified = false,
            opening.Roster.Scope,
            scenario.PriceBasis,
            scenario.NativeMaxQuoteAgeMs,
            scenario.QuoteAge,
            Evidence = new { OpeningPins = openingPins, ScenarioSha256 = scenarioPin, QuoteInventorySha256 = capturePin },
            OpeningHeldPlusGrossWorkingLeavesCents = ScenarioWire(opening.Total?.Combined),
            opening.UnavailableInstruments,
            scenario.AccountCapCents,
            HypotheticalHeldPlusGrossLeavesAndBuysCents = ScenarioWire(hypothetical),
            CounterfactualChangeCents = ScenarioWire(hypothetical - opening.Total?.Combined),
            Comparison = hypothetical is null ? "comparisonUnavailable"
                : hypothetical.Value <= cap ? "withinFixtureCap" : "aboveFixtureCap",
            HypotheticalBuys = scenario.HypotheticalBuys.OrderBy(p => p.Id, StringComparer.Ordinal).ToArray(),
            ProposedSymbols = rows.Select(row => hypothetical is not null ? row : row with
            {
                HypotheticalGrossCents = null,
                CommonBasisCents = null
            }).ToArray()
        };
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static Dictionary<string, ScenarioQuote> ReadScenarioQuotes(PortfolioScenario scenario, ScenarioTapes inventory)
    {
        var quoteMetadata = scenario.ExpectedTapes.ToDictionary(t => t.Instrument, StringComparer.Ordinal);
        var quoteProofs = new Dictionary<string, ScenarioQuote>(StringComparer.Ordinal);
        int consumedBytes = 0;
        foreach (var tape in inventory.Tapes.OrderBy(t => t.Instrument, StringComparer.Ordinal))
        {
            var data = DecodeScenarioTape(tape, quoteMetadata[tape.Instrument], inventory.Scope);
            consumedBytes += data.Length;
            if (consumedBytes > ScenarioMaxAllTapeBytes)
                throw new InvalidDataException("Combined native tape byte ceiling exceeded.");
            quoteProofs.Add(tape.Instrument, ReadScenarioQuote(data, quoteMetadata[tape.Instrument], scenario));
        }
        return quoteProofs;
    }

    private static void ValidateScenario(PortfolioOpening opening, OpeningPins pins, PortfolioScenario scenario,
        ScenarioTapes captures, string capturedPin, bool allowUnpricedRows = false)
    {
        if (scenario is not { SchemaVersion: 1, Kind: "syntheticPortfolioCapScenario", PriceBasis: ScenarioPriceBasis }
            || captures is not { SchemaVersion: 1, Kind: "syntheticPortfolioNativeQuoteTapes", PriceBasis: ScenarioPriceBasis }
            || scenario.Scope != opening.Roster.Scope || captures.Scope != opening.Roster.Scope
            || scenario.OpeningPins != pins || scenario.QuoteInventorySha256 != capturedPin
            || !ValidAge(scenario.QuoteAge) || scenario.NativeMaxQuoteAgeMs is < 1 or > 60_000)
            throw new InvalidDataException("Expected independently paired scenario, opening evidence, and native quote inventory at the same cut.");
        if (scenario.HypotheticalBuys.Length is < 1 or > ScenarioMaxProposals
            || scenario.ExpectedTapes.Length is < 1 or > MaxPortfolioSymbols || captures.Tapes.Length > MaxPortfolioSymbols)
            throw new InvalidDataException("Scenario or tape count exceeds the fixture ceiling.");
        _ = ReadScenarioInteger(scenario.AccountCapCents, 64, false);
        var roster = opening.Roster.Instruments.ToDictionary(i => i.Instrument, StringComparer.Ordinal);
        var existing = opening.Truth.Instruments.SelectMany(i => i.Working ?? []).Select(o => o.Id)
            .Concat(opening.Detail.Instruments.SelectMany(i => i.OrderVersions ?? []).Select(o => o.Id))
            .ToHashSet(StringComparer.Ordinal);
        var ids = new HashSet<string>(StringComparer.Ordinal);
        foreach (var leg in scenario.HypotheticalBuys)
        {
            if (leg is null || !Identifier(leg.Id) || !ids.Add(leg.Id) || existing.Contains(leg.Id)
                || !roster.ContainsKey(leg.Instrument) || leg.Units <= 0)
                throw new InvalidDataException("Invalid, duplicate or order-version-colliding hypothetical ID, symbol or units.");
            if (leg.LimitCents is not null || !allowUnpricedRows)
                _ = ReadScenarioInteger(leg.LimitCents!, 40, true);
        }

        var targets = scenario.HypotheticalBuys.Select(p => p.Instrument).ToHashSet(StringComparer.Ordinal);
        // Compare like-for-like fixture identity namespaces. Two quote tapes may share a quote observer,
        // but a quote observer/receipt label must not alias any opening role, even on a different symbol.
        var openingObservers = opening.Roster.Instruments.Select(i => i.MarkSource)
            .Append(opening.Roster.AccountSource).Append(opening.Roster.DetailSource).ToHashSet(StringComparer.OrdinalIgnoreCase);
        var openingMarkIds = opening.Roster.Instruments.Select(i => i.MarkIdentity).ToHashSet(StringComparer.OrdinalIgnoreCase);
        if (scenario.ExpectedTapes.Any(pr => pr is null || !targets.Contains(pr.Instrument) || !Identifier(pr.Source)
                || openingObservers.Contains(pr.Source) || !Identifier(pr.TapeIdentity) || openingMarkIds.Contains(pr.TapeIdentity)
                || !ScenarioPin(pr.TapeSha256) || pr.PhysicalRows is < 1 or > ScenarioMaxRowsPerTape || pr.FinalSequence <= 0)
            || captures.Tapes.Any(t => t is null)
            || !SameRoster(scenario.ExpectedTapes.Select(pr => pr.Instrument), targets)
            || scenario.ExpectedTapes.Select(pr => pr.TapeIdentity).Distinct(StringComparer.OrdinalIgnoreCase).Count()
                != scenario.ExpectedTapes.Length
            || !SameRoster(captures.Tapes.Select(t => t.Instrument), targets))
            throw new InvalidDataException("Expected exactly one separately assigned native quote tape per proposed symbol.");
    }

    private static bool ScenarioPin(string value) =>
        value.Length == 64 && value.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f');

    private static BigInteger ReadScenarioInteger(string value, int maxLength, bool positive)
    {
        if (value.Length == 0 || value.Length > maxLength || (value[0] == '0' && value.Length != 1)
            || value.Any(c => c is < '0' or > '9') || (positive && value == "0"))
            throw new InvalidDataException("Expected an exact unsigned canonical integer number of cents.");
        return BigInteger.Parse(value, CultureInfo.InvariantCulture);
    }

    private static string? ScenarioWire(BigInteger? value) => value?.ToString(CultureInfo.InvariantCulture);

    private static byte[] DecodeScenarioTape(CapturedTape tape, QuoteExpectation expect, PortfolioScope scope)
    {
        if (tape.Scope != scope || tape.Source != expect.Source || tape.TapeIdentity != expect.TapeIdentity
            || tape.TapeSha256 != expect.TapeSha256 || !tape.CompleteThroughCut || tape.PhysicalRows != expect.PhysicalRows
            || tape.NativeJsonlBase64.Length is < 1 or > ((ScenarioMaxBytesPerTape + 2) / 3) * 4)
            throw new InvalidDataException("Native quote fixture differs from its declared source, finality or digest.");
        var data = Convert.FromBase64String(tape.NativeJsonlBase64);
        if (data.Length is < 1 or > ScenarioMaxBytesPerTape || Convert.ToBase64String(data) != tape.NativeJsonlBase64
            || Digest(data) != expect.TapeSha256)
            throw new InvalidDataException("Expected the exact pinned native quote tape bytes.");
        return data;
    }

    private static ScenarioQuote ReadScenarioQuote(byte[] data, QuoteExpectation expected, PortfolioScenario scenario)
    {
        static ScenarioQuote Unavailable(string reason) => new(reason, null, null, null, null, null, null);
        var text = ScenarioUtf8.GetString(data);
        if (text.Length == 0 || text[^1] != '\n' || text.Contains('\r'))
            throw new InvalidDataException("Native quote tapes require a complete final LF and no CR.");
        string[] lines = text[..^1].Split('\n');
        if (lines.Length != expected.PhysicalRows)
            throw new InvalidDataException("Native quote tape physical row count differs from the declared finality.");
        // Validate exact lexical inputs before native decimal or ISO parsing on every row, even ignored rows.
        var exactValues = new (long Bid, long Ask)[lines.Length];
        for (int i = 0; i < lines.Length; i++)
        {
            if (ScenarioUtf8.GetByteCount(lines[i]) > ScenarioMaxBytesPerLine)
                throw new InvalidDataException("Native quote row byte ceiling exceeded.");
            using var obj = JsonDocument.Parse(lines[i], new JsonDocumentOptions { MaxDepth = 8 });
            var r = obj.RootElement;
            if (r.ValueKind != JsonValueKind.Object || !r.TryGetProperty("bid", out var bid)
                || !r.TryGetProperty("ask", out var ask) || !r.TryGetProperty("receivedAtUtc", out var received)
                || !r.TryGetProperty("eventAtUtc", out var sent) || received.ValueKind != JsonValueKind.String
                || sent.ValueKind != JsonValueKind.String || !PortfolioUtcTimestampConverter.HasExactUtcSyntax(received.GetString())
                || !PortfolioUtcTimestampConverter.HasExactUtcSyntax(sent.GetString()))
                throw new InvalidDataException("Expected exact-cent quote and 100 ns UTC tokens in every native row.");
            exactValues[i] = (ExactScenarioQuoteCents(bid), ExactScenarioQuoteCents(ask));
        }

        bool anyFuture = false;
        QuoteAudit? effective = null;
        QuoteAudit? physical = null;
        foreach (var audit in new QuoteReplayReader(scenario.NativeMaxQuoteAgeMs).Read(lines))
        {
            var q = audit.Quote;
            var (bid, ask) = exactValues[checked((int)audit.Line - 1)];
            if (q.Source != expected.Source || q.Instrument != expected.Instrument
                || q.Bid * 100m != bid || q.Ask * 100m != ask)
                throw new InvalidDataException("Native quote row differs from independently bound source, symbol or exact cents.");
            anyFuture |= q.ReceivedAtUtc > scenario.Scope.CutAtUtc;
            physical = audit;
            if (audit.Result is not (QuoteResult.Duplicate or QuoteResult.OutOfOrder))
                effective = audit;
        }

        if (physical is null || physical.Quote.Sequence != expected.FinalSequence
            || physical.Quote.ReceivedAtUtc != expected.FinalReceiptAtUtc)
            throw new InvalidDataException("Native physical final row differs from independently declared finality.");
        if (anyFuture)
            return Unavailable("physicalReceiptAfterCut");
        if (effective is null)
            return Unavailable("noEffectiveQuote");
        var source = effective.Quote;
        var clock = new CaptureClock(source.EventAtUtc, source.ReceivedAtUtc);
        string native = JsonNamingPolicy.CamelCase.ConvertName(effective.Result.ToString());
        if (!effective.EntryDataReady)
            return new("nativeQuoteNotReady", native, effective.Line, source.Sequence, clock, null, null);
        if (CaptureStatus(clock, scenario.Scope.CutAtUtc, scenario.QuoteAge) is { } problem)
            return new("quote" + problem, native, effective.Line, source.Sequence, clock, null, null);
        var values = exactValues[checked((int)effective.Line - 1)];
        return new("observedReadyFixtureQuote", native, effective.Line, source.Sequence, clock, values.Bid, values.Ask);
    }

    private static long ExactScenarioQuoteCents(JsonElement element)
    {
        if (element.ValueKind != JsonValueKind.Number || !ExactNativePrice.IsMatch(element.GetRawText())
            || !element.TryGetDecimal(out var price) || price * 100m is < long.MinValue or > long.MaxValue)
            throw new InvalidDataException("Expected a bounded native decimal token in whole cents, without exponent.");
        return checked((long)(price * 100m));
    }
}
