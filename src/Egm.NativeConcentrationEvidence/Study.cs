using System.Globalization;
using System.Text.Json;
using Egm.Replay;

namespace Egm.NativeConcentrationEvidence;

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
    private sealed record Flow(int Cut, string ValuationQuoteA, string ValuationQuoteB,
        int ActualHeldAAfter, Working? ActualWorkingAAfter, int ActualHeldBAfter, Working? ActualWorkingBAfter,
        int? WholeBefore, int? WholeRoomBefore, int? WholeProposed, int? WholeSlackAfterProposal,
        int? CategoryBefore, int? CategoryRoomBefore, int? CategoryProposed, int? CategorySlackAfterProposal,
        string Disposition, string? ActualNativeId, int? WholeAfter, int ActualReleasedCents, bool NewProposal,
        long AEventOffsetTicks, long AReceiptOffsetTicks, long BEventOffsetTicks, long BReceiptOffsetTicks,
        long? PriorActualTerminalCancelReceiptOffsetTicks);
    private sealed record BookOutcome(string Role, int QuoteCount, int NativeCompleteIndex, int NativeApplyCount,
        int ActualFillCount, int Held, string? Working, PaperOrder[] Orders);

    private sealed class Book
    {
        private readonly Policy policy;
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
        internal bool ContainsAccepted(string orderId) => admitted.ContainsKey(orderId);
        internal string NativeWire => completed ? stream.ToString() : throw Refuse();

        internal Book(Policy policy, BookScope scope, Action<string, string> onApply)
        {
            this.policy = policy;
            this.scope = scope;
            this.onApply = onApply;
            processor = new(new PaperLedger(stream), policy.MaximumNativePotentialUnitsPerBook);
            CheckState();
        }

        private void CheckState()
        {
            var now = processor.ReadControlState();
            Need(now.EntryControl == PaperEntryControl.Open && now.HeldUnits == held &&
                now.WorkingOrder == active && held >= 0 && UnitsAtRisk <= policy.MaximumNativePotentialUnitsPerBook &&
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
            processor.Complete(new PaperScenario(pin, quotes, []), policy.Marks.MaxQuoteAgeMs, applied);
            var proof = Next<NativeFinish>();
            Need(proof is { SchemaVersion: 1, Kind: "complete" } && proof.Index == applied + 1 &&
                proof.QuoteSha256 == pin && proof.MaxQuoteAgeMs == policy.Marks.MaxQuoteAgeMs &&
                proof.QuoteCount == cutCount && proof.ActionCount == applied && proof.FillCount == filled &&
                proof.Position == held && proof.WorkingOrderId == active?.OrderId &&
                proof.Orders.SequenceEqual(orders.Values.OrderBy(o => o.OrderId, StringComparer.Ordinal)));
            completed = true;
            return new(scope.Role, cutCount, proof.Index, applied, filled, proof.Position, proof.WorkingOrderId, proof.Orders);
        }
    }

    private static int? Group(Book[] books, CategoryMembership[] memberships, int[] basis, string? key)
    {
        if (key is null) return null;
        int amount = 0;
        for (int i = 0; i < books.Length; i++)
        {
            int potential = books[i].UnitsAtRisk;
            if (potential != 0 && memberships[i].Category is null) return null;
            if (memberships[i].Category == key)
                amount = checked(amount + potential * basis[i]);
        }
        return amount;
    }

    private static object Run(string[] args, Action<string, string> beforeApply)
    {
        var input = Prepare(args);
        var a = new Book(input.Policy, ScopeA, beforeApply); var b = new Book(input.Policy, ScopeB, beforeApply);
        Book[] books = [a, b];
        var groups = input.Categories.Rows;
        int[] basis = [input.Policy.Marks.BasisCentsA, input.Policy.Marks.BasisCentsB];
        int Whole() => checked(a.UnitsAtRisk * basis[0] + b.UnitsAtRisk * basis[1]);
        var terminalIdentities = new Dictionary<string, (Proposal Value, string Prior)>(StringComparer.Ordinal);
        long? releasedAt = null;
        var flows = new List<Flow>(Count);
        foreach (var cut in input.Cuts)
        {
            bool canValue = cut.A.Valuation == "ready" && cut.B.Valuation == "ready";
            int? wholeBefore = canValue ? Whole() : null, wholeProposed = null, groupBefore = null, groupAfterProposal = null;
            bool isNew = false;
            int releasedCents = 0;
            string state = "noAction";
            string? nativeId = null;
            if (cut.Observation is Proposal p)
            {
                if (terminalIdentities.TryGetValue(p.AttemptId, out var original))
                {
                    Need(original.Value == p);
                    state = "replayed:" + original.Prior;
                }
                else
                {
                    isNew = true;
                    int index = p.Scope == ScopeA ? 0 : 1;
                    var book = books[index];
                    var q = index == 0 ? cut.A : cut.B;
                    if (!canValue)
                        state = "wholeUnavailable";
                    else
                    {
                        // All monetary fields describe this exact pre-dispatch cut. Later
                        // withholding never changes current room or turns a forecast into exposure.
                        int added = checked(p.Quantity * basis[index]);
                        wholeProposed = checked(wholeBefore!.Value + added);
                        groupBefore = Group(books, groups, basis, groups[index].Category);
                        groupAfterProposal = checked(groupBefore + added);
                        if (index == 1 && releasedAt is long fence &&
                            (cut.A.EventTick <= fence || cut.A.ReceiptTick <= fence ||
                             cut.B.EventTick <= fence || cut.B.ReceiptTick <= fence))
                            state = "postReleaseQuoteNotStrictlyFresh";
                        else if (wholeProposed > input.Policy.AccountGrossCapCents)
                            state = "accountCap";
                        else if (groupAfterProposal is null)
                            state = "categoryMembershipUnavailable";
                        else if (groupAfterProposal > input.Policy.CategoryGrossCapCents)
                            state = "categoryCap";
                        else
                        {
                            nativeId = book.Submit(cut.Index, q, p);
                            state = index == 0 ? "admittedAEntry" : "admittedBEntry";
                        }
                    }
                    terminalIdentities.Add(p.AttemptId, (p, state));
                }
            }
            else if (cut.Observation is Offer offer)
            {
                var book = offer.Scope == ScopeA ? a : b;
                if (book.ContainsAccepted(offer.OrderId))
                {
                    nativeId = book.Fill(cut.Index, offer.Scope == ScopeA ? cut.A : cut.B, offer);
                    state = "actualNativeFill";
                }
                else state = "offerWithheldNoAcceptedOrder";
            }
            else if (cut.Observation is Cancel cancel)
            {
                Need(canValue && cancel.Scope == ScopeA);
                int before = a.Work?.Leaves ?? throw Refuse();
                var actual = a.Cancel(cut.Index, cut.A, cancel);
                nativeId = actual.Id;
                if (cancel.Type == "confirmCancel")
                {
                    var end = actual.Order ?? throw Refuse();
                    Need(releasedAt is null && end is {Lifecycle: "canceled", Outstanding: 0, CancelPending: false} &&
                        end.Canceled == before && before > 0 && a.Work is null && actual.Id == "CAN2");
                    releasedCents = checked(end.Canceled * basis[0]);
                    releasedAt = cut.A.ReceiptTick;
                    Need(checked(wholeBefore!.Value - Whole()) == releasedCents);
                    state = "nativeCancelConfirmed";
                }
                else
                {
                    Need(a.Work is { CancelPending: true } open && open.Leaves == before && Whole() == wholeBefore);
                    state = "nativeCancelPending";
                }
            }
            flows.Add(new(cut.Index, cut.A.Valuation, cut.B.Valuation, a.Held, a.Work, b.Held, b.Work,
                wholeBefore, checked(input.Policy.AccountGrossCapCents - wholeBefore), wholeProposed,
                checked(input.Policy.AccountGrossCapCents - wholeProposed), groupBefore,
                checked(input.Policy.CategoryGrossCapCents - groupBefore), groupAfterProposal,
                checked(input.Policy.CategoryGrossCapCents - groupAfterProposal), state, nativeId,
                canValue ? Whole() : null, releasedCents, isNew,
                cut.A.EventTick, cut.A.ReceiptTick, cut.B.EventTick, cut.B.ReceiptTick, releasedAt));
        }

        var completeA = a.Finish(input.QuotesA, input.Plan.QuoteASha256, flows.Count);
        var completeB = b.Finish(input.QuotesB, input.Plan.QuoteBSha256, flows.Count);
        Need(flows[^1].WholeAfter == Whole() && completeA.NativeApplyCount + completeB.NativeApplyCount ==
            flows.Count(f => f.ActualNativeId is not null));
        return new
        {
            schemaVersion = 1, kind = "syntheticNativeConcentration", phase = input.Plan.Run,
            syntheticOnly = true, tradeOrCorrelationClaim = false, planSha256 = input.PlanPin,
            contractSha256 = input.Plan.ContractSha256, quoteASha256 = input.Plan.QuoteASha256,
            quoteBSha256 = input.Plan.QuoteBSha256, actionsSha256 = input.Plan.ActionsSha256,
            categoriesSha256 = input.Plan.CategoriesSha256, cuts = flows,
            a = new { ledger = a.Ledger, nativeWire = a.NativeWire, terminal = completeA },
            b = new { ledger = b.Ledger, nativeWire = b.NativeWire, terminal = completeB },
            terminalAccount = new
            {
                wholeCurrentCents = Whole(), groupRedCurrentCents = Group(books, groups, basis, Red),
                groupBlueCurrentCents = groups.Any(g => g.Category == Blue) ? Group(books, groups, basis, Blue) : null,
                bMembership = groups[1].Membership
            }
        };
    }

    private static int Main(string[] args)
    {
        try
        {
            Need(args.Length == 13 && args[0] == "rehearse" && Pins.Contains(args[12], StringComparer.Ordinal));
            object ready = Run(args[1..], static (_, _) => { });
            Console.WriteLine(JsonSerializer.Serialize(ready, Json));
            return 0;
        }
        catch (Exception e) when (e is InvalidDataException || e is IOException or JsonException or ArgumentException or
            InvalidOperationException or KeyNotFoundException or OverflowException)
        {
            Console.Error.WriteLine("Invalid sealed synthetic concentration evidence.");
            return 1;
        }
    }
}
