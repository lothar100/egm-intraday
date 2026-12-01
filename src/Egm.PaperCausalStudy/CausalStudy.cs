using System.Globalization;
using System.Text.Json;
using Egm.Replay;

namespace Egm.PaperCausalStudy;

internal static partial class CausalStudy
{
    private sealed record PrefixQuote(long ReceiptOffsetTicks, bool Ready, int BidCents, int AskCents);
    private sealed record Legal(bool Wait, bool EnterOne, bool ReduceOne);
    private sealed record PolicyObservation(int SchemaVersion, string Kind, string Decision, long CutTicks,
        PrefixQuote[] Prefix, int HeldUnits, int WorkingBuyLeaves, int WorkingSellLeaves, Legal Legal);
    private sealed record DecisionRow(string Decision, string Observation, string ObservationSha256,
        string Proposal, string Disposition, string? NativeApplyEdge);
    private sealed record FillOfferRow(long Line, string OrderId, string Result);
    private sealed record NativeEdge(int Index, long Line, string Type, string Id, string OrderId,
        string BoundOwner, string Side, int CommandUnits, string Outcome, int FillUnits, int? FillCents,
        int OrderOriginal, int OrderFilled, int OrderCanceled, int OrderLeaves, string Lifecycle, int HeldAfter,
        string? WorkingOrderAfter);
    private sealed record NativeAction(int SchemaVersion, string Kind, int Index, long Line, QuoteResult QuoteResult,
        string Type, string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason,
        int? OriginalIndex, PaperFill? Fill, PaperOrder? Order, int Position);
    private sealed record NativeComplete(int SchemaVersion, string Kind, int Index, string QuoteSha256,
        int MaxQuoteAgeMs, int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId,
        PaperOrder[] Orders);

    // This script is prepledged separately. Its entire received input is the
    // exact observation bytes; it cannot ask the harness for a suffix or ledger.
    private sealed class PledgedPolicy(string d1, string d2)
    {
        internal string Choose(byte[] observation)
        {
            using var local = JsonDocument.Parse(observation, Wire);
            return local.RootElement.GetProperty("decision").GetString() switch
            {
                "D1" => d1,
                "D2" => d2,
                _ => throw Refuse()
            };
        }
    }

    private sealed class NativeBook(Prepared input, Action beforeApply)
    {
        private readonly StringWriter writer = new(CultureInfo.InvariantCulture);
        private PaperOrderProcessor? processor;
        private PaperOrderProcessor Processor => processor ??= new PaperOrderProcessor(new PaperLedger(writer), Unit);
        private readonly Dictionary<string, PaperOrder> orders = new(StringComparer.Ordinal);
        private int applied, cursor, principal, fees, fills;
        private DateTimeOffset? buySubmittedAt, sellSubmittedAt;
        private bool actionComplete;
        internal List<NativeEdge> Edges { get; } = [];
        internal int OwnedHeld { get; private set; }
        internal PaperOrder? Working { get; private set; }
        internal int BuyLeaves => Working is { Side: "buy" } order ? order.Outstanding : 0;
        internal int SellLeaves => Working is { Side: "sell" } order ? order.Outstanding : 0;
        internal DateTimeOffset? SubmittedAt(string side) => side == "buy" ? buySubmittedAt : sellSubmittedAt;

        private T Next<T>() where T : class
        {
            string stream = writer.ToString(), tail = stream[cursor..];
            Need(tail.Length > 1 && tail[^1] == '\n' && tail.IndexOf('\n') == tail.Length - 1);
            cursor = stream.Length;
            return JsonSerializer.Deserialize<T>(tail, Json) ?? throw Refuse();
        }

        internal NativeAction Apply(QuoteRow row, string type, string side, string? probeReason = null)
        {
            Need(!actionComplete);
            var binding = input.Contract.Bindings;
            (string Id, string OrderId, string BoundOwner) action = (type, side) switch
            {
                ("submit", "buy") => (binding.BuySubmitId, binding.BuyOrderId, binding.BuyOwner),
                ("fill", "buy") => (binding.BuyFillId, binding.BuyOrderId, binding.BuyOwner),
                ("submit", "sell") => (binding.SellSubmitId, binding.SellOrderId, binding.SellOwner),
                ("fill", "sell") => (binding.SellFillId, binding.SellOrderId, binding.SellOwner),
                _ => throw Refuse()
            };
            Need(action.BoundOwner == Owner && binding.Quantity == Unit &&
                side == (side == "buy" ? binding.BuySide : binding.SellSide) && row.Audit.EntryDataReady);
            if (type == "fill")
                Need(Working is { Outstanding: Unit } order && order.OrderId == action.OrderId && order.Side == side);

            var native = new PaperAction(row.Line, type, action.Id, action.OrderId, type == "submit" ? side : null, Unit);
            beforeApply(); // test observer on the real production edge, before the only native Apply site
            var actual = Processor.Apply(native, ++applied, row.Audit);
            var receipt = Next<NativeAction>();
            Need(receipt is { SchemaVersion: 1, Kind: "action", OriginalIndex: null } &&
                receipt.Index == applied && receipt.Line == row.Line && receipt.QuoteResult == row.Audit.Result &&
                receipt.Type == type && receipt.Id == native.Id && receipt.OrderId == native.OrderId &&
                receipt.Side == native.Side && receipt.Units == Unit && actual.Index == applied && actual.Action == native &&
                actual.Audit == row.Audit && receipt.Outcome == actual.Outcome && receipt.Reason == actual.Reason);
            if (probeReason is not null)
            {
                Need(receipt.Outcome == "rejected" && receipt.Reason == probeReason && !actual.Filled &&
                    receipt.Fill is null && receipt.Order is null);
                CheckState(receipt, actual);
                return receipt;
            }
            Need(receipt.Outcome == "accepted" && receipt.Reason is null);
            if (type == "submit")
            {
                Need(receipt.Fill is null && !actual.Filled && Working is null && !orders.ContainsKey(action.OrderId));
                if (side == "buy") buySubmittedAt = row.Receipt;
                else sellSubmittedAt = row.Receipt;
            }
            else
            {
                int fillCents = side == "buy" ? row.Ask : row.Bid;
                Need(actual.Filled && receipt.Fill is { } filling && filling.Id == action.Id &&
                    filling.OrderId == action.OrderId && filling.Side == side && filling.Units == Unit &&
                    Cents(filling.Price) == fillCents);
                // Outcome ownership/cash is recognized only from this decoded native fill.
                OwnedHeld = checked(OwnedHeld + (side == "buy" ? Unit : -Unit));
                principal = checked(principal + (side == "buy" ? -fillCents : fillCents) * Unit);
                fees = checked(fees + input.Contract.FeesPerActualFilledUnitCents * Unit);
                fills++;
            }

            var expectedOrder = new PaperOrder(action.OrderId, side, Unit, type == "fill" ? Unit : 0, 0,
                type == "submit" ? Unit : 0, type == "submit" ? "open" : "filled", false);
            Need(receipt.Order == expectedOrder);
            orders[action.OrderId] = expectedOrder;
            Working = expectedOrder.Outstanding > 0 ? expectedOrder : null;
            CheckState(receipt, actual);
            Edges.Add(new(applied, row.Line, type, action.Id, action.OrderId, action.BoundOwner, side, Unit,
                receipt.Outcome, receipt.Fill?.Units ?? 0, receipt.Fill is { } fill ? Cents(fill.Price) : null,
                expectedOrder.Original, expectedOrder.Filled, expectedOrder.Canceled, expectedOrder.Outstanding,
                expectedOrder.Lifecycle, OwnedHeld, Working?.OrderId));
            return receipt;
        }

        private void CheckState(NativeAction receipt, EvaluatedPaperAction actual)
        {
            var state = Processor.ReadControlState();
            Need(OwnedHeld is >= 0 and <= Unit && state is { EntryControl: PaperEntryControl.Open } &&
                state.HeldUnits == OwnedHeld && state.WorkingOrder == Working && receipt.Position == OwnedHeld &&
                actual.HeldAfter == OwnedHeld && actual.ReservedBuyAfter == BuyLeaves);
        }

        internal object Finish(int completedQuoteCount, bool measured)
        {
            Need(!actionComplete && completedQuoteCount == input.Rows.Length);
            actionComplete = true;
            Processor.Complete(new PaperScenario(input.Plan.QuoteSha256, input.Quotes, []), Age, applied);
            var terminal = Next<NativeComplete>();
            Need(terminal is { SchemaVersion: 1, Kind: "complete", MaxQuoteAgeMs: Age } &&
                terminal.Index == applied + 1 && terminal.QuoteSha256 == input.Plan.QuoteSha256 &&
                terminal.QuoteCount == input.Rows.Length && terminal.ActionCount == applied &&
                terminal.FillCount == fills && terminal.Position == OwnedHeld && terminal.WorkingOrderId == Working?.OrderId &&
                terminal.Orders.SequenceEqual(orders.Values.OrderBy(x => x.OrderId, StringComparer.Ordinal)));
            Need(!measured || applied == Edges.Count);
            return new
            {
                quoteCount = terminal.QuoteCount, nativeCompleteIndex = terminal.Index, applies = applied,
                actualFillCount = fills, ownedHeld = OwnedHeld, workingOrder = Working?.OrderId,
                buyLeaves = BuyLeaves, sellLeaves = SellLeaves, bookedPrincipalMovementCents = principal,
                modeledPaidFeesCents = fees, completeResolvedNetCents =
                    OwnedHeld == 0 && Working is null ? checked(principal - fees) : (int?)null
            };
        }
        internal string NativeWire => actionComplete ? writer.ToString() : throw Refuse();
    }

    private static string OfferOutcome(QuoteRow row, DateTimeOffset acceptedAt, DateTimeOffset deadline,
        int limit, bool buy)
    {
        if (!row.Audit.EntryDataReady) return "quoteNotReady";
        if (row.SourceTime <= acceptedAt || row.Receipt <= acceptedAt) return "notStrictlySubsequent";
        if (row.Receipt > deadline) return "afterDeadline";
        if (buy ? row.Ask > limit : row.Bid < limit) return "outsideLimit";
        return "filled";
    }

    private static object Run(string[] args, Action beforeApply, bool guard = false)
    {
        var input = Prepare(args); // validates full physical LF/EOF even if role pins were coherently rebound
        if (guard) return DisposableGuards(input, beforeApply);
        var book = new NativeBook(input, beforeApply);
        var prefix = new List<PrefixQuote>(7);
        var decisions = new List<DecisionRow>(2);
        var offers = new List<FillOfferRow>(4);
        var policy = new PledgedPolicy(input.Proposed.Proposals[0].Action, input.Proposed.Proposals[1].Action);
        var buyDeadline = Clock(input.Contract.Entry.DeadlineAtUtc);
        var sellDeadline = Clock(input.Contract.Reduce.DeadlineAtUtc);
        foreach (var row in input.Rows)
        {
            long relative = (row.Receipt - Origin).Ticks;
            prefix.Add(new(relative, row.Audit.EntryDataReady, row.Bid, row.Ask));
            if (row.Line is 2 or 4)
            {
                bool entry = row.Line == 2;
                string phase = entry ? "D1" : "D2";
                var legal = new Legal(true,
                    entry && row.Audit.EntryDataReady && book.OwnedHeld == 0 && book.Working is null,
                    !entry && row.Audit.EntryDataReady && book.OwnedHeld == Unit && book.Working is null);
                byte[] payload = JsonSerializer.SerializeToUtf8Bytes(new PolicyObservation(1,
                    "causalSyntheticPolicyObservation", phase, relative, prefix.ToArray(),
                    book.OwnedHeld, book.BuyLeaves, book.SellLeaves, legal), Json);
                string proposal = policy.Choose(payload);
                string disposition;
                string? edge = null;
                if (proposal == "wait" && legal.Wait) disposition = "wait";
                else if (proposal == "enterOne" && legal.EnterOne)
                {
                    edge = book.Apply(row, "submit", "buy").Id;
                    disposition = "admitted";
                }
                else if (proposal == "reduceOne" && legal.ReduceOne)
                {
                    edge = book.Apply(row, "submit", "sell").Id;
                    disposition = "admitted";
                }
                else if (phase == "D2" && proposal == "reduceOne" && book.OwnedHeld == 0)
                    disposition = book.BuyLeaves > 0 ? "workingEntryStillOpen" : "noOwnedUnit";
                else throw Refuse();
                decisions.Add(new(phase, System.Text.Encoding.ASCII.GetString(payload),
                    PinnedSyntheticInput.Hash(payload), proposal, disposition, edge));
                continue; // a decision never fills on its own quote row
            }
            if (book.Working is not { } working) continue;
            bool buy = working.Side == "buy";
            if (buy ? input.Offers.EntryBuyFillOfferLine != row.Line :
                !input.Offers.ReduceSellFillOfferLines.Contains((int)row.Line)) continue;
            string result = OfferOutcome(row, book.SubmittedAt(working.Side) ?? throw Refuse(),
                buy ? buyDeadline : sellDeadline, buy ? input.Contract.Entry.AskLimitCents :
                input.Contract.Reduce.BidLimitCents, buy);
            if (result == "filled") book.Apply(row, "fill", working.Side);
            offers.Add(new(row.Line, working.OrderId, result));
        }
        object terminal = book.Finish(prefix.Count, measured: true);
        return new
        {
            schemaVersion = 1, kind = "causalSyntheticStudy", syntheticOnly = true,
            performanceClaim = false, sourceDomain = Domain, run = input.Plan.Run, planSha256 = input.PlanSha256,
            quoteSha256 = input.Plan.QuoteSha256, decisionContractSha256 = input.Plan.DecisionContractSha256,
            proposalSha256 = input.Plan.ProposalSha256, executionSha256 = input.Plan.ExecutionSha256,
            decisions, fillOffers = offers, nativeApplyEdges = book.Edges, terminal, nativeWire = book.NativeWire
        };
    }

    private static object DisposableGuards(Prepared input, Action beforeApply)
    {
        Need(input.PlanSha256 == Plans[2]);
        var outputs = new List<object>(3);
        foreach (var kind in new[] { "flat", "unfilled", "filled" })
        {
            var book = new NativeBook(input, beforeApply);
            if (kind != "flat") book.Apply(input.Rows[1], "submit", "buy");
            if (kind == "filled") book.Apply(input.Rows[2], "fill", "buy");
            int setup = book.Edges.Count;
            string? reason = kind == "flat" ? "insufficientPosition" : kind == "unfilled" ? "workingOrderExists" : null;
            var probe = book.Apply(input.Rows[3], "submit", "sell", reason);
            _ = book.Finish(input.Rows.Length, measured: false);
            outputs.Add(new
            {
                disposableBook = kind, setupActualNativeApplies = setup, nativeProbeLine = probe.Line,
                nativeProbeType = "submit-sell", nativeOutcome = probe.Outcome, nativeReason = probe.Reason,
                heldAfter = book.OwnedHeld, workingAfter = book.Working?.OrderId, nativeWire = book.NativeWire
            });
        }
        return new { schemaVersion = 1, kind = "disposableCausalNativeGuards", syntheticOnly = true, examples = outputs };
    }

    private static int Main(string[] args)
    {
        try
        {
            Need(args.Length == 11 && args[0] is "replay" or "native-guard" && Plans.Contains(args[10], StringComparer.Ordinal));
            object finished = Run(args[1..], static () => { }, args[0] == "native-guard");
            Console.WriteLine(JsonSerializer.Serialize(finished, Json));
            return 0;
        }
        catch (Exception e) when (e is InvalidDataException || e is IOException or JsonException or ArgumentException or
            InvalidOperationException or KeyNotFoundException or OverflowException)
        {
            Console.Error.WriteLine("Invalid sealed causal study evidence.");
            return 1;
        }
    }
}
