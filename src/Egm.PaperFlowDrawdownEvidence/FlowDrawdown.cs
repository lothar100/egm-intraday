using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.PaperFlowDrawdownEvidence;

internal static class FlowDrawdown
{
    private const string Source = "synthetic", Instrument = "DEMO", FlowSource = "authoredSyntheticTransfers";
    private const string Basis = "openingPlusGrossPaperCashAndCurrentNativeBidLessNetTransfers";
    private const int CountLimit = 128, PlanLimit = 4096, QuoteLimit = 128 << 10, ScenarioLimit = 64 << 10, FlowLimit = 64 << 10;
    private static readonly UTF8Encoding Utf8 = new(false, true);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };

    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        string Basis, int MaxQuoteAgeMs, int MaxPotentialUnits, string OpeningFixtureCash,
        string QuoteSha256, string ScenarioSha256, string FlowsSha256);
    private sealed record Schedule(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        string QuoteSha256, Flow[] Flows);
    private sealed record Flow(string Id, string Kind, string Amount, int PhysicalLine, long Sequence, string ReceivedAtUtc);
    private sealed record Transfer(string Id, string Kind, BigInteger SignedAmount);
    private sealed record Anchor(long PhysicalLine, string Phase, int? NativeActionIndex);
    private sealed record QuoteCut(long Sequence, DateTimeOffset SourceAtUtc, DateTimeOffset ReceivedAtUtc,
        QuoteResult Result, string? CurrentReadyBid);
    private sealed record Book(int HeldUnits, int ContingentBuyUnits, PaperOrder? Working);
    private sealed record Fill(string Id, string OrderId, string Side, int Units, string Price);
    private sealed record Point(Anchor Anchor, QuoteCut? Quote, string MarkStatus, Book Book, Fill? Fill,
        string? TransferIdAppliedAtCut, string BookedGrossFillCash, string NetExternalFixtureTransfers,
        string? RawFixtureLevel, string? FlowNeutralLevel, string ObservedHighWater, Anchor ObservedHighWaterAt,
        string? DropFromObservedHighWater);
    private sealed record Maximum(string Amount, Anchor Peak, Anchor Trough);

    internal static void Write(string[] args, Stream output)
    {
        var pins = new[] { args[2], args[4], args[6], args[8] };
        Require(pins.Distinct(StringComparer.Ordinal).Count() == 4);
        WriteCaptured(
            PinnedSyntheticInput.Read(args[1], PlanLimit, pins[0], "drawdown plan"),
            PinnedSyntheticInput.Read(args[3], QuoteLimit, pins[1], "drawdown quotes"),
            PinnedSyntheticInput.Read(args[5], ScenarioLimit, pins[2], "drawdown scenario"),
            PinnedSyntheticInput.Read(args[7], FlowLimit, pins[3], "drawdown flows"),
            pins, output, null);
    }

    // Test-only observation of the actual native walk, not the prior structural preflight.
    internal static void WriteCaptured(byte[] planBytes, byte[] quoteBytes, byte[] scenarioBytes, byte[] flowBytes,
        string[] pins, Stream output, Action<string, long>? step)
    {
        Require(pins.Length == 4 && pins.Distinct(StringComparer.Ordinal).Count() == 4 &&
            pins.All(PinnedSyntheticInput.IsPin));
        CheckBytes(planBytes, PlanLimit, pins[0]); CheckBytes(quoteBytes, QuoteLimit, pins[1]);
        CheckBytes(scenarioBytes, ScenarioLimit, pins[2]); CheckBytes(flowBytes, FlowLimit, pins[3]);

        var plan = JsonSerializer.Deserialize<Plan>(planBytes, Json);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticPaperFlowDrawdownPlan", Source: Source, Instrument: Instrument,
            Basis: Basis, MaxQuoteAgeMs: >= 1 and <= 60_000, MaxPotentialUnits: > 0 } ||
            plan.QuoteSha256 != pins[1] || plan.ScenarioSha256 != pins[2] || plan.FlowsSha256 != pins[3] ||
            !DateOnly.TryParseExact(plan.FixtureDateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day))
            throw Refuse();
        var opening = PositiveMoney(plan.OpeningFixtureCash);
        var schedule = JsonSerializer.Deserialize<Schedule>(flowBytes, Json);
        if (schedule is not { SchemaVersion: 1, Kind: "syntheticPaperFixtureTransfers", Source: FlowSource,
            Instrument: Instrument, Flows.Length: <= CountLimit } ||
            schedule.FixtureDateUtc != plan.FixtureDateUtc || schedule.QuoteSha256 != pins[1])
            throw Refuse();

        _ = Utf8.GetCharCount(quoteBytes);
        var scenario = PaperScenario.DecodeCaptured(quoteBytes, scenarioBytes);
        Require(scenario.Quotes.Length is > 0 and <= CountLimit && scenario.Actions.Length <= CountLimit &&
            scenario.Quotes.All(row => row.Length is > 0 and <= 4096));

        // Parse the complete physical tape and bind each flow to its own ordinal,
        // sequence and exact native receipt. This is not the observation fold.
        var preflight = new QuoteReplayReader(plan.MaxQuoteAgeMs).Read(scenario.Quotes).ToArray();
        foreach (var audit in preflight)
        {
            var q = audit.Quote;
            Require(q.Source == Source && q.Instrument == Instrument &&
                DateOnly.FromDateTime(q.EventAtUtc.UtcDateTime) == day &&
                DateOnly.FromDateTime(q.ReceivedAtUtc.UtcDateTime) == day);
        }
        var actionIds = new Dictionary<(bool, string), PaperAction>();
        foreach (var action in scenario.Actions)
        {
            Require(action.Line <= scenario.Quotes.Length);
            var key = (action.Operator, action.Id);
            if (!actionIds.TryAdd(key, action))
                Require(action.SamePayload(actionIds[key]));
        }

        var transfers = new Dictionary<long, Transfer>();
        var flowIds = new HashSet<string>(StringComparer.Ordinal);
        int previousLine = 0;
        foreach (var flow in schedule.Flows)
        {
            Require(flow is not null);
            Require(flow!.PhysicalLine > previousLine && flow.PhysicalLine <= preflight.Length &&
                flow.Kind is "contribution" or "withdrawal" && Identifier(flow.Id) && flowIds.Add(flow.Id));
            var q = preflight[flow.PhysicalLine - 1].Quote;
            Require(q.Sequence == flow.Sequence && flow.ReceivedAtUtc == q.ReceivedAtUtc.UtcDateTime.ToString(
                "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'", CultureInfo.InvariantCulture));
            var signed = PositiveMoney(flow.Amount);
            if (flow.Kind == "withdrawal") signed = -signed;
            transfers.Add(flow.PhysicalLine, new(flow.Id, flow.Kind, signed));
            previousLine = flow.PhysicalLine;
        }

        using var legacy = new StringWriter(CultureInfo.InvariantCulture);
        var ledger = new ObservedLedger(legacy);
        var processor = new PaperOrderProcessor(ledger, plan.MaxPotentialUnits);
        var points = new List<Point>(1 + scenario.Quotes.Length + scenario.Actions.Length);
        BigInteger booked = 0, netTransfers = 0, peak = opening, worstDrop = 0;
        var peakAt = new Anchor(0, "openingFlatBeforeQuotes", null);
        var worstPeak = peakAt;
        var troughAt = peakAt;
        int missing = 0;
        QuoteCut? quote = null;
        BigInteger? bid = null;

        Book ReadBook()
        {
            var s = processor.ReadControlState();
            return new(s.HeldUnits, s.WorkingOrder is { Side: "buy" } w ? w.Outstanding : 0, s.WorkingOrder);
        }

        void Observe(Anchor anchor, Book book, Fill? fill = null, Transfer? transfer = null)
        {
            BigInteger? tradingValue = book.HeldUnits == 0 ? booked : booked + book.HeldUnits * bid;
            BigInteger? raw = tradingValue + opening + netTransfers;
            BigInteger? normalized = raw - netTransfers;
            BigInteger? drop = null;
            if (normalized is { } level)
            {
                if (level > peak)
                {
                    peak = level;
                    peakAt = anchor;
                }
                drop = peak - level;
                if (drop > worstDrop)
                {
                    worstDrop = drop.Value;
                    worstPeak = peakAt;
                    troughAt = anchor;
                }
            }
            else
            {
                missing++;
            }

            points.Add(new(anchor, quote, book.HeldUnits == 0 ? "knownFlatCash" :
                bid is null ? "unknownHeldWithoutCurrentReadyBid" : "markedAtCurrentNativeReadyBid",
                book, fill, transfer?.Id, PaperMoney.Format(booked), PaperMoney.Format(netTransfers),
                Fmt(raw), Fmt(normalized), PaperMoney.Format(peak), peakAt, Fmt(drop)));
        }

        Observe(peakAt, ReadBook());
        int consumedActions = 0, consumedFlows = 0, actualFills = 0;
        long physicalLine = 0;
        bool completed = false;
        foreach (var next in processor.Walk(scenario, new QuoteReplayReader(plan.MaxQuoteAgeMs), plan.MaxQuoteAgeMs,
            observe: audit =>
            {
                physicalLine = audit.Line;
                step?.Invoke("nativeQuote", physicalLine);
                bid = audit.EntryDataReady ? PaperMoney.Scaled(audit.Quote.Bid) : null;
                quote = new(audit.Quote.Sequence, audit.Quote.EventAtUtc, audit.Quote.ReceivedAtUtc,
                    audit.Result, Fmt(bid));
                if (transfers.TryGetValue(physicalLine, out var transfer))
                {
                    netTransfers += transfer.SignedAmount;
                    consumedFlows++;
                }
                Observe(new(physicalLine, "beforeNativeActions", null), ReadBook(), transfer: transfer);
            }))
        {
            if (next is not { } action)
            {
                step?.Invoke("nativeComplete", physicalLine);
                completed = true;
                break;
            }

            step?.Invoke("nativeAction", action.Index);
            var fill = ledger.Take(action.Index);
            consumedActions++;
            Require(action.Audit.Line == physicalLine && action.Filled == (fill is not null));
            if (fill is null) continue;

            Require(action.Audit.EntryDataReady && fill.Units > 0 && fill.Price > 0 && fill.Side is "buy" or "sell");
            var amount = PaperMoney.Scaled(fill.Price) * fill.Units;
            booked += fill.Side == "buy" ? -amount : amount;
            actualFills++;
            var state = ReadBook();
            Require(state.HeldUnits == action.HeldAfter && state.ContingentBuyUnits == action.ReservedBuyAfter);
            Observe(new(physicalLine, "afterNativeFill", action.Index), state,
                new(fill.Id, fill.OrderId, fill.Side, fill.Units, PaperMoney.Format(PaperMoney.Scaled(fill.Price))));
        }
        Require(completed && physicalLine == scenario.Quotes.Length && consumedActions == scenario.Actions.Length &&
            consumedFlows == transfers.Count);

        var maximum = new Maximum(PaperMoney.Format(worstDrop), worstPeak, troughAt);
        var report = new
        {
            schemaVersion = 1, kind = "syntheticPaperFlowNeutralObservedDrawdown", source = Source, instrument = Instrument,
            plan.FixtureDateUtc, basis = Basis, monetaryUnit = "syntheticFixtureUnit", modeledFillFees = "0",
            plan.MaxQuoteAgeMs, plan.MaxPotentialUnits, plan.OpeningFixtureCash,
            inputPins = new { planSha256 = pins[0], quoteSha256 = pins[1], scenarioSha256 = pins[2], flowsSha256 = pins[3] },
            fixtureTransfers = transfers.OrderBy(kv => kv.Key).Select(kv => new { physicalLine = kv.Key, kv.Value.Id, kv.Value.Kind,
                signedAmount = PaperMoney.Format(kv.Value.SignedAmount) }).ToArray(),
            native = new { completed, physicalQuoteCount = physicalLine, consumedActions, actualFills,
                ledgerSha256 = PinnedSyntheticInput.Hash(Utf8.GetBytes(legacy.ToString())), endingBook = ReadBook() },
            openingAndMarkedCuts = points,
            observedHighWater = PaperMoney.Format(peak), observedHighWaterAt = peakAt,
            currentMarkedCut = points[^1].Anchor,
            currentFlowNeutralLevel = points[^1].FlowNeutralLevel,
            currentDropFromObservedHighWater = points[^1].DropFromObservedHighWater,
            observedMaximumDrop = maximum,
            allDeclaredCutsKnown = missing == 0, unknownHeldCuts = missing,
            maximumDropAtCompleteDeclaredCuts = missing == 0 ? maximum : null,
            continuousCoverageClaimed = false, capitalPolicyApplied = false, tradingAuthority = false
        };
        var data = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        Require(data.Length < (1 << 20));
        output.Write(data);
        output.WriteByte((byte)'\n');
    }

    private sealed class ObservedLedger(StringWriter output) : PaperLedger(output)
    {
        private int index;
        private PaperFill? latest;
        public override void Action(int current, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            base.Action(current, action, audit, outcome, reason, originalIndex, fill, order, workingOrder, position);
            index = current;
            latest = fill;
        }

        internal PaperFill? Take(int expected)
        {
            Require(index == expected);
            var fill = latest;
            index = 0;
            latest = null;
            return fill;
        }
    }

    private static string? Fmt(BigInteger? value) => value is { } v ? PaperMoney.Format(v) : null;

    // Nonzero canonical unsigned base-10 fixture amounts, including whole
    // amounts beyond Decimal, with the same 10^-28 grid as native fill prices.
    private static BigInteger PositiveMoney(string text)
    {
        var components = text.Split('.');
        Require(components.Length is 1 or 2 && components[0].Length is >= 1 and <= 40 &&
            (components[0].Length == 1 || components[0][0] != '0') && components[0].All(char.IsAsciiDigit) &&
            (components.Length == 1 || components[1].Length is >= 1 and <= 28 &&
                components[1][^1] != '0' && components[1].All(char.IsAsciiDigit)));
        var fraction = components.Length == 2 ? components[1] : "";
        var scaled = BigInteger.Parse(components[0] + fraction.PadRight(28, '0'), NumberStyles.None, CultureInfo.InvariantCulture);
        Require(scaled.Sign > 0);
        return scaled;
    }

    private static bool Identifier(string id) => id.Length is >= 1 and <= 64 &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c is '.' or '_' or '-');

    private static void CheckBytes(byte[] bytes, int limit, string pin) =>
        Require(bytes.Length > 0 && bytes.Length <= limit && PinnedSyntheticInput.Hash(bytes) == pin);

    private static void Require(bool condition)
    {
        if (!condition) throw Refuse();
    }

    private static InvalidDataException Refuse() => new("Expected fully bound synthetic drawdown fixture inputs.");
}
