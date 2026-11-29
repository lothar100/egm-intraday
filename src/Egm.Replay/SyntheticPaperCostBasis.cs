using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

internal sealed class SyntheticPaperCostBasisRefusal(string message) : IOException(message);

// This accounting is derived from typed simulator fills only, after the
// retained native ledger has matched a complete single replay byte for byte.
internal static class SyntheticPaperCostBasis
{
    private const string Source = "synthetic";
    private const string Instrument = "DEMO";
    private const string CostConvention = "fifoFromFlatPerFilledUnitEachSide";
    private const int InputLimit = 1 << 20;
    private const int LedgerLimit = 8 << 20;
    private const int ReportLimit = 4 << 20;
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 8 };
    private static readonly JsonDocumentOptions QuoteJson = new() { AllowDuplicateProperties = false, MaxDepth = 4 };

    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument,
        string FixtureDateUtc, string AccountingConvention, int MaxQuoteAgeMs, string FeePerUnitEachSide,
        string QuoteSha256, string ScenarioSha256, string LedgerSha256);
    private sealed record Origin(int ActionIndex, long QuoteLine, long Sequence, DateTimeOffset SourceAtUtc,
        DateTimeOffset ReceiptAtUtc, string FillId, string OrderId);
    private sealed record Allocation(int BuyActionIndex, string BuyFillId, int Units, string BuyGross,
        string AttributedBuyFee, string SaleGross, string AttributedSaleFee, string GrossGain, string NetGain);
    private sealed record Flow(Origin Origin, string Side, int Units, string UnitPrice, string Gross,
        string FeePaid, string RealizedGrossDelta, string RealizedNetDelta, Allocation[] Allocations,
        int HeldUnits, string UnmarkedInventoryBasis, string CumulativeRealizedNet, string CumulativeNetCash);
    private sealed record OpenLot(Origin Origin, int OriginalFilledUnits, int RemainingUnits, string UnitBuyPrice,
        string OriginalBuyFeePerUnit, string RemainingGrossCost, string RemainingBuyFee, string UnmarkedBasis);
    private sealed record RawQuote(decimal Bid, decimal Ask, DateTimeOffset SourceAtUtc, DateTimeOffset ReceiptAtUtc);
    private sealed class Lot(Origin origin, int units, BigInteger price)
    {
        internal Origin Origin { get; } = origin;
        internal int OriginalUnits { get; } = units;
        internal int RemainingUnits { get; set; } = units;
        internal BigInteger BuyUnitPrice { get; } = price;
    }

    internal static void Write(string planPath, string planPin, string quotePath, string quotePin,
        string scenarioPath, string scenarioPin, string ledgerPath, string ledgerPin, Stream output)
    {
        var (plan, projection) = Verify(planPath, planPin, quotePath, quotePin, scenarioPath, scenarioPin, ledgerPath, ledgerPin);
        var report = projection.Report(plan, planPin);
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        if (bytes.Length >= ReportLimit)
            throw new SyntheticPaperCostBasisRefusal("cost-basis report exceeds its fixed byte budget");
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    internal sealed record NativeSession(string FixtureDateUtc, string FeePerUnitEachSide, int FillCount,
        BigInteger RealizedNet, BigInteger NetCashMovement, BigInteger UnmarkedBasis, BigInteger FeesPaid,
        int HeldUnits, PaperOrder? WorkingOrder);

    internal static NativeSession VerifyForCampaign(string planPath, string planPin, string quotePath, string quotePin,
        string scenarioPath, string scenarioPin, string ledgerPath, string ledgerPin)
    {
        var (plan, projection) = Verify(planPath, planPin, quotePath, quotePin, scenarioPath, scenarioPin, ledgerPath, ledgerPin);
        return projection.Summarize(plan);
    }

    internal static BigInteger ReadExactFixtureMoney(string value) => PaperMoney.Scaled(Money(value, canonical: true));

    private static (Plan Plan, Projection Projection) Verify(string planPath, string planPin, string quotePath, string quotePin,
        string scenarioPath, string scenarioPin, string ledgerPath, string ledgerPin)
    {
        if (new[] { planPin, quotePin, scenarioPin, ledgerPin }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
            throw new SyntheticPaperCostBasisRefusal("expected independent lowercase SHA-256 pins for all four inputs");
        var planBytes = PinnedSyntheticInput.Read(planPath, 8 << 10, planPin, "cost-basis plan");
        if (JsonSerializer.Deserialize<Plan>(planBytes, Json) is not
            { SchemaVersion: 1, Kind: "syntheticPaperCostBasisPlan", Source: Source, Instrument: Instrument,
                AccountingConvention: CostConvention, MaxQuoteAgeMs: >= 1 and <= 60_000 } plan ||
            plan.QuoteSha256 != quotePin || plan.ScenarioSha256 != scenarioPin || plan.LedgerSha256 != ledgerPin ||
            !DateOnly.TryParseExact(plan.FixtureDateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture,
                DateTimeStyles.None, out var day))
            throw new SyntheticPaperCostBasisRefusal("invalid closed fixture scope, accounting convention or exact input binding");
        var fee = Money(plan.FeePerUnitEachSide, canonical: true);
        if (fee < 0m)
            throw new SyntheticPaperCostBasisRefusal("fixture fee per filled unit must not be negative");

        var quoteBytes = PinnedSyntheticInput.Read(quotePath, InputLimit, quotePin, "synthetic quote tape");
        var scenarioBytes = PinnedSyntheticInput.Read(scenarioPath, InputLimit, scenarioPin, "paper scenario");
        var ledgerBytes = PinnedSyntheticInput.Read(ledgerPath, LedgerLimit, ledgerPin, "paper ledger");
        var scenario = PaperScenario.DecodeCaptured(quoteBytes, scenarioBytes);

        // All raw quote monetary/clock tokens are checked even when no action
        // uses that quote. Then the unchanged native gate handles market faults.
        var rawQuotes = scenario.Quotes.Select(line => CheckQuote(line, day)).ToArray();
        var projection = new Projection(PaperMoney.Scaled(fee));
        using var retained = new MemoryStream(ledgerBytes, 0, ledgerBytes.Length, writable: false, publiclyVisible: true);
        PaperLedgerVerification.ReproduceAndVerify(retained, scenario, plan.MaxQuoteAgeMs, new(plan.MaxQuoteAgeMs),
            sink => new EconomicLedger(sink, projection), audit =>
            {
                var raw = rawQuotes[(int)audit.Line - 1];
                if (audit.Quote.Source != Source || audit.Quote.Instrument != Instrument ||
                    raw.Bid != audit.Quote.Bid || raw.Ask != audit.Quote.Ask ||
                    raw.SourceAtUtc != audit.Quote.EventAtUtc || raw.ReceiptAtUtc != audit.Quote.ReceivedAtUtc)
                    throw new SyntheticPaperCostBasisRefusal("native replay changed an exact fixture quote token or scope");
            });

        return (plan, projection);
    }

    private static RawQuote CheckQuote(string line, DateOnly day)
    {
        if (line.Length is < 1 or > 4096)
            throw new SyntheticPaperCostBasisRefusal("expected a bounded individual quote record");
        using var doc = JsonDocument.Parse(line, QuoteJson);
        var row = doc.RootElement;
        if (row.GetProperty("source").GetString() != Source || row.GetProperty("instrument").GetString() != Instrument)
            throw new SyntheticPaperCostBasisRefusal("quote is outside the exact synthetic source or instrument");
        var source = Utc(row.GetProperty("eventAtUtc"), day);
        var receipt = Utc(row.GetProperty("receivedAtUtc"), day);
        return new(QuoteMoney(row.GetProperty("bid")), QuoteMoney(row.GetProperty("ask")), source, receipt);
    }

    private static DateTimeOffset Utc(JsonElement utc, DateOnly day)
    {
        if (utc.ValueKind == JsonValueKind.String && utc.GetString() is { } text &&
            utc.GetRawText().AsSpan()[1..^1].SequenceEqual(text) &&
            (text.EndsWith('Z') || text.EndsWith("+00:00", StringComparison.Ordinal)))
        {
            int n = text.Length - (text.EndsWith('Z') ? 1 : 6);
            if (n >= 19 && text[10] == 'T' &&
                (n == 19 || n is >= 21 and <= 27 && text[19] == '.' && Digits(text.AsSpan(20, n - 20))) &&
                utc.TryGetDateTimeOffset(out var instant) && DateOnly.FromDateTime(instant.UtcDateTime) == day)
                return instant;
        }
        throw new SyntheticPaperCostBasisRefusal("expected exact authored UTC quote clocks on the fixture date");
    }

    private static decimal QuoteMoney(JsonElement token) => token.ValueKind == JsonValueKind.Number
        ? Money(token.GetRawText(), canonical: false)
        : throw new SyntheticPaperCostBasisRefusal("quote prices must be fixed-point numbers");

    private static bool Digits(ReadOnlySpan<char> value) => !value.ContainsAnyExceptInRange('0', '9');

    private static decimal Money(string value, bool canonical)
    {
        if (value.Length is < 1 or > 60)
            throw new SyntheticPaperCostBasisRefusal("expected bounded exact fixed-point money");
        ReadOnlySpan<char> unsigned = value[0] == '-' ? value.AsSpan(1) : value;
        int dot = unsigned.IndexOf('.');
        var whole = dot < 0 ? unsigned : unsigned[..dot];
        var fraction = dot < 0 ? [] : unsigned[(dot + 1)..];
        if (whole.Length is < 1 or > 29 || whole.Length > 1 && whole[0] == '0' ||
            dot >= 0 && (fraction.Length is < 1 or > 28) || !Digits(whole) || !Digits(fraction) ||
            !decimal.TryParse(value, NumberStyles.AllowLeadingSign | NumberStyles.AllowDecimalPoint,
                CultureInfo.InvariantCulture, out var amount))
            throw new SyntheticPaperCostBasisRefusal("expected bounded exact fixed-point money");
        var raw = canonical || dot < 0 ? value : value.TrimEnd('0').TrimEnd('.');
        // Negative zero supplies no prices. Treat it as the exact native
        // numeric zero only on an input quote, where the gate handles it.
        if (!canonical && raw == "-0")
            raw = "0";
        if (PaperMoney.Format(PaperMoney.Scaled(amount)) != raw)
            throw new SyntheticPaperCostBasisRefusal("money token was not exactly representable without rounding");
        return amount;
    }

    private sealed class Projection(BigInteger unitFee)
    {
        private readonly Queue<Lot> open = new();
        private readonly List<Flow> flows = [];
        private BigInteger buyGross, sellGross, buyPaid, sellPaid, matchedGross, matchedFees, realizedGross, realizedNet;
        private BigInteger remainingBasis;
        private long bought, sold;
        private int held;
        private int? completedActions, completedQuotes;
        private PaperOrder? terminalWorking;

        internal void Action(int index, QuoteAudit audit, string outcome, PaperFill? fill, int position)
        {
            if (fill is null)
            {
                if (position != held)
                    throw new SyntheticPaperCostBasisRefusal("native nonfill action changed held inventory");
                return;
            }
            if (outcome != "accepted" || !audit.EntryDataReady || fill.Price <= 0m || fill.Units <= 0 ||
                fill.Side is not ("buy" or "sell") || fill.Price != (fill.Side == "buy" ? audit.Quote.Ask : audit.Quote.Bid))
                throw new SyntheticPaperCostBasisRefusal("expected a newly accepted native executable-side fill");
            var origin = new Origin(index, audit.Line, audit.Quote.Sequence, audit.Quote.EventAtUtc,
                audit.Quote.ReceivedAtUtc, fill.Id, fill.OrderId);
            BigInteger price = PaperMoney.Scaled(fill.Price), amount = price * fill.Units, fee = unitFee * fill.Units;
            var allocated = new List<Allocation>();
            BigInteger asset = 0, inFee = 0, grossGain = 0, netGain = 0;
            if (fill.Side == "buy")
            {
                held = checked(held + fill.Units);
                bought = checked(bought + fill.Units);
                buyGross += amount;
                buyPaid += fee;
                remainingBasis += amount + fee;
                open.Enqueue(new(origin, fill.Units, price));
            }
            else
            {
                if (fill.Units > held)
                    throw new SyntheticPaperCostBasisRefusal("native sell exceeded the available FIFO lots");
                int units = fill.Units;
                while (units > 0 && open.TryPeek(out var lot))
                {
                    int taken = Math.Min(units, lot.RemainingUnits);
                    var basis = lot.BuyUnitPrice * taken;
                    var received = price * taken;
                    var share = unitFee * taken;
                    var grossItem = received - basis;
                    var netItem = grossItem - share - share;
                    allocated.Add(new(lot.Origin.ActionIndex, lot.Origin.FillId, taken, Amount(basis),
                        Amount(share), Amount(received), Amount(share), Amount(grossItem), Amount(netItem)));
                    asset += basis;
                    inFee += share;
                    grossGain += grossItem;
                    netGain += netItem;
                    units -= taken;
                    lot.RemainingUnits -= taken;
                    if (lot.RemainingUnits == 0)
                        open.Dequeue();
                }
                if (units != 0 || grossGain != amount - asset || netGain != grossGain - inFee - fee)
                    throw new SyntheticPaperCostBasisRefusal("FIFO sale allocation did not conserve units or money");
                held = checked(held - fill.Units);
                sold = checked(sold + fill.Units);
                sellGross += amount;
                sellPaid += fee;
                matchedGross += asset;
                matchedFees += inFee;
                remainingBasis -= asset + inFee;
                realizedGross += grossGain;
                realizedNet += netGain;
            }
            var cash = sellGross - buyGross - buyPaid - sellPaid;
            if (held != position || bought - sold != held || remainingBasis < 0 || cash != realizedNet - remainingBasis)
                throw new SyntheticPaperCostBasisRefusal("native inventory or cash did not reconcile at the fill prefix");
            flows.Add(new(origin, fill.Side, fill.Units, Amount(price), Amount(amount), Amount(fee),
                Amount(grossGain), Amount(netGain), allocated.ToArray(), held, Amount(remainingBasis),
                Amount(realizedNet), Amount(cash)));
        }

        internal void Complete(PaperScenario scenario, int actionCount, int fillCount, int position,
            string? workingOrderId, IEnumerable<PaperOrder> orders)
        {
            if (completedActions is not null || position != held || fillCount != flows.Count)
                throw new SyntheticPaperCostBasisRefusal("native ledger completion did not reconcile");
            completedActions = actionCount;
            completedQuotes = scenario.Quotes.Length;
            if (workingOrderId is not null)
            {
                terminalWorking = orders.Single(order => order.OrderId == workingOrderId);
                if (terminalWorking.Outstanding <= 0 || terminalWorking.Side is not ("buy" or "sell") ||
                    terminalWorking.Side == "sell" && terminalWorking.Outstanding > held)
                    throw new SyntheticPaperCostBasisRefusal("native terminal working order did not reconcile");
            }
        }

        internal NativeSession Summarize(Plan plan)
        {
            _ = CheckedRemainingLots();
            return new(plan.FixtureDateUtc, plan.FeePerUnitEachSide, flows.Count, realizedNet,
                sellGross - buyGross - buyPaid - sellPaid, remainingBasis, buyPaid + sellPaid, held, terminalWorking);
        }

        private List<OpenLot> CheckedRemainingLots()
        {
            long queuedUnits = 0;
            BigInteger queuedGross = 0, queuedFees = 0;
            var remaining = new List<OpenLot>(open.Count);
            foreach (var lot in open)
            {
                var gross = lot.BuyUnitPrice * lot.RemainingUnits;
                var fee = unitFee * lot.RemainingUnits;
                queuedUnits = checked(queuedUnits + lot.RemainingUnits);
                queuedGross += gross;
                queuedFees += fee;
                remaining.Add(new(lot.Origin, lot.OriginalUnits, lot.RemainingUnits, Amount(lot.BuyUnitPrice),
                    Amount(unitFee), Amount(gross), Amount(fee), Amount(gross + fee)));
            }
            if (completedActions is null || queuedUnits != held || queuedGross != buyGross - matchedGross ||
                queuedFees != buyPaid - matchedFees || queuedGross + queuedFees != remainingBasis)
                throw new SyntheticPaperCostBasisRefusal("native completion or remaining basis did not reconcile");
            return remaining;
        }

        internal object Report(Plan plan, string planPin)
        {
            var remaining = CheckedRemainingLots();
            bool unresolved = held != 0 || terminalWorking is not null;
            return new
            {
                schemaVersion = 1, kind = "syntheticPaperFillCostBasis",
                source = Source, instrument = Instrument, plan.FixtureDateUtc,
                quoteWindow = "authoredUtcDateOnly", accountingConvention = CostConvention, units = "fictionalQuoteUnits",
                plan.FeePerUnitEachSide, plan.MaxQuoteAgeMs,
                provenance = new { PlanSha256 = planPin, plan.QuoteSha256, plan.ScenarioSha256, plan.LedgerSha256,
                    QuoteRecords = completedQuotes, ActionRecords = completedActions },
                totals = new { BoughtUnits = bought, SoldUnits = sold, FillCount = flows.Count,
                    GrossPurchaseCost = Amount(buyGross), GrossSaleProceeds = Amount(sellGross),
                    BuyFeesPaid = Amount(buyPaid), SaleFeesPaid = Amount(sellPaid), TotalFeesPaid = Amount(buyPaid + sellPaid),
                    MatchedBuyGross = Amount(matchedGross), MatchedBuyFees = Amount(matchedFees),
                    RealizedGross = Amount(realizedGross), RealizedNet = Amount(realizedNet),
                    GrossCashMovement = Amount(sellGross - buyGross),
                    NetCashMovement = Amount(sellGross - buyGross - buyPaid - sellPaid), UnmarkedBasis = Amount(remainingBasis) },
                ending = new { HeldUnits = held, WorkingOrder = terminalWorking, UnresolvedExposure = unresolved,
                    FullSessionNet = unresolved ? null : Amount(realizedNet) },
                fills = flows, openLots = remaining,
                syntheticOnly = true, exactReplayVerified = true, marksCalculated = false, accountEquityCalculated = false,
                returnsCalculated = false, tradingAuthority = false
            };
        }
    }

    private static string Amount(BigInteger scaled) => PaperMoney.Format(scaled);

    private sealed class EconomicLedger(TextWriter sink, Projection projection) : PaperLedger(sink)
    {
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            base.Action(index, action, audit, outcome, reason, originalIndex, fill, order, workingOrder, position);
            projection.Action(index, audit, outcome, fill, position);
        }

        public override void Complete(PaperScenario scenario, int maxQuoteAgeMs, int actionCount, int fillCount,
            int position, string? workingOrderId, IEnumerable<PaperOrder> orders)
        {
            base.Complete(scenario, maxQuoteAgeMs, actionCount, fillCount, position, workingOrderId, orders);
            projection.Complete(scenario, actionCount, fillCount, position, workingOrderId, orders);
        }
    }
}
