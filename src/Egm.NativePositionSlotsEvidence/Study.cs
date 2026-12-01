using System.Globalization;
using System.Text.Json;
using Egm.Replay;

namespace Egm.NativePositionSlotsEvidence;

internal static partial class Study
{
    private sealed record NativeAction(int SchemaVersion, string Kind, int Index, long Line, QuoteResult QuoteResult,
        string Type, string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason,
        int? OriginalIndex, PaperFill? Fill, PaperOrder? Order, int Position);
    private sealed record NativeFinish(int SchemaVersion, string Kind, int Index, string QuoteSha256,
        int MaxQuoteAgeMs, int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId,
        PaperOrder[] Orders);
    private sealed record Edge(int Index, int PhysicalCut, string Operation, string ActionId, string OrderId,
        string BoundOwner, string OrderSide, int? CommandUnits, int FillUnits, int? FillCents, int OrderOriginal,
        int OrderFilled, int OrderCanceled, int OrderLeaves, string Lifecycle, bool CancelPending,
        int HeldAfter, string? WorkingAfter);
    private sealed record Working(string Id, int Leaves, bool CancelPending);
    private sealed record Frontier(BookScope Scope, string QuoteRawLfSha256, string Valuation,
        long EventOffsetTicks, long ReceiptOffsetTicks, bool StrictFreshAfterActualRelease);
    private sealed record Holding(BookScope Scope, int Held, Working? Working, bool Occupied);
    private sealed record Cap(int? WholeBeforeCents, int? WholeRoomBeforeCents, int? WholeProposedCents,
        int? WholeSlackAfterProposalCents, int? WholeAfterCents);
    private sealed record Flow(int Cut, Frontier[] Frontiers, Holding[] HoldingsAfter, string[] SymbolsBefore,
        int SlotsBefore, int SlotRoomBefore, int? DeltaSlotsForProposal, int? SlotsProposed, int? SlotSlackAfterProposal,
        Cap Money, string Disposition, string? ActualRoleNativeId, string[] SymbolsAfter, int SlotsAfter,
        int ReleasedSlotCount, int ActualReleasedReserveCents, long? LastActualSlotReleaseReceiptOffsetTicks);
    private sealed record BookOutcome(string Role, int QuoteCount, int NativeCompleteIndex, int NativeApplyCount,
        int ActualFillCount, int Held, string? Working, int ExecutableBuyLeaves, bool Occupied, PaperOrder[] Orders);
    private sealed record CapturedTerminal(BookScope Scope, NativeAction Wire);
    private sealed record WrongTerminal(int ObservationCut, BookScope Source, long RealSourcePhysicalCut,
        int RealSourceNativeIndex, string RealSourceActionId, string RealSourceLocalOrderId, int RealSourceCanceled,
        int RealSourceHeld, BookScope Target, string ClaimedTargetActionId, string ClaimedTargetLocalOrderId,
        int ClaimedCanceledUnits, int TargetActuallyStillPendingLeaves, string ActionAfterCheck, int SlotDelta);

    private sealed class Book
    {
        private readonly BookScope scope;
        private readonly Action<string, string> onApply;
        private readonly PaperOrderProcessor processor;
        private readonly StringWriter stream = new(CultureInfo.InvariantCulture);
        private readonly Dictionary<string, PaperOrder> orders = new(StringComparer.Ordinal);
        private readonly Dictionary<string, (long Receipt, int Limit)> admitted = new(StringComparer.Ordinal);
        private int held, applied, filled, cursor;
        private PaperOrder? active;
        private bool completed;
        internal List<Edge> Ledger { get; } = [];
        internal int Held => held;
        internal Working? Work => active is null ? null : new(active.OrderId, active.Outstanding, active.CancelPending);
        internal int UnitsAtRisk => checked(held + (active?.Outstanding ?? 0));
        internal bool Occupied => UnitsAtRisk != 0;
        internal BookScope Scope => scope;
        internal string NativeWire => completed ? stream.ToString() : throw Refuse();

        internal Book(BookScope scope, Action<string, string> onApply)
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

        internal string Submit(int ordinal, QuoteCut quote, Proposal p)
        {
            Need(p.Scope == scope && quote.Valuation == "ready" && quote.Ask <= p.LimitCents &&
                active is null && !admitted.ContainsKey(p.OrderId));
            var result = Apply(ordinal, quote, new PaperAction(ordinal, "submit", p.NativeId, p.OrderId, "buy", p.Quantity));
            admitted.Add(p.OrderId, (quote.ReceiptTick, p.LimitCents));
            return result.Id;
        }

        internal string Fill(int ordinal, QuoteCut quote, Offer f)
        {
            Need(f.Scope == scope && quote.Valuation == "ready" && f.OriginQuotePhysicalLine == ordinal &&
                f.OriginRawQuoteSha256 == quote.Pin && admitted.ContainsKey(f.OrderId));
            var terms = admitted[f.OrderId];
            Need(quote.EventTick > terms.Receipt && quote.ReceiptTick > terms.Receipt && quote.Ask <= terms.Limit &&
                active is not null && active.OrderId == f.OrderId && f.Units <= active.Outstanding);
            return Apply(ordinal, quote, new PaperAction(ordinal, "fill", f.FillId, f.OrderId, null, f.Units)).Id;
        }

        internal NativeAction Cancel(int ordinal, QuoteCut quote, Cancel c)
        {
            Need(c.Scope == scope && quote.Valuation == "ready" && active is not null &&
                active.OrderId == c.OrderId && active.Outstanding > 0 &&
                active.CancelPending == (c.Type == "confirmCancel"));
            return Apply(ordinal, quote, new PaperAction(ordinal, c.Type, c.NativeId, c.OrderId, null, null));
        }

        private NativeAction Apply(int ordinal, QuoteCut quote, PaperAction p)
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
            Ledger.Add(new(applied, ordinal, p.Type, p.Id, p.OrderId, scope.Owner, "buy", p.Units,
                row.Fill?.Units ?? 0, price, expected.Original, expected.Filled, expected.Canceled,
                expected.Outstanding, expected.Lifecycle, expected.CancelPending, held, active?.OrderId));
            return row;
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
            return new(scope.Role, cutCount, proof.Index, applied, filled, proof.Position, proof.WorkingOrderId, Work?.Leaves ?? 0, Occupied, proof.Orders);
        }
    }


    private static object Run(string[] args, Action<string, string> beforeApply)
    {
        // All roles, wire rows and their EOF boundaries are checked before a native book can be called.
        var input = Prepare(args);
        Book[] books = Scopes.Select(scope => new Book(scope, beforeApply)).ToArray();
        int Whole() => checked(books.Sum(x => x.UnitsAtRisk) * Basis);
        string[] Occupied() => books.Where(x => x.Occupied).Select(x => x.Scope.Role).ToArray();
        var decisions = new Dictionary<(int, string), (Proposal Value, string Prior)>();
        var receipts = new Dictionary<(BookScope, string, int), CapturedTerminal>();
        long? releasedAt = null;
        WrongTerminal? wrong = null;
        var flows = new List<Flow>(Count);
        foreach (var cut in input.Cuts)
        {
            var qs = cut.Quotes;
            bool canValue = qs.All(x => x.Valuation == "ready");
            string[] activeBefore = Occupied();
            int slotsBefore = activeBefore.Length;
            int? moneyBefore = canValue ? Whole() : null, moneyProposed = null;
            int? delta = null, proposals = null;
            int releasedCents = 0, releasedSlots = 0;
            string disposition = "noAction";
            string? nativeId = null;
            if (cut.Observation is Observation op)
            {
                int index = RoleIndex(op.Scope);
                var book = books[index];
                var q = qs[index];
                if (op is Proposal p)
                {
                    var key = (index, p.AttemptId);
                    if (decisions.TryGetValue(key, out var original))
                    {
                        Need(original.Value == p);
                        disposition = "replayed:" + original.Prior;
                    }
                    else
                    {
                        if (!canValue)
                            disposition = "quoteFrontierUnavailable";
                        else
                        {
                            delta = book.Occupied ? 0 : 1;
                            proposals = checked(slotsBefore + delta);
                            moneyProposed = checked(moneyBefore + p.Quantity * Basis);
                            disposition = !qs.All(x => x.FreshAfter(releasedAt)) ? "postReleaseQuoteNotStrictlyFresh" :
                                moneyProposed > TotalCap ? "wholeFixtureCap" : proposals > SlotCap ? "positionSlotCap" : "admittedBuy";
                        }
                        // An exact attempt is consumed even if the first decision withholds it.
                        decisions.Add(key, (p, disposition));
                        if (disposition == "admittedBuy")
                            nativeId = book.Submit(cut.Index, q, p);
                    }
                }
                else if (op is Offer offer)
                {
                    // A genuine accepted order and its later independently bound Ask are required.
                    nativeId = book.Fill(cut.Index, q, offer);
                    disposition = "actualNativeFill";
                }
                else if (op is Cancel cancel)
                {
                    Need(canValue && book.Work is { Leaves: > 0 });
                    int oldLeaves = book.Work!.Leaves, oldHeld = book.Held;
                    var actual = book.Cancel(cut.Index, q, cancel);
                    nativeId = actual.Id;
                    Need(oldHeld == book.Held);
                    if (cancel.Type == "confirmCancel")
                    {
                        var end = actual.Order ?? throw Refuse();
                        Need(end is { Lifecycle: "canceled", Outstanding: 0, CancelPending: false } &&
                            end.Canceled == oldLeaves && book.Work is null);
                        receipts.Add((book.Scope, actual.Id, cut.Index), new(book.Scope, actual));
                        releasedCents = checked(end.Canceled * Basis);
                        releasedSlots = checked(slotsBefore - Occupied().Length);
                        Need(releasedSlots == (oldHeld == 0 ? 1 : 0) && checked(moneyBefore - Whole()) == releasedCents);
                        if (releasedSlots == 1) releasedAt = q.ReceiptTick;
                        disposition = "actualCancelConfirmed";
                    }
                    else
                    {
                        Need(book.Work is { CancelPending: true } open && open.Leaves == oldLeaves &&
                            Whole() == moneyBefore && Occupied().Length == slotsBefore);
                        disposition = "actualCancelPending";
                    }
                }
                else if (op is TerminalClaim claim)
                {
                    var reference = claim.ReferencesPriorNativeReceipt;
                    Need(wrong is null);
                    var captured = receipts[(reference.Scope, reference.NativeConfirmId, reference.PhysicalCut)];
                    var actual = captured.Wire;
                    var target = book.Work ?? throw Refuse();
                    Need(captured.Scope == reference.Scope && captured.Scope != book.Scope &&
                        actual is { Type: "confirmCancel", Outcome: "accepted" } &&
                        actual.Line == reference.PhysicalCut && actual.Id == reference.NativeConfirmId &&
                        actual.OrderId == reference.NativeOrderId && actual.OrderId == claim.ClaimedOrderId &&
                        actual.Id == claim.ClaimedNativeConfirmId &&
                        actual.Order is { Lifecycle: "canceled", Outstanding: 0, CancelPending: false } end &&
                        end.Canceled == reference.ExpectedCanceledUnits && end.Canceled == claim.ClaimedCanceledUnits &&
                        target.Id == claim.ClaimedOrderId && target.CancelPending && target.Leaves == end.Canceled);
                    var actualEnd = actual.Order ?? throw Refuse();
                    wrong = new(cut.Index, captured.Scope, actual.Line, actual.Index, actual.Id, actual.OrderId,
                        actualEnd.Canceled, actual.Position, book.Scope, claim.ClaimedNativeConfirmId, claim.ClaimedOrderId,
                        claim.ClaimedCanceledUnits, target.Leaves, "noApply", 0);
                    disposition = "wrongTerminalScope";
                }
                else throw Refuse();
                if (nativeId is not null) nativeId = book.Scope.Role + ":" + nativeId;
            }
            string[] activeAfter = Occupied();
            int? moneyAfter = canValue ? Whole() : null;
            if (nativeId is null) Need(activeBefore.SequenceEqual(activeAfter) && moneyBefore == moneyAfter);
            if (disposition == "admittedBuy") Need(activeAfter.Length == proposals && moneyProposed == moneyAfter);
            Need(activeAfter.Length <= SlotCap && (moneyAfter is null || moneyAfter <= TotalCap));
            flows.Add(new(cut.Index, qs.Select((q, i) => new Frontier(books[i].Scope, q.Pin, q.Valuation,
                    q.EventTick, q.ReceiptTick, q.FreshAfter(releasedAt))).ToArray(),
                books.Select(b => new Holding(b.Scope, b.Held, b.Work, b.Occupied)).ToArray(),
                activeBefore, slotsBefore, checked(SlotCap - slotsBefore), delta, proposals, checked(SlotCap - proposals),
                new(moneyBefore, checked(TotalCap - moneyBefore), moneyProposed, checked(TotalCap - moneyProposed), moneyAfter),
                disposition, nativeId, activeAfter, activeAfter.Length, releasedSlots, releasedCents, releasedAt));
        }

        string[] pins = [input.Plan.QuoteASha256, input.Plan.QuoteBSha256, input.Plan.QuoteCSha256];
        var outcomes = books.Select((book, i) => book.Finish(input.QuoteLines[i], pins[i], flows.Count)).ToArray();
        Need(wrong is not null && flows[^1].Money.WholeAfterCents == Whole() &&
            outcomes.Sum(o => o.NativeApplyCount) == flows.Count(f => f.ActualRoleNativeId is not null));
        return new
        {
            schemaVersion = 1, kind = "syntheticNativePositionSlots", phase = input.Plan.Run, syntheticOnly = true,
            tradeOrAccountAuthority = false, planSha256 = input.PlanPin, contractSha256 = input.Plan.ContractSha256,
            rosterSha256 = input.Plan.RosterSha256, quotePins = pins, actionsSha256 = input.Plan.ActionsSha256,
            cuts = flows, wrongTerminal = wrong,
            books = books.Select((book, i) => new { scope = book.Scope,
                ledger = book.Ledger, nativeWire = book.NativeWire, terminal = outcomes[i] }).ToArray(),
            terminalAccount = new { occupiedRoles = Occupied(), wholeCurrentCents = Whole() }
        };
    }

    private static int Main(string[] args)
    {
        try
        {
            Need(args.Length == 15 && args[0] == "rehearse" && args[14] == EnrolledPlan);
            object ready = Run(args[1..], static (_, _) => { });
            Console.WriteLine(JsonSerializer.Serialize(ready, Json));
            return 0;
        }
        catch (Exception e) when (e is InvalidDataException || e is IOException or JsonException or ArgumentException or
            InvalidOperationException or KeyNotFoundException or OverflowException)
        {
            Console.Error.WriteLine("Invalid sealed synthetic native position slot evidence.");
            return 1;
        }
    }
}
