using System.Globalization;
using System.Text.Json;
using Egm.Replay;

namespace Egm.ProtectedOrderRateEvidence;

internal static partial class Study
{
    private sealed record FillScope(string OrderId, string Side, int Shares, long SubmitReceipt, BookScope Bound);
    private sealed record NativeAction(int SchemaVersion, string Kind, int Index, long Line, QuoteResult QuoteResult,
        string Type, string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason,
        int? OriginalIndex, PaperFill? Fill, PaperOrder? Order, int Position);
    private sealed record NativeComplete(int SchemaVersion, string Kind, int Index, string QuoteSha256,
        int MaxQuoteAgeMs, int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId,
        PaperOrder[] Orders);
    private sealed record ActualEdge(int Index, int Line, string NativeOperation, string NativeId, string OrderId,
        string BoundOwner, string Side, int Units, string NativeDisposition, int ActualFillUnits, int? FillCents,
        int OrderOriginal, int OrderFilled, int OrderCanceled, int OrderLeaves, int HeldAfter, string? WorkingAfter);
    private sealed record WorkingProjection(string Id, string Side, int Leaves);
    private sealed record Reconciled(int Held, WorkingProjection? Working);
    private sealed record BeforeRecord(Operation Shape, string Outcome);
    private sealed record Charge(int OrdinaryUsed, int ReduceUsed, int ReadUsed);
    private sealed record Route(int Line, int Window, string Disposition, string? OutboundOrdinary, string? OutboundProtected,
        string? InboundFill, string? DesignatedReconcileRead, Reconciled? Disclosed, int OrdinaryUsed, int ReduceUsed, int ReadUsed);

    private sealed class NativeBook
    {
        private readonly Prepared input;
        private readonly Action beforeApply, beforeRead;
        private readonly StringWriter wire = new(CultureInfo.InvariantCulture);
        private readonly PaperOrderProcessor native;
        private readonly Dictionary<string, PaperOrder> roster = new(StringComparer.Ordinal);
        private readonly Dictionary<string, FillScope> ownership = new(StringComparer.Ordinal);
        private int cursor, actions, fills, held;
        private PaperOrder? active;
        private bool complete;
        internal List<ActualEdge> Actual { get; } = [];
        internal int OutboundOrdinary { get; private set; }
        internal int OutboundProtected { get; private set; }
        internal int Inbound { get; private set; }
        internal int Reads { get; private set; }

        internal NativeBook(Prepared input, Action beforeApply, Action beforeRead)
        {
            this.input = input;
            this.beforeApply = beforeApply;
            this.beforeRead = beforeRead;
            native = new(new PaperLedger(wire), input.Policy.NativeFixtureMaxPotentialUnits);
            CheckState();
        }

        internal PaperControlState CheckState()
        {
            var state = native.ReadControlState();
            Need(state.EntryControl == PaperEntryControl.Open && state.HeldUnits == held &&
                state.WorkingOrder == active && held >= 0 && held <= Cap);
            return state;
        }

        internal FillScope? FindOwnedOrder(string orderId) => ownership.GetValueOrDefault(orderId);

        internal Reconciled Reconcile()
        {
            beforeRead(); // witness only the actual designated read, never internal validation calls
            Reads++;
            var state = CheckState();
            var work = state.WorkingOrder;
            return new(state.HeldUnits, work is null ? null : new WorkingProjection(work.OrderId, work.Side, work.Outstanding));
        }

        private T Decode<T>() where T : class
        {
            string content = wire.ToString(), last = content[cursor..];
            Need(last.Length > 1 && last.IndexOf('\n') == last.Length - 1);
            cursor = content.Length;
            return Parse<T>(last);
        }

        internal NativeAction Submit(Cut cut, Submit sub)
        {
            Need(sub.ClaimScope == Owned && !ownership.ContainsKey(sub.NativeOrderId));
            var command = new PaperAction(cut.Line, "submit", sub.NativeSubmitId, sub.NativeOrderId, sub.Side, sub.Quantity);
            var receipt = Apply(cut, command, sub.Side);
            if (receipt.Outcome == "accepted")
                ownership.Add(sub.NativeOrderId, new(sub.NativeOrderId, sub.Side, sub.Quantity, cut.ReceiptTick, sub.ClaimScope));
            return receipt;
        }

        internal NativeAction Fill(Cut cut, Offer offer, FillScope bound)
        {
            Need(offer.ClaimScope == bound.Bound && offer.NativeOrderId == bound.OrderId && offer.Side == bound.Side &&
                offer.Units > 0 && offer.Units <= bound.Shares && cut.Line == offer.OriginPhysicalLine &&
                cut.RawQuoteSha256 == offer.OriginRawQuoteSha256 && cut.Audit.EntryDataReady &&
                cut.ReceiptTick > bound.SubmitReceipt && cut.SourceTick > bound.SubmitReceipt);
            var command = new PaperAction(cut.Line, "fill", offer.CallbackId, offer.NativeOrderId, null, offer.Units);
            return Apply(cut, command, bound.Side);
        }

        private NativeAction Apply(Cut cut, PaperAction command, string side)
        {
            Need(!complete);
            beforeApply(); // the only native Apply edge, including focused disposable controls
            switch (command.Type)
            {
                case "fill": Inbound++; break;
                case "submit" when side == "buy": OutboundOrdinary++; break;
                case "submit" when side == "sell": OutboundProtected++; break;
                default: throw Refuse();
            }
            var executed = native.Apply(command, ++actions, cut.Audit);
            var receipt = Decode<NativeAction>();
            Need(receipt is { SchemaVersion: 1, Kind: "action", OriginalIndex: null } &&
                receipt.Index == actions && receipt.Line == cut.Line && receipt.QuoteResult == cut.Audit.Result &&
                receipt.Id == command.Id && receipt.OrderId == command.OrderId && receipt.Side == command.Side &&
                receipt.Type == command.Type && receipt.Units == command.Units && executed.Index == actions &&
                executed.Action == command && executed.Audit == cut.Audit && executed.Outcome == receipt.Outcome &&
                executed.Reason == receipt.Reason);
            int units = command.Units!.Value;
            int? actualPrice = null;
            if (receipt.Outcome == "accepted")
            {
                Need(receipt.Reason is null);
                PaperOrder expected;
                if (command.Type == "submit")
                {
                    Need(receipt.Fill is null && !executed.Filled && active is null && !roster.ContainsKey(command.OrderId));
                    expected = new(command.OrderId, side, units, 0, 0, units, "open", false);
                }
                else
                {
                    var previous = active ?? throw Refuse();
                    var fill = receipt.Fill ?? throw Refuse();
                    int left = checked(previous.Outstanding - units);
                    Need(previous.OrderId == command.OrderId && previous.Side == side && left >= 0 &&
                        executed.Filled && fill.Id == command.Id && fill.OrderId == command.OrderId &&
                        fill.Side == side && fill.Units == units &&
                        (actualPrice = Cents(fill.Price)) == (side == "buy" ? cut.Ask : cut.Bid));
                    held = checked(held + (side == "buy" ? units : -units));
                    fills++;
                    expected = previous with { Filled = checked(previous.Filled + units), Outstanding = left,
                        Lifecycle = left == 0 ? "filled" : "partial" };
                }
                Need(receipt.Order == expected && (long)expected.Filled + expected.Canceled + expected.Outstanding == expected.Original);
                roster[expected.OrderId] = expected;
                active = expected.Outstanding == 0 ? null : expected;
                Actual.Add(new(actions, cut.Line, command.Type, command.Id, command.OrderId, Owned.Owner, side,
                    units, receipt.Outcome, receipt.Fill?.Units ?? 0, actualPrice, expected.Original, expected.Filled,
                    expected.Canceled, expected.Outstanding, held, active?.OrderId));
            }
            else
            {
                Need(receipt.Outcome == "rejected" && receipt.Reason is not null && receipt.Fill is null && !executed.Filled &&
                    receipt.Order == roster.GetValueOrDefault(command.OrderId));
            }
            Need(receipt.Position == held && executed.HeldAfter == held &&
                executed.ReservedBuyAfter == (active is { Side: "buy" } buy ? buy.Outstanding : 0));
            CheckState();
            return receipt;
        }

        internal NativeComplete Complete(int validatedRows)
        {
            Need(!complete && validatedRows == input.Cuts.Length);
            native.Complete(new PaperScenario(input.Plan.QuoteSha256, input.Quotes, []), Age, actions);
            var result = Decode<NativeComplete>();
            Need(result is { SchemaVersion: 1, Kind: "complete", MaxQuoteAgeMs: Age } &&
                result.Index == actions + 1 && result.QuoteSha256 == input.Plan.QuoteSha256 &&
                result.QuoteCount == validatedRows && result.ActionCount == actions && result.FillCount == fills &&
                result.Position == held && result.WorkingOrderId == active?.OrderId &&
                result.Orders.SequenceEqual(roster.Values.OrderBy(x => x.OrderId, StringComparer.Ordinal)));
            CheckState();
            complete = true;
            return result;
        }

        internal string NativeWire => complete ? wire.ToString() : throw Refuse();
    }

    private static object Run(string[] args, Action beforeApply, Action beforeRead)
    {
        var input = Prepare(args);
        var book = new NativeBook(input, beforeApply, beforeRead);
        var route = new List<Route>(Count);
        var used = new Charge[] { new(0, 0, 0), new(0, 0, 0) };
        var intents = new Dictionary<string, BeforeRecord>(StringComparer.Ordinal);
        var receivedFills = new Dictionary<string, Offer>(StringComparer.Ordinal);
        var candidate = input.Trust.AuthorizedCandidateProposals.ToDictionary(x => x.AttemptId, StringComparer.Ordinal);
        foreach (var cut in input.Cuts)
        {
            int w = cut.Bucket;
            var charge = used[w];
            var op = cut.Operation;
            string decision = "noOperation";
            string? entry = null, reduction = null, fill = null, requested = null;
            Reconciled? result = null;

            if (op is not null)
            {
                // Verify the sealed current scope before returning any stored result or actual state.
                if (!cut.VerifiedScopeKnown) decision = "currentAuthorityUnavailable";
                else if (op.ClaimScope != Owned) decision = "foreignScope";
                else if (op is Submit sub)
                {
                    string lane = sub.Side == "buy" ? "ordinaryEntry" : "protectedReduction";
                    if (lane != sub.RequestedLane) decision = "intentLaneMismatch";
                    else if (intents.TryGetValue(sub.AttemptId, out var prior))
                        decision = prior.Shape == sub ? "replayed:" + prior.Outcome : "conflictingAttemptNoDisclosure";
                    else
                    {
                        Need(candidate.TryGetValue(sub.AttemptId, out var approved) && approved ==
                            new Candidate(sub.AttemptId, sub.NativeOrderId, sub.NativeSubmitId, sub.ClaimScope,
                                sub.Side, sub.Quantity, cut.Line));
                        var state = book.CheckState();
                        if (!cut.Audit.EntryDataReady) decision = cut.Audit.Result == QuoteResult.StaleQuote ? "nativeQuoteStale" : "nativeQuoteNotReady";
                        else if (state.WorkingOrder is not null) decision = "workingOrderExists";
                        else if (sub.Side == "sell" && sub.Quantity > state.HeldUnits) decision = "insufficientOwnedUnits";
                        else if (sub.Side == "buy" && (long)state.HeldUnits + sub.Quantity > input.Policy.NativeFixtureMaxPotentialUnits)
                            decision = "fixtureUnitCap";
                        else if (sub.Side == "buy" && charge.OrdinaryUsed >= input.Policy.Allowances.OrdinaryEntry)
                            decision = "ordinaryRateLimited";
                        else if (sub.Side == "sell" && charge.ReduceUsed >= input.Policy.Allowances.ProtectedReduction)
                            decision = "protectedReductionRateLimited";
                        else
                        {
                            // Pre-debit and consume this attempt before native dispatch. No callback or
                            // rejection credits the period, and this loop has no redrive path.
                            bool ordinary = sub.Side == "buy";
                            intents.Add(sub.AttemptId, new(sub, "dispatchNotReplayed"));
                            charge = ordinary ? charge with { OrdinaryUsed = checked(charge.OrdinaryUsed + 1) }
                                : charge with { ReduceUsed = checked(charge.ReduceUsed + 1) };
                            used[w] = charge;
                            var native = book.Submit(cut, sub);
                            if (ordinary) entry = native.Id; else reduction = native.Id;
                            decision = native.Outcome == "accepted" ? (ordinary ? "ordinaryDispatchAccepted" : "protectedReductionAccepted")
                                : "nativeDispatchRejectedNoCredit";
                        }
                        // All eligible identity attempts, including withheld attempts, are terminal.
                        if (intents.ContainsKey(sub.AttemptId)) intents[sub.AttemptId] = new(sub, decision);
                        else intents.Add(sub.AttemptId, new(sub, decision));
                    }
                }
                else if (op is Read read)
                {
                    if (intents.TryGetValue(read.AttemptId, out var earlier))
                        decision = earlier.Shape == read ? "replayed:" + earlier.Outcome : "conflictingAttemptNoDisclosure";
                    else if (charge.ReadUsed >= input.Policy.Allowances.ProtectedReconciliation)
                    {
                        decision = "protectedReadRateLimited";
                        intents.Add(read.AttemptId, new(read, decision));
                    }
                    else
                    {
                        charge = charge with { ReadUsed = checked(charge.ReadUsed + 1) };
                        used[w] = charge;
                        intents.Add(read.AttemptId, new(read, "readNotReplayed"));
                        result = book.Reconcile();
                        requested = read.AttemptId;
                        decision = "actualReconciliation";
                        intents[read.AttemptId] = new(read, decision);
                    }
                }
                else if (op is Offer seen)
                {
                    if (receivedFills.TryGetValue(seen.CallbackId, out var prior))
                        decision = prior == seen ? "duplicateInboundNoApply" : "conflictingInboundNoDisclosure";
                    else if (book.FindOwnedOrder(seen.NativeOrderId) is not { } bound ||
                        bound.Bound != seen.ClaimScope || bound.Side != seen.Side)
                        decision = "orphanInboundNoApply";
                    else
                    {
                        var st = book.CheckState().WorkingOrder;
                        bool window = cut.SourceTick > bound.SubmitReceipt && cut.ReceiptTick > bound.SubmitReceipt;
                        int bidFloor = input.Policy.FillLimits.ReducingPerOrderBidFloors.SingleOrDefault(
                            x => x.NativeOrderId == seen.NativeOrderId)?.MinBidCents ?? input.Policy.FillLimits.ReducingBidDefaultCents;
                        bool price = seen.Side == "buy" ? cut.Ask <= input.Policy.FillLimits.EntryAskDefaultCents : cut.Bid >= bidFloor;
                        if (!cut.Audit.EntryDataReady || !window || !price || st is null || st.OrderId != bound.OrderId ||
                            st.Side != bound.Side || seen.Units > st.Outstanding ||
                            seen.OriginPhysicalLine != cut.Line || seen.OriginRawQuoteSha256 != cut.RawQuoteSha256)
                            decision = "ineligibleInboundNoApply";
                        else
                        {
                            receivedFills.Add(seen.CallbackId, seen);
                            var native = book.Fill(cut, seen, bound);
                            fill = native.Id;
                            decision = native.Outcome == "accepted" ? "actualNativeFill" : "nativeInboundRejected";
                        }
                    }
                }
                else throw Refuse();
            }
            route.Add(new(cut.Line, w, decision, entry, reduction, fill, requested, result,
                charge.OrdinaryUsed, charge.ReduceUsed, charge.ReadUsed));
        }
        var final = book.Complete(route.Count);
        Need(book.OutboundOrdinary == used.Sum(x => x.OrdinaryUsed) &&
            book.OutboundProtected == used.Sum(x => x.ReduceUsed) && book.Reads == used.Sum(x => x.ReadUsed) &&
            final.ActionCount == book.OutboundOrdinary + book.OutboundProtected + book.Inbound &&
            route.Count(x => x.InboundFill is not null) == book.Inbound &&
            route.Count(x => x.OutboundOrdinary is not null) == book.OutboundOrdinary &&
            route.Count(x => x.OutboundProtected is not null) == book.OutboundProtected);
        var work = book.CheckState().WorkingOrder;
        return new
        {
            schemaVersion = 1, kind = "syntheticProtectedOrderRate", syntheticOnly = true,
            realTransportQualified = false, phase = input.Plan.Run, planSha256 = input.PlanPin,
            policySha256 = input.Plan.PolicySha256, scopeSha256 = input.Plan.ScopeSha256,
            quoteSha256 = input.Plan.QuoteSha256, operationSha256 = input.Plan.OperationSha256,
            route, nativeLedger = book.Actual, nativeWire = book.NativeWire,
            terminal = new
            {
                quotes = final.QuoteCount, nativeTerminalIndex = final.Index, outboundOrdinaryApply = book.OutboundOrdinary,
                outboundProtectedApply = book.OutboundProtected, inboundFillApply = book.Inbound,
                designatedActualReads = book.Reads, nonemptyReadProjections = route.Count(r => r.Disclosed is not null),
                actualFillCount = final.FillCount, held = final.Position, working = final.WorkingOrderId,
                openBuyLeaves = work is { Side: "buy" } buying ? buying.Outstanding : 0,
                openSellLeaves = work is { Side: "sell" } selling ? selling.Outstanding : 0,
                capacityUsedByWindow = used, flat = final.Position == 0 && work is null
            }
        };
    }

    // Focus-only counterfactual native baselines. Never applied to either measured book.
    private static object Probe(string[] args, string cell, Action beforeApply)
    {
        var input = Prepare(args);
        bool isLate = cell == "nativeWorkingVeto";
        Need(input.Plan.Run == (isLate ? "delayed" : "early"));
        var book = new NativeBook(input, beforeApply, static () => throw Refuse());
        void Send(int line)
        {
            var c = input.Cuts[line - 1];
            Need(book.Submit(c, (Submit)c.Operation!).Outcome == "accepted");
        }
        void Incoming(int line)
        {
            var c = input.Cuts[line - 1];
            var offer = (Offer)c.Operation!;
            Need(book.Fill(c, offer, book.FindOwnedOrder(offer.NativeOrderId) ?? throw Refuse()).Outcome == "accepted");
        }
        Send(2); Incoming(3);
        int lineAt = cell switch
        {
            "ordinaryWithoutThrottle" => 4,
            "reduceWithoutThrottle" => 10,
            "nativeWorkingVeto" => 15,
            _ => throw Refuse()
        };
        if (lineAt >= 10) Send(6);
        if (lineAt == 10) Incoming(7);
        var row = input.Cuts[lineAt - 1];
        var sub = (Submit)row.Operation!;
        int prefix = book.Actual.Count;
        var probe = book.Submit(row, sub);
        _ = book.Complete(input.Cuts.Length);
        var now = book.CheckState();
        return new
        {
            @case = cell, physicalProbeLine = row.Line, nativeSetupApply = prefix,
            nativeProbeId = probe.Id, nativeSide = probe.Side, nativeUnits = probe.Units,
            nativeOutcome = probe.Outcome, nativeReason = probe.Reason,
            heldAfter = now.HeldUnits, workingAfter = now.WorkingOrder?.OrderId,
            workingLeaves = now.WorkingOrder?.Outstanding, nativeWire = book.NativeWire
        };
    }

    private static int Main(string[] args)
    {
        try
        {
            Need(args.Length == 11 && args[0] == "rehearse" && PlanPins.Contains(args[10], StringComparer.Ordinal));
            object output = Run(args[1..], static () => { }, static () => { });
            Console.WriteLine(JsonSerializer.Serialize(output, Json));
            return 0;
        }
        catch (Exception e) when (e is InvalidDataException || e is IOException or JsonException or ArgumentException or
            InvalidOperationException or KeyNotFoundException or OverflowException)
        {
            Console.Error.WriteLine("Invalid sealed protected rate evidence.");
            return 1;
        }
    }
}
