using System.Globalization;
using System.Text.Json;
using Egm.Replay;

namespace Egm.NativeSameCutEvidence;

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
    private sealed record BookCut(Scope Scope, int Held, Working? Working);
    private sealed record Frontier(Scope Scope, string QuoteRawLfSha256, long EventOffsetTicks, long ReceiptOffsetTicks, string State);
    private sealed record Decision(string Cohort, Scope Scope, Owner Owner, string IntentId, int? Rank,
        int? CurrentWholeCents, int? ProposedWholeCents, int? RoomAfterProjected, string Outcome,
        string? ActualNative, int OriginalDecisionCut);
    private sealed record Flow(int Cut, Frontier[] Frontiers, int WholeBefore, int WholeAfter, BookCut[] BooksAfter,
        string Observation, string? NativeApply, string[] ReceivedContenderIds, Decision[] Decisions);
    private sealed record BookOutcome(string Role, int QuoteCount, int NativeCompleteIndex, int NativeApplyCount,
        int ActualFillCount, int Held, string? Working, int ExecutableBuyLeaves, PaperOrder[] Orders);

    private sealed class Book
    {
        private readonly Scope scope;
        private readonly Action<string, string> onApply;
        private readonly PaperOrderProcessor processor;
        private readonly StringWriter stream = new(CultureInfo.InvariantCulture);
        private readonly Dictionary<string, PaperOrder> orders = new(StringComparer.Ordinal);
        private readonly Dictionary<string, (Intent Original, long Receipt, int Lim)> admitted = new(StringComparer.Ordinal);
        private int held, applied, filled, cursor;
        private PaperOrder? active;
        private bool completed;
        internal List<Edge> Ledger { get; } = [];
        internal int Held => held;
        internal Working? Work => active is null ? null : new(active.OrderId, active.Outstanding, active.CancelPending);
        internal int UnitsAtRisk => checked(held + (active?.Outstanding ?? 0));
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

        internal Edge Submit(int ordinal, QuoteCut quote, Intent contender)
        {
            int units = contender.Quantity ?? throw Refuse(), limit = contender.LimitCents ?? throw Refuse();
            string id = contender.ActionId ?? throw Refuse(), order = contender.OrderId ?? throw Refuse();
            Need(contender.Scope == scope && contender.Bias == "long" && contender.OriginPhysicalCut == ordinal &&
                quote.Audit.EntryDataReady && quote.Ask <= limit && active is null && !admitted.ContainsKey(order));
            var edge = Apply(ordinal, quote, new PaperAction(ordinal, "submit", id, order, "buy", units), null);
            admitted.Add(order, (contender, quote.ReceiptTick, limit));
            return edge;
        }

        internal Edge Follow(int ordinal, QuoteCut quote, NativeObservation follow)
        {
            Need(follow.Scope == scope && quote.Audit.EntryDataReady &&
                active is not null && active.OrderId == follow.OrderId);
            var origin = admitted[follow.OrderId];
            Need(origin.Original.Scope == follow.Scope && origin.Original.Owner == follow.Owner &&
                origin.Original.IntentId == follow.OriginIntentId);
            if (follow is Offer f)
            {
                // Separate strict source and receipt checks against the ACTUAL
                // accepting call's own quote clock. Current physical row alone is not enough.
                Need(quote.EventTick > origin.Receipt &&
                    quote.ReceiptTick > origin.Receipt && f.OriginPhysicalQuoteLine == ordinal &&
                    f.OriginQuoteRawLfSha256 == quote.Pin && f.Side == "buy" && f.Units <= active!.Outstanding &&
                    f.Units > 0 && quote.Ask <= origin.Lim);
                return Apply(ordinal, quote, new PaperAction(ordinal, "fill", f.NativeActionId, f.OrderId, null, f.Units), origin.Receipt);
            }
            if (follow is Cancel c)
            {
                Need(active!.CancelPending == (c.Type == "confirmCancel") && quote.EventTick > origin.Receipt &&
                    quote.ReceiptTick > origin.Receipt);
                return Apply(ordinal, quote, new PaperAction(ordinal, c.Type, c.NativeActionId, c.OrderId, null, null), origin.Receipt);
            }
            throw Refuse();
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



    private static bool Opposed(Intent[] intents) => intents.GroupBy(p => p.Scope)
        .Any(g => g.Any(x => x.Bias == "long") && g.Any(x => x.Bias == "bearishOnly"));

    private static object Run(string[] args, Action<string, string> beforeApply)
    {
        var input = Prepare(args);
        var books = Scopes.Select(s => new Book(s, beforeApply)).ToArray();
        int Current() => checked(books.Sum(b => b.UnitsAtRisk) * Basis);
        BookCut[] ReadBooks() => books.Select(b => new BookCut(b.Scope, b.Held, b.Work)).ToArray();
        var past = new Dictionary<(string, string), (Intent Original, Decision Decision)>();
        var trace = new List<Flow>(Count);
        foreach (var cut in input.Cuts)
        {
            int before = Current();
            var originalBooks = ReadBooks();
            string? native = null;
            string kind = "none";
            var results = new List<Decision>(2);
            string[] arrivals = [];
            if (cut.Observation is Cohort c)
            {
                arrivals = c.Contenders.Select(x => x.IntentId).ToArray();
                if (Opposed(c.Contenders))
                {
                    // Complete cohort membership is proven before this prepass.
                    // Consume both identities without entering rank/cap/dispatch.
                    kind = "conflictNoEntry";
                    foreach (var p in c.Contenders)
                    {
                        var d = new Decision(c.CohortId, p.Scope, p.Owner, p.IntentId, null, null, null, null, kind, null, cut.Index);
                        past.Add((c.CohortId, p.IntentId), (p, d));
                        results.Add(d);
                    }
                }
                else
                {
                    Need(c.CohortId == input.Priority.CohortId && cut.Index == input.Priority.OriginPhysicalCut);
                    kind = "compatibleSerialized";
                    foreach (var rank in input.Priority.Ranks)
                    {
                        var p = c.Contenders.Single(x => x.IntentId == rank.IntentId);
                        Need(p.Scope == rank.Scope && p.Owner == rank.Owner && p.Bias == "long" &&
                            rank.RawIntentSha256 == IntentPin(p));
                        int role = RoleIndex(p.Scope), qty = p.Quantity ?? throw Refuse();
                        var book = books[role];
                        // Fresh read after the immediately previous accepted native
                        // receipt (not a projected or phantom reservation).
                        int current = Current();
                        int proposal = checked(current + qty * Basis), room = checked(WholeCap - proposal);
                        string outcome = room < 0 ? "wholeHardCap" : "admittedBuy";
                        string? applied = null;
                        if (outcome == "admittedBuy")
                        {
                            Need(book.Work is null && checked(book.UnitsAtRisk + qty) <= NativeCap);
                            var edge = book.Submit(cut.Index, cut.Quotes[role], p);
                            Need(edge.OrderLeaves == qty && edge.FillUnits == 0 && Current() == proposal);
                            applied = p.Scope.Role + ":" + edge.ActionId;
                            Need(native is null); // The exact bounded fixture permits only one accepted route in this cut.
                            native = applied;
                        }
                        var d = new Decision(c.CohortId, p.Scope, p.Owner, p.IntentId, rank.Rank, current, proposal, room, outcome, applied, cut.Index);
                        Need(past.TryAdd((c.CohortId, p.IntentId), (p, d)));
                        results.Add(d);
                    }
                }
            }
            else if (cut.Observation is Replay r)
            {
                kind = "replay";
                var historic = past[(r.OriginalCohortId, r.Contender.IntentId)];
                Need(historic.Original == r.Contender);
                var d = historic.Decision;
                results.Add(new(d.Cohort, d.Scope, d.Owner, d.IntentId, null, null, null, null,
                    "replayed:" + d.Outcome, null, d.OriginalDecisionCut));
            }
            else if (cut.Observation is NativeObservation follow)
            {
                int role = RoleIndex(follow.Scope);
                var book = books[role];
                var edge = book.Follow(cut.Index, cut.Quotes[role], follow);
                native = book.Scope.Role + ":" + edge.ActionId;
                if (edge.Operation == "fill")
                {
                    Need(edge.FillUnits > 0 && Current() == before && book.Held == checked(originalBooks[role].Held + edge.FillUnits));
                    kind = "actualNativeFill";
                }
                else if (edge.Operation == "requestCancel")
                {
                    Need(edge.CancelPending && edge.OrderLeaves == originalBooks[role].Working?.Leaves && Current() == before);
                    kind = "actualCancelPending";
                }
                else if (edge.Operation == "confirmCancel")
                {
                    Need(edge is { Lifecycle: "canceled", OrderLeaves: 0, CancelPending: false } &&
                        edge.OrderCanceled > 0 && edge.OrderCanceled == originalBooks[role].Working?.Leaves &&
                        book.Work is null && checked(before - Current()) == edge.OrderCanceled * Basis);
                    kind = "actualCancelConfirmed";
                }
                else throw Refuse();
            }
            int after = Current();
            var booksNow = ReadBooks();
            Need(after <= WholeCap && (native is not null || (after == before && booksNow.SequenceEqual(originalBooks))));
            trace.Add(new(cut.Index, cut.Quotes.Select((q, i) => new Frontier(books[i].Scope, q.Pin, q.EventTick,
                q.ReceiptTick, "ready")).ToArray(), before, after, booksNow, kind, native, arrivals, results.ToArray()));
        }
        string[] pins = [input.Plan.QuoteASha256, input.Plan.QuoteBSha256];
        var ends = books.Select((b, i) => b.Finish(input.QuoteLines[i], pins[i], trace.Count)).ToArray();
        Need(ends.Sum(x => x.NativeApplyCount) == trace.Count(f => f.NativeApply is not null));
        return new
        {
            schemaVersion = 1, kind = "syntheticNativeSameCutAdmission", profile = input.Plan.Profile, syntheticOnly = true,
            tradeOrAccountAuthority = false, atomicMultiApplyClaim = false, planSha256 = input.PlanPin,
            input.Plan.ContractSha256, input.Plan.ClosedRosterSha256, input.Plan.PreknownPrioritySha256,
            quotePins = pins, input.Plan.CutTapeSha256, cuts = trace,
            books = books.Select((b, i) => new { scope = b.Scope, ledger = b.Ledger, nativeWire = b.NativeWire, terminal = ends[i] }).ToArray(),
            terminalAccount = new { wholeCurrentCents = Current() }
        };
    }

    private static int Main(string[] args)
    {
        try
        {
            Need(args.Length == 15 && args[0] == "rehearse" && Plans.Contains(args[14], StringComparer.Ordinal));
            var report = Run(args[1..], static (_, _) => { });
            Console.WriteLine(JsonSerializer.Serialize(report, Json));
            return 0;
        }
        catch (Exception e) when (e is InvalidDataException or IOException or JsonException or ArgumentException or
            InvalidOperationException or KeyNotFoundException or OverflowException)
        {
            Console.Error.WriteLine("Invalid sealed synthetic native same-cut admission evidence.");
            return 1;
        }
    }
}
