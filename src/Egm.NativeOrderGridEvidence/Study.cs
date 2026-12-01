using System.Globalization;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.NativeOrderGridEvidence;

internal static partial class Study
{
    private sealed record NativeAction(int SchemaVersion, string Kind, int Index, long Line, QuoteResult QuoteResult,
        string Type, string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason,
        int? OriginalIndex, PaperFill? Fill, PaperOrder? Order, int Position);
    private sealed record NativeFinish(int SchemaVersion, string Kind, int Index, string QuoteSha256,
        int MaxQuoteAgeMs, int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId,
        PaperOrder[] Orders);
    private sealed record Edge(int Index, int PhysicalCut, string Operation, string ActionId, string OrderId,
        int? CommandUnits, int FillUnits, int? FillCents, int OrderOriginal, int OrderFilled, int OrderCanceled,
        int OrderLeaves, string Lifecycle, bool CancelPending, int HeldAfter, string? WorkingAfter,
        long EventOffsetTicks, long ReceiptOffsetTicks, long? AcceptedSubmitReceiptOffsetTicks);
    private sealed record Working(string Id, int Leaves, bool CancelPending);
    private sealed record Terms(Scope Scope, string ContractVersion, string IntentId, OrderVersion OrderVersion,
        int LimitCents, long AcceptingReceipt);
    private sealed record Boundary(string Intent, bool ValidLimitTick, bool ValidQuantityStep, int SubmittedQuantity,
        int RequestedLimitCents, int ExactSubmittedOrderValueCents, bool MinOk, int NativePotentialRoomBefore,
        bool NativeCapOk, int CashCapCents, bool CashCapOk, int AskCents, int AskValuedQuantityCents, bool AskBelowOrAtLimit);
    private sealed record Retry(int OriginalCut, string OriginalIntent, bool PriceChange, bool CapReevaluated, bool NativeApplied);
    private sealed record Flow(int Cut, string NativeQuote, int AskCents, string QuoteRawLfSha256,
        long EventOffsetTicks, long ReceiptOffsetTicks, long? ActualAcceptingSubmitReceiptTicks,
        string Observation, string Decision, string? ActualNative, int HeldAfter, Working? Working,
        int? AcceptedLimitCents, int ChargedLeavesCents, int ReleasedLeavesCents, Boundary? Boundary, Retry? Retry);
    private sealed record BookOutcome(string Role, int QuoteCount, int NativeCompleteIndex, int NativeApplyCount,
        int ActualFillCount, int Held, string? Working, int ExecutableBuyLeaves, PaperOrder[] Orders);

    private sealed class Book
    {
        private readonly Scope scope;
        private readonly Action<string, string> onApply;
        private readonly PaperOrderProcessor processor;
        private readonly StringWriter stream = new(CultureInfo.InvariantCulture);
        private readonly Dictionary<string, PaperOrder> orders = new(StringComparer.Ordinal);
        private readonly Dictionary<OrderVersion, Terms> admitted = new();
        private int held, applied, filled, cursor;
        private PaperOrder? active;
        private bool completed;
        internal List<Edge> Ledger { get; } = [];
        internal int Held => held;
        internal Working? Work => active is null ? null : new(active.OrderId, active.Outstanding, active.CancelPending);
        internal int UnitsAtRisk => checked(held + (active?.Outstanding ?? 0));
        internal Terms? Accepted { get; private set; }
        internal int Charge => active is null ? 0 : checked(active.Outstanding * (Accepted ?? throw Refuse()).LimitCents);
        internal Scope Scope => scope;
        internal string NativeWire => completed ? stream.ToString() : throw Refuse();

        internal Book(Scope scope, Action<string, string> onApply)
        {
            this.scope = scope;
            this.onApply = onApply;
            processor = new(new PaperLedger(stream), NativeCap);
            CheckState();
        }

        private void CheckState()
        {
            var now = processor.ReadControlState();
            Need(now.EntryControl == PaperEntryControl.Open && now.HeldUnits == held &&
                now.WorkingOrder == active && held >= 0 && UnitsAtRisk <= NativeCap &&
                (active is null || active.Side == "buy"));
        }

        private T Next<T>() where T : class
        {
            var all = stream.ToString();
            var rest = all[cursor..];
            Need(rest.Length > 1 && rest[^1] == '\n' && rest.IndexOf('\n') == rest.Length - 1);
            cursor = all.Length;
            return Parse<T>(rest);
        }

        internal Edge Submit(int ordinal, QuoteCut quote, Proposal p)
        {
            Need(p.Scope == scope && p.ContractVersion == VersionId && p.Side == "buy" &&
                quote.Audit.EntryDataReady && SyntheticBuyGrid.AskPermitted(quote.Ask, p.LimitCents) &&
                active is null && Accepted is null && !admitted.ContainsKey(p.OrderVersion));
            // Native paper Apply gets units and quote. Limit is *not* a native input.
            var edge = Apply(ordinal, quote, new PaperAction(ordinal, "submit", p.NativeId, p.OrderVersion.Id, p.Side, p.Quantity), null);
            Need(edge.OrderLeaves == p.Quantity && edge.FillUnits == 0 && Work?.Id == p.OrderVersion.Id);
            var terms = new Terms(p.Scope, p.ContractVersion, p.IntentId, p.OrderVersion, p.LimitCents, quote.ReceiptTick);
            admitted.Add(p.OrderVersion, terms);
            Accepted = terms;
            return edge;
        }

        internal Terms CurrentFor(int ordinal, QuoteCut quote, Follow follow)
        {
            Need(follow.Scope == scope && quote.Audit.EntryDataReady && quote.Audit.Line == ordinal &&
                active is not null && active.OrderId == follow.OrderVersion.Id);
            var terms = admitted[follow.OrderVersion];
            Need(Accepted == terms && terms.Scope == follow.Scope && terms.ContractVersion == follow.ContractVersion &&
                terms.IntentId == follow.OriginIntentId && quote.EventTick > terms.AcceptingReceipt &&
                quote.ReceiptTick > terms.AcceptingReceipt);
            if (follow is Offer f)
                Need(f.Side == "buy" && f.Units > 0 && f.Units <= active!.Outstanding &&
                    f.QuotePhysicalLine == ordinal && f.QuoteRawLfSha256 == quote.Pin);
            else if (follow is Cancel c)
                Need(active!.CancelPending == (c.Type == "confirmCancel"));
            else throw Refuse();
            return terms;
        }

        internal Edge FollowAction(int ordinal, QuoteCut quote, Follow follow)
        {
            var terms = CurrentFor(ordinal, quote, follow);
            PaperAction cmd;
            if (follow is Offer f)
            {
                Need(SyntheticBuyGrid.AskPermitted(quote.Ask, terms.LimitCents));   // Unchanged native primitive itself has no effective limit.
                cmd = new PaperAction(ordinal, "fill", f.NativeId, f.OrderVersion.Id, null, f.Units);
            }
            else if (follow is Cancel cancel)
                cmd = new PaperAction(ordinal, cancel.Type, cancel.NativeId, cancel.OrderVersion.Id, null, null);
            else throw Refuse();
            var edge = Apply(ordinal, quote, cmd, terms.AcceptingReceipt);
            if (Work is null) Accepted = null;
            return edge;
        }

        private Edge Apply(int ordinal, QuoteCut quote, PaperAction p, long? admittedReceipt)
        {
            Need(!completed && quote.Audit.Line == ordinal && quote.Audit.EntryDataReady);
            onApply(scope.Role, p.Id); // authentic, sole call site immediately before native mutation
            var actual = processor.Apply(p, ++applied, quote.Audit);
            var row = Next<NativeAction>();
            Need(row is {SchemaVersion: 1, Kind: "action", Outcome: "accepted", Reason: null, OriginalIndex: null} &&
                row.Index == applied && row.Line == ordinal && row.QuoteResult == quote.Audit.Result &&
                row.Type == p.Type && row.Id == p.Id && row.OrderId == p.OrderId && row.Side == p.Side && row.Units == p.Units &&
                actual.Index == applied && actual.Action == p && actual.Audit == quote.Audit &&
                actual.Outcome == row.Outcome && actual.Reason == row.Reason);
            PaperOrder expected;
            int? price = null;
            if (p.Type == "submit")
            {
                var initial = p.Units!.Value;
                expected = new(p.OrderId, "buy", initial, 0, 0, initial, "open", false);
                Need(active is null && !orders.ContainsKey(p.OrderId));
            }
            else
            {
                var before = active ?? throw Refuse();
                Need(before.OrderId == p.OrderId);
                if (p.Type == "fill")
                {
                    int quantity = p.Units!.Value, remaining = checked(before.Outstanding - quantity);
                    var receipt = row.Fill ?? throw Refuse();
                    Need(receipt.Id == p.Id && receipt.OrderId == p.OrderId && receipt.Side == "buy" &&
                        receipt.Units == quantity && (price = Cents(receipt.Price)) == quote.Ask && remaining >= 0);
                    expected = before with { Filled = checked(before.Filled + quantity), Outstanding = remaining,
                        Lifecycle = remaining > 0 ? "partial" : "filled", CancelPending = remaining > 0 && before.CancelPending };
                    held = checked(held + quantity);
                    filled++;
                }
                else if (p.Type == "requestCancel")
                    expected = before with { CancelPending = true };
                else if (p.Type == "confirmCancel")
                    expected = before with { Canceled = before.Outstanding, Outstanding = 0, Lifecycle = "canceled", CancelPending = false };
                else throw Refuse();
            }
            Need(row.Order == expected && expected.Original == checked(expected.Filled + expected.Canceled + expected.Outstanding) &&
                actual.Filled == (p.Type == "fill") && (p.Type == "fill" || row.Fill is null));
            active = expected.Outstanding == 0 ? null : expected;
            orders[p.OrderId] = expected;
            Need(row.Position == held && actual.HeldAfter == held && actual.ReservedBuyAfter == (active?.Outstanding ?? 0));
            CheckState();
            var edge = new Edge(applied, ordinal, p.Type, p.Id, p.OrderId, p.Units, row.Fill?.Units ?? 0, price,
                expected.Original, expected.Filled, expected.Canceled, expected.Outstanding, expected.Lifecycle,
                expected.CancelPending, held, active?.OrderId, quote.EventTick, quote.ReceiptTick, admittedReceipt);
            Ledger.Add(edge);
            return edge;
        }

        internal BookOutcome Finish(string[] quotes, string pin, int cutCount)
        {
            Need(!completed && cutCount == quotes.Length);
            processor.Complete(new PaperScenario(pin, quotes, []), Age, applied);
            var proof = Next<NativeFinish>();
            Need(proof is { SchemaVersion: 1, Kind: "complete" } && proof.Index == applied + 1 &&
                proof.QuoteSha256 == pin && proof.MaxQuoteAgeMs == Age &&
                proof.QuoteCount == cutCount && proof.ActionCount == applied && proof.FillCount == filled &&
                proof.Position == held && proof.WorkingOrderId == active?.OrderId &&
                proof.Orders.SequenceEqual(orders.Values.OrderBy(o => o.OrderId, StringComparer.Ordinal)));
            completed = true;
            return new(scope.Role, cutCount, proof.Index, applied, filled, proof.Position, proof.WorkingOrderId, Work?.Leaves ?? 0, proof.Orders);
        }
    }




    private static Boundary Measure(Proposal p, QuoteCut q, int inUse, Contract c)
    {
        var terms = new SyntheticBuyGrid(c.OrderTickCents, c.OrderQuantityStep, c.MinimumOrderValueCents,
            c.MaximumNativePotentialUnits, c.FixedOpeningOrderCashCeilingCents, c.Multiplier);
        var measured = terms.Measure(p.Quantity, p.LimitCents, q.Ask, inUse);
        return new(p.IntentId, measured.ValidLimitTick, measured.ValidQuantityStep, p.Quantity, p.LimitCents,
            measured.Nominal, measured.MinOk, measured.Open, measured.NativeCapOk, c.FixedOpeningOrderCashCeilingCents,
            measured.CashCapOk, q.Ask, measured.AskValued, measured.AskBelowOrAtLimit);
    }

    private static object Run(string[] args, Action<string, string> beforeApply)
    {
        var input = Prepare(args);
        var book = new Book(input.Policy.Scope, beforeApply);
        var history = new Dictionary<string, (Proposal Original, int Cut, string Decision)>(StringComparer.Ordinal);
        var trace = new List<Flow>(Count);
        foreach (var cut in input.Cuts)
        {
            int previousHeld = book.Held, previousCharge = book.Charge;
            var old = book.Work;
            var q = cut.Quote;
            string obs = "none", outcome = "noAction";
            string? native = null;
            int? limit = null;
            long? originalReceipt = null;
            int released = 0;
            Boundary? check = null;
            Retry? retry = null;
            if (cut.Observation is Proposal p)
            {
                obs = "buy";
                check = Measure(p, q, book.UnitsAtRisk, input.Policy);
                outcome = !check.ValidLimitTick ? "offPriceTick" :
                    !check.ValidQuantityStep ? "offQuantityStep" :
                    !check.MinOk ? "belowMinimumOrderValue" :
                    !check.NativeCapOk ? "nativeUnitCap" :
                    !check.CashCapOk ? "openingCeiling" :
                    !check.AskBelowOrAtLimit ? "askOverSubmittedLimit" : "admittedSyntheticBuy";
                history.Add(p.IntentId, (p, cut.Index, outcome));
                if (outcome == "admittedSyntheticBuy")
                {
                    Need(old is null);
                    var edge = book.Submit(cut.Index, q, p);
                    var accepted = book.Accepted ?? throw Refuse();
                    Need(accepted.OrderVersion == p.OrderVersion && accepted.LimitCents == p.LimitCents &&
                        book.Charge == check.ExactSubmittedOrderValueCents && book.Held == previousHeld);
                    native = edge.ActionId;
                    limit = accepted.LimitCents;
                }
            }
            else if (cut.Observation is Replay r)
            {
                var seen = history[r.Proposal.IntentId];
                Need(seen.Original == r.Proposal && seen.Cut == r.OriginalPhysicalCut);
                obs = "exactReplay";
                outcome = "replayed:" + seen.Decision;
                retry = new(seen.Cut, seen.Original.IntentId, false, false, false);
            }
            else if (cut.Observation is Follow f)
            {
                var terms = book.CurrentFor(cut.Index, q, f);
                originalReceipt = terms.AcceptingReceipt;
                limit = terms.LimitCents;
                obs = f is Offer ? "observedFill" : f is Cancel c ? c.Type : throw Refuse();
                if (f is Offer && !SyntheticBuyGrid.AskPermitted(q.Ask, terms.LimitCents))
                    outcome = "aboveAcceptedLimit";
                else
                {
                    var edge = book.FollowAction(cut.Index, q, f);
                    native = edge.ActionId;
                    if (edge.Operation == "fill")
                    {
                        Need(edge.FillUnits > 0 && book.Held == checked(previousHeld + edge.FillUnits) &&
                            book.Charge == checked(previousCharge - terms.LimitCents * edge.FillUnits));
                        outcome = "actualNativeFill";
                    }
                    else if (edge.Operation == "requestCancel")
                    {
                        Need(edge.CancelPending && edge.OrderLeaves == old?.Leaves && book.Charge == previousCharge &&
                            book.Held == previousHeld);
                        outcome = "actualCancelPending";
                    }
                    else if (edge.Operation == "confirmCancel")
                    {
                        Need(edge is { Lifecycle: "canceled", OrderLeaves: 0, CancelPending: false } &&
                            edge.OrderCanceled > 0 && edge.OrderCanceled == old?.Leaves && book.Work is null &&
                            book.Held == previousHeld && book.Charge == 0);
                        released = checked(edge.OrderCanceled * terms.LimitCents);
                        Need(released == previousCharge);
                        outcome = "actualCancelConfirmed";
                    }
                    else throw Refuse();
                }
            }
            if (native is null) Need(book.Held == previousHeld && book.Charge == previousCharge && book.Work == old);
            trace.Add(new(cut.Index, "ready", q.Ask, q.Pin, q.EventTick, q.ReceiptTick, originalReceipt, obs,
                outcome, native, book.Held, book.Work, limit, book.Charge, released, check, retry));
        }
        var terminal = book.Finish(input.QuoteLines, input.Plan.QuotesSha256, trace.Count);
        Need(terminal.NativeApplyCount == trace.Count(f => f.ActualNative is not null));
        return new
        {
            schemaVersion = 1, kind = "syntheticNativeInstrumentOrderGrid", phase = input.Plan.Run, syntheticOnly = true,
            tradeOrAccountAuthority = false, nativeLimitParameterExists = false, planSha256 = input.PlanPin,
            input.Plan.ContractSha256, input.Plan.OpeningSha256, input.Plan.QuotesSha256, input.Plan.ActionsSha256,
            scope = book.Scope, cuts = trace, ledger = book.Ledger, nativeWire = book.NativeWire,
            terminal, nominalChargedLeavesCents = book.Charge
        };
    }

    private static int Main(string[] args)
    {
        try
        {
            Need(args.Length == 11 && args[0] == "rehearse" && args[10] == EnrolledPlan);
            var report = Run(args[1..], static (_, _) => { });
            Console.WriteLine(JsonSerializer.Serialize(report, Json));
            return 0;
        }
        catch (Exception e) when (e is InvalidDataException or IOException or JsonException or ArgumentException or
            InvalidOperationException or KeyNotFoundException or OverflowException)
        {
            Console.Error.WriteLine("Invalid sealed synthetic native instrument order-grid evidence.");
            return 1;
        }
    }
}
