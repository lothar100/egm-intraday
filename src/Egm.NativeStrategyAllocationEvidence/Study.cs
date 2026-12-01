using System.Globalization;
using System.Text.Json;
using Egm.Replay;

namespace Egm.NativeStrategyAllocationEvidence;

internal static partial class Study
{
    private sealed record NativeAction(int SchemaVersion, string Kind, int Index, long Line, QuoteResult QuoteResult,
        string Type, string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason,
        int? OriginalIndex, PaperFill? Fill, PaperOrder? Order, int Position);
    private sealed record NativeFinish(int SchemaVersion, string Kind, int Index, string QuoteSha256,
        int MaxQuoteAgeMs, int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId,
        PaperOrder[] Orders);
    private sealed record Edge(int Index, int PhysicalCut, string Operation, string ActionId, Version OrderVersion,
        Owner Owner, string OrderSide, int? CommandUnits, int FillUnits, int? FillCents, int OrderOriginal,
        int OrderFilled, int OrderCanceled, int OrderLeaves, string Lifecycle, bool CancelPending,
        int HeldAfter, string? WorkingAfter);
    private sealed record Working(string Id, int Leaves, bool CancelPending);
    private sealed record OwnerBook(Owner Owner, int Held, int BuyLeaves);
    private sealed record BookCut(Scope Scope, int Held, Working? Working, OwnerBook[] Partitions);
    private sealed record OwnerUse(Owner Owner, int Held, int BuyLeaves, int? AllocatedGrossCents, int? HardCapCents);
    private sealed record Frontier(Scope Scope, string QuoteRawLfSha256, long EventOffsetTicks, long ReceiptOffsetTicks,
        string Status);
    private sealed record Flow(int Cut, Frontier[] Frontiers, BookCut[] Before, BookCut[] After, OwnerUse[] OwnersAfter,
        int WholeBefore, int CurrentWholeRoom, int? CurrentOwnerCents, int? ProposedOwnerCents, int? PostOwnerRoom,
        int? WholeProposed, int? PostWholeRoom, string Outcome, string? ActualNative, int ActualCanceledUnits,
        int WholeAfter);
    private sealed record BookOutcome(string Role, int QuoteCount, int NativeCompleteIndex, int NativeApplyCount,
        int ActualFillCount, int Held, string? Working, int ExecutableBuyLeaves, PaperOrder[] Orders);

    private sealed class Book
    {
        private readonly Scope scope;
        private readonly Action<string, string> onApply;
        private readonly Dictionary<Version, WitnessRow> immutable;
        private readonly int[] owned = new int[Owners.Length];
        private readonly PaperOrderProcessor processor;
        private readonly StringWriter stream = new(CultureInfo.InvariantCulture);
        private readonly Dictionary<string, PaperOrder> orders = new(StringComparer.Ordinal);
        private readonly Dictionary<string, (long Receipt, int Limit)> admitted = new(StringComparer.Ordinal);
        private int held, applied, filled, cursor;
        private PaperOrder? active;
        private WitnessRow? activeOwner;
        private bool completed;
        internal List<Edge> Ledger { get; } = [];
        internal int Held => held;
        internal Working? Work => active is null ? null : new(active.OrderId, active.Outstanding, active.CancelPending);
        internal int UnitsAtRisk => checked(held + (active?.Outstanding ?? 0));
        internal Scope Scope => scope;
        internal string NativeWire => completed ? stream.ToString() : throw Refuse();

        internal Book(Scope scope, WitnessRow[] witness, Action<string, string> onApply)
        {
            this.scope = scope;
            this.onApply = onApply;
            immutable = witness.Where(w => w.Scope == scope).ToDictionary(w => w.OrderVersion);
            processor = new(new PaperLedger(stream), NativeCap);
            CheckState();
        }

        internal OwnerBook[] ReadPartitions() => Owners.Select((spec, i) => new OwnerBook(
            spec.Identity, owned[i], activeOwner?.Owner == spec.Identity ? active?.Outstanding ?? 0 : 0)).ToArray();

        private void CheckState()
        {
            var now = processor.ReadControlState();
            Need(now.EntryControl == PaperEntryControl.Open && now.HeldUnits == held &&
                now.WorkingOrder == active && held >= 0 && UnitsAtRisk <= NativeCap &&
                (active is null ? activeOwner is null : active.Side == "buy" && activeOwner?.OrderVersion.Id == active.OrderId));
            var parts = ReadPartitions();
            Need(parts.All(p => p.Held >= 0 && p.BuyLeaves >= 0) && parts.Sum(p => p.Held) == now.HeldUnits &&
                parts.Sum(p => p.BuyLeaves) == (now.WorkingOrder?.Outstanding ?? 0));
        }

        private T Next<T>() where T : class
        {
            var all = stream.ToString();
            var rest = all[cursor..];
            Need(rest.Length > 1 && rest[^1] == '\n' && rest.IndexOf('\n') == rest.Length - 1);
            cursor = all.Length;
            return Parse<T>(rest);
        }

        internal Edge Execute(int ordinal, QuoteCut quote, Observation op)
        {
            Need(op.Scope == scope && quote.Audit.EntryDataReady && quote.Audit.Line == ordinal);
            var w = immutable[op.OrderVersion];
            Need(w.Owner == op.Owner && w.Scope == scope && w.OrderVersion == op.OrderVersion);
            string orderId = w.OrderVersion.Id;
            PaperAction cmd;
            if (op is Proposal p)
            {
                Need(w.FirstPhysicalCut == ordinal && w.IntentId == p.IntentId && w.SubmitNativeId == p.ActionId &&
                    p.Side == w.Side && p.Units == w.Units && p.LimitCents == w.LimitCents && quote.Ask <= w.LimitCents &&
                    active is null && !admitted.ContainsKey(orderId));
                cmd = new PaperAction(ordinal, "submit", p.ActionId, orderId, w.Side, w.Units);
            }
            else
            {
                Need(active is not null && active.OrderId == orderId && activeOwner == w);
                if (op is Offer f)
                {
                    var terms = admitted[orderId];
                    Need(f.Side == w.Side && f.OriginPhysicalLine == ordinal && f.OriginQuoteRawLfSha256 == quote.Pin &&
                        quote.EventTick > terms.Receipt && quote.ReceiptTick > terms.Receipt &&
                        quote.Ask <= terms.Limit && f.Units is > 0 && f.Units <= active!.Outstanding);
                    cmd = new PaperAction(ordinal, "fill", f.ActionId, orderId, null, f.Units);
                }
                else if (op is Cancel c)
                {
                    Need(active!.CancelPending == (c.Type == "confirmCancel"));
                    cmd = new PaperAction(ordinal, c.Type, c.ActionId, orderId, null, null);
                }
                else throw Refuse();
            }
            var edge = Apply(ordinal, quote, cmd, w);
            if (op is Proposal) admitted.Add(orderId, (quote.ReceiptTick, w.LimitCents));
            return edge;
        }

        private Edge Apply(int ordinal, QuoteCut quote, PaperAction p, WitnessRow w)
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
                    int owner = OwnerIndex(w.Owner);
                    owned[owner] = checked(owned[owner] + quantity);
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
            activeOwner = active is null ? null : w;
            orders[p.OrderId] = expected;
            Need(row.Position == held && actual.HeldAfter == held && actual.ReservedBuyAfter == (active?.Outstanding ?? 0));
            CheckState();
            var edge = new Edge(applied, ordinal, p.Type, p.Id, w.OrderVersion, w.Owner, "buy", p.Units,
                row.Fill?.Units ?? 0, price, expected.Original, expected.Filled, expected.Canceled,
                expected.Outstanding, expected.Lifecycle, expected.CancelPending, held, active?.OrderId);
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



    private static object Run(string[] args, Action<string, string> beforeApply)
    {
        var input = Prepare(args);
        var books = Scopes.Select(scope => new Book(scope, input.WitnessRows, beforeApply)).ToArray();
        int Gross() => checked(books.Sum(book => book.UnitsAtRisk) * Basis);
        BookCut[] Snapshot() => books.Select(book => new BookCut(book.Scope, book.Held, book.Work, book.ReadPartitions())).ToArray();
        OwnerUse[] Allocations(BookCut[] snapshot)
        {
            var rows = Owners.Select((spec, i) =>
            {
                int held = snapshot.Sum(book => book.Partitions[i].Held);
                int leaves = snapshot.Sum(book => book.Partitions[i].BuyLeaves);
                return new OwnerUse(spec.Identity, held, leaves,
                    spec.HardCapCents is null ? null : checked((held + leaves) * Basis), spec.HardCapCents);
            }).ToArray();
            Need(rows.Sum(r => r.Held) == snapshot.Sum(b => b.Held) &&
                rows.Sum(r => r.BuyLeaves) == snapshot.Sum(b => b.Working?.Leaves ?? 0));
            return rows;
        }

        var decisions = new Dictionary<(int, string), (Proposal Original, string Outcome)>();
        var flow = new List<Flow>(Count);
        foreach (var cut in input.Cuts)
        {
            var before = Snapshot();
            var beforeOwners = Allocations(before);
            int beforeWhole = Gross();
            int? currentOwner = null, proposedOwner = null, ownerRoom = null, proposedWhole = null;
            int canceled = 0;
            string outcome = "noAction";
            string? actual = null;
            if (cut.Observation is Observation op)
            {
                int role = RoleIndex(op.Scope);
                int owner = OwnerIndex(op.Owner);
                var book = books[role];
                if (op is Proposal p)
                {
                    var key = (role, p.IntentId);
                    if (decisions.TryGetValue(key, out var first))
                    {
                        Need(first.Original == p && owner != 0);
                        outcome = "replayed:" + first.Outcome;
                    }
                    else
                    {
                        int change = checked(p.Units * Basis);
                        proposedWhole = checked(beforeWhole + change);
                        var effective = beforeOwners[owner];
                        currentOwner = effective.AllocatedGrossCents;
                        proposedOwner = checked(currentOwner + change);
                        ownerRoom = checked(effective.HardCapCents - proposedOwner);
                        outcome = proposedWhole > TotalCap ? "wholeHardCap" :
                            ownerRoom < 0 ? "strategyHardCap" : owner == 0 ? "manualOpeningAccepted" : "admittedBuy";
                        decisions.Add(key, (p, outcome));
                        if (outcome is "admittedBuy" or "manualOpeningAccepted")
                        {
                            Need(book.Work is null && checked(book.UnitsAtRisk + p.Units) <= NativeCap);
                            var edge = book.Execute(cut.Index, cut.Quotes[role], p);
                            Need(Gross() == proposedWhole);
                            actual = book.Scope.Role + ":" + edge.ActionId;
                        }
                    }
                }
                else
                {
                    var edge = book.Execute(cut.Index, cut.Quotes[role], op);
                    actual = book.Scope.Role + ":" + edge.ActionId;
                    switch (edge.Operation)
                    {
                        case "requestCancel":
                            Need(edge.CancelPending && edge.OrderLeaves == before[role].Working?.Leaves && Gross() == beforeWhole);
                            outcome = "actualCancelPending";
                            break;
                        case "confirmCancel":
                            canceled = edge.OrderCanceled;
                            Need(canceled > 0 && canceled == before[role].Working?.Leaves &&
                                edge is { Lifecycle: "canceled", OrderLeaves: 0, CancelPending: false } &&
                                book.Work is null && book.Held == before[role].Held &&
                                checked(beforeWhole - Gross()) == canceled * Basis);
                            outcome = "actualCancelConfirmed";
                            break;
                        case "fill":
                            Need(Gross() == beforeWhole && edge.FillUnits > 0 && book.Held == checked(before[role].Held + edge.FillUnits));
                            outcome = "actualNativeFill";
                            break;
                        default: throw Refuse();
                    }
                }
            }
            var after = Snapshot();
            var afterOwners = Allocations(after);
            int whole = Gross();
            Need(whole <= TotalCap && afterOwners.All(x => x.HardCapCents is null || x.AllocatedGrossCents <= x.HardCapCents));
            if (actual is null) Need(whole == beforeWhole && beforeOwners.SequenceEqual(afterOwners));
            flow.Add(new(cut.Index, cut.Quotes.Select((q, i) => new Frontier(books[i].Scope, q.Pin,
                    q.EventTick, q.ReceiptTick, "ready")).ToArray(), before, after, afterOwners,
                beforeWhole, checked(TotalCap - beforeWhole), currentOwner, proposedOwner, ownerRoom, proposedWhole,
                checked(TotalCap - proposedWhole), outcome, actual, canceled, whole));
        }
        string[] pins = [input.Plan.QuotesASha256, input.Plan.QuotesBSha256];
        var outcomes = books.Select((b, i) => b.Finish(input.QuoteLines[i], pins[i], flow.Count)).ToArray();
        Need(outcomes.Sum(o => o.NativeApplyCount) == flow.Count(f => f.ActualNative is not null));
        return new
        {
            schemaVersion = 1, kind = "syntheticNativeStrategyAllocation", phase = input.Plan.Run,
            syntheticOnly = true, tradeOrAccountAuthority = false, planSha256 = PlanPin,
            input.Plan.ContractSha256, input.Plan.RosterSha256, input.Plan.IndependentOwnerWitnessSha256,
            quotePins = pins, input.Plan.ActionsSha256, cuts = flow,
            books = books.Select((b, i) => new { scope = b.Scope, ledger = b.Ledger, nativeWire = b.NativeWire,
                terminal = outcomes[i], closingPartitions = b.ReadPartitions() }).ToArray(),
            terminalAccount = new { wholeCurrentCents = Gross(), owners = Allocations(Snapshot()) }
        };
    }

    private static int Main(string[] args)
    {
        try
        {
            Need(args.Length == 15 && args[0] == "rehearse" && args[14] == PlanPin);
            var report = Run(args[1..], static (_, _) => { });
            Console.WriteLine(JsonSerializer.Serialize(report, Json));
            return 0;
        }
        catch (Exception e) when (e is InvalidDataException or IOException or JsonException or ArgumentException or
            InvalidOperationException or KeyNotFoundException or OverflowException)
        {
            Console.Error.WriteLine("Invalid sealed synthetic native strategy allocation evidence.");
            return 1;
        }
    }
}
