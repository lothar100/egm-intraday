using Egm.Snapshot;

namespace Egm.Replay;

internal sealed record DrainBoundary(int AfterActions, Action<string, PaperOrder?, int> Started);

internal enum PaperEntryControl { Open, Paused, Draining }
internal sealed record PaperControlState(PaperEntryControl EntryControl, int HeldUnits, PaperOrder? WorkingOrder);

internal readonly record struct EvaluatedPaperAction(int Index, PaperAction Action, QuoteAudit Audit,
    string Outcome, string? Reason, PaperUnitCapEvaluation? UnitCap, int HeldAfter, int ReservedBuyAfter, bool Filled);

internal sealed partial class PaperOrderProcessor(PaperLedger ledger, int? maxPotentialUnits = null)
{
    private readonly Dictionary<(bool Operator, string Id), (PaperAction Action, int Index)> seen = new();
    private readonly Dictionary<string, PaperOrder> orders = new(StringComparer.Ordinal);
    private string? workingOrderId;
    private int position;
    private int fillCount;
    private PaperEntryControl entryControl;
    private PaperOrder? WorkingOrder => workingOrderId is null ? null : orders[workingOrderId];

    public void Run(PaperScenario scenario, QuoteReplayReader reader, int maxQuoteAgeMs, DrainBoundary? drain = null,
        Action<QuoteAudit>? observe = null)
    {
        foreach (var _ in Steps(scenario, reader, maxQuoteAgeMs, drain, observe)) { }
    }

    // False: one action fully applied. True: the entire quote/scenario run validated and completed.
    internal IEnumerable<bool> Steps(PaperScenario scenario, QuoteReplayReader reader, int maxQuoteAgeMs,
        DrainBoundary? drain = null, Action<QuoteAudit>? observe = null)
    {
        foreach (var action in Walk(scenario, reader, maxQuoteAgeMs, drain, observe))
            yield return action is null;
    }

    // Null is the one terminal marker, reached only after the complete replay is validated.
    internal IEnumerable<EvaluatedPaperAction?> Walk(PaperScenario scenario, QuoteReplayReader reader, int maxQuoteAgeMs,
        DrainBoundary? drain = null, Action<QuoteAudit>? observe = null)
    {
        int processed = 0;
        if (drain is not null && (drain.AfterActions < 0 || drain.AfterActions > scenario.Actions.Length))
            throw new InvalidDataException("drainBoundary: expected a cut between zero and the scenario action count.");
        if (drain?.AfterActions == 0) StartDrain(drain);
        foreach (var audit in reader.Read(scenario.Quotes))
        {
            observe?.Invoke(audit);
            while (processed < scenario.Actions.Length && scenario.Actions[processed].Line == audit.Line)
            {
                var result = Apply(scenario.Actions[processed], processed + 1, audit);
                processed++;
                if (drain?.AfterActions == processed) StartDrain(drain);
                yield return result;
            }
        }
        if (processed != scenario.Actions.Length)
        {
            var missing = scenario.Actions[processed];
            throw new InvalidDataException($"Action {missing.Id} refers to anchor {missing.Line} past EOF.");
        }
        Complete(scenario, maxQuoteAgeMs, processed);
        yield return null;
    }

    private void StartDrain(DrainBoundary drain)
    {
        var disposition = ApplyEntryControl(PaperEntryControl.Draining);
        drain.Started(disposition, WorkingOrder, position);
    }

    internal PaperControlState ReadControlState() => new(entryControl, position, WorkingOrder);

    // Both stop modes close the entry gate before any change to the working order.
    // Only Drain requests cancellation; Pause does not alter either side's order.
    internal string ApplyEntryControl(PaperEntryControl next)
    {
        if (entryControl != PaperEntryControl.Open || next is not (PaperEntryControl.Paused or PaperEntryControl.Draining))
            throw new InvalidOperationException("Expected a one-way paper entry stop.");
        entryControl = next;
        if (next == PaperEntryControl.Paused) return "workingOrderUnchanged";
        var working = WorkingOrder;
        var disposition = working switch
        {
            null => "noWorkingOrder",
            { Side: "sell" } => "workingSellUntouched",
            { CancelPending: true } => "buyCancelAlreadyPending",
            _ => "buyCancelRequested"
        };
        if (working is { Side: "buy", CancelPending: false })
            orders[working.OrderId] = WithCancelRequested(working);
        return disposition;
    }

    private static PaperOrder WithCancelRequested(PaperOrder order) => order with { CancelPending = true };

    internal void Complete(PaperScenario scenario, int maxQuoteAgeMs, int processed) =>
        ledger.Complete(scenario, maxQuoteAgeMs, processed, fillCount, position, workingOrderId, orders.Values);

    internal EvaluatedPaperAction Apply(PaperAction action, int index, QuoteAudit audit)
    {
        // Capture only this action's observation, never data stored on the processor or ledger.
        EvaluatedPaperAction Result(string outcome, string? reason, PaperUnitCapEvaluation? cap = null,
            bool filled = false) => new(index, action, audit, outcome, reason, cap, position,
                WorkingOrder is { Side: "buy" } working ? working.Outstanding : 0, filled);

        orders.TryGetValue(action.OrderId, out var order);
        var key = (action.Operator, action.Id);
        if (seen.TryGetValue(key, out var original))
        {
            bool duplicate = action.SamePayload(original.Action);
            ledger.Action(index, action, audit, duplicate ? "duplicate" : "conflict",
                duplicate ? "duplicateId" : "conflictingId", original.Index, null, order, WorkingOrder, position);
            if (!duplicate)
                throw new InvalidDataException($"conflictingId: {action.Id} at action {index}.");
            return Result("duplicate", "duplicateId");
        }

        var rejection = RejectReason(action, order, audit.EntryDataReady, out var unitCap);
        if (rejection is not null)
        {
            seen.Add(key, (action, index));
            ledger.Action(index, action, audit, "rejected", rejection, null, null, order, WorkingOrder, position);
            return Result("rejected", rejection, unitCap);
        }

        var nextPosition = position;
        PaperFill? fill = null;
        switch (action.Type)
        {
            case "submit":
                int originalUnits = action.Units!.Value;
                order = new PaperOrder(action.OrderId, action.Side!, originalUnits, 0, 0, originalUnits, "open", false);
                break;
            case "fill":
                int units = action.Units!.Value;
                int remaining = order!.Outstanding - units;
                long signedUnits = order.Side == "buy" ? units : -(long)units;
                nextPosition = checked((int)(position + signedUnits));
                fill = new PaperFill(action.Id, action.OrderId, order.Side, units,
                    order.Side == "buy" ? audit.Quote.Ask : audit.Quote.Bid);
                order = order with
                {
                    Filled = checked(order.Filled + units), Outstanding = remaining,
                    Lifecycle = remaining == 0 ? "filled" : "partial",
                    CancelPending = remaining != 0 && order.CancelPending
                };
                break;
            case "requestCancel":
                order = WithCancelRequested(order!);
                break;
            case "confirmCancel":
                order = order! with { Canceled = order.Outstanding, Outstanding = 0, Lifecycle = "canceled", CancelPending = false };
                break;
            default:
                throw new InvalidDataException("Unexpected paper action.");
        }

        if (nextPosition < 0 || (long)order.Filled + order.Canceled + order.Outstanding != order.Original)
            throw new InvalidDataException("Paper quantity invariant failed.");
        orders[action.OrderId] = order;
        position = nextPosition;
        workingOrderId = order.Outstanding == 0 ? null : order.OrderId;
        if (fill is not null)
            fillCount++;
        seen.Add(key, (action, index));
        ledger.Action(index, action, audit, "accepted", null, null, fill, order, WorkingOrder, position);
        return Result("accepted", null, unitCap, fill is not null);
    }

    private string? RejectReason(PaperAction action, PaperOrder? order, bool ready, out PaperUnitCapEvaluation? unitCap)
    {
        unitCap = null;
        if (action.Type == "submit")
        {
            if (order is not null) return "orderIdUsed";
            if (entryControl != PaperEntryControl.Open && action.Side == "buy")
                return entryControl == PaperEntryControl.Paused ? "entriesPaused" : "entriesDraining";
            if (workingOrderId is not null) return "workingOrderExists";
            if (!ready) return "quoteNotReady";
            if (action.Side == "sell" && action.Units > position) return "insufficientPosition";
            if (action.Side == "buy" && (long)position + action.Units > int.MaxValue) return "positionCapacity";
            // A prior working order already failed admission above. Its contingent buy units are zero here.
            if (action.Side == "buy" && maxPotentialUnits is int cap)
            {
                bool blocked = (long)position + action.Units > cap; // The original cap predicate, evaluated once.
                unitCap = new(position, 0, cap, !blocked);
                if (blocked) return "potentialUnitCap";
            }
            return null;
        }
        if (order is null) return "unknownOrder";
        if (order.Outstanding == 0) return "terminalOrder";
        return action.Type switch
        {
            "fill" when !ready => "quoteNotReady",
            "fill" when action.Units > order.Outstanding => "overfill",
            "fill" when order.Side == "sell" && action.Units > position => "insufficientPosition",
            "requestCancel" when order.CancelPending => "alreadyPending",
            "confirmCancel" when !order.CancelPending => "cancelNotPending",
            _ => null
        };
    }
}
