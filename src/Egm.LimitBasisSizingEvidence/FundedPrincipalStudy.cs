using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.PrivateSizing;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class FundedPrincipal
    {
        private const string RefusalText = "Invalid sealed synthetic funded principal evidence.";
        private sealed record Accepted(string Participant, MarketIdentity Market, OwnerIdentity Owner, OrderVersion Order, string IntentId,
            string NativeId, string AuthorityId, int LimitCents, int Units, int Cut, long Event, long Receiver, string RawQuoteLfSha256);
        private sealed record LocalState(int Held, PaperOrder? Working, PaperOrder? LastNativeOrder, Accepted? ActualAccepted,
            int ActualPaidCents, int WorkingCommitmentCents);
        private sealed record Funded(int PaidCents, int WorkingCents, int FundedCents, int RoomCents);
        private sealed record LedgerAction(int SchemaVersion, string Kind, int Index, long Line, QuoteResult QuoteResult, string Type,
            string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason, int? OriginalIndex,
            PaperFill? Fill, PaperOrder? Order, int Position);
        private sealed record LedgerComplete(int SchemaVersion, string Kind, int Index, string QuoteSha256, int MaxQuoteAgeMs,
            int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId, PaperOrder[] Orders);
        private sealed record NativeEdge(string Participant, int Cut, string ActionId, string RawLine, LocalState Before, LocalState After);
        private sealed record NativeTerminal(string Participant, LocalState Final, string RawComplete);
        private sealed record LifeDecision(string Type, string Disposition, string EvidenceId, NativeEdge? Edge);
        private sealed record Decision(string Participant, string IntentId, string Disposition, int? ApprovedLimitCents = null,
            Sizing? Sizing = null, GridView? Grid = null, Gates? Gates = null, NativeEdge? Edge = null);
        private sealed record ReplayDisposition(string IntentId, int OriginalCut, string OriginalDisposition);
        private sealed record ObservedBook(string Participant, QuoteView Quote, LocalState State);
        private sealed record Frame(int Cut, long ReceiverOffsetTicks, bool Terminal, string PolicyStatus, Funded? BeforeLocal,
            LifeDecision? Local, Funded? AfterLocal, Decision? NewCandidate, ReplayDisposition? Replay, Funded? Final,
            ObservedBook[] NativeBooks);
        private sealed record Report(int SchemaVersion, string Domain, string Profile, PortfolioKey Portfolio,
            bool SyntheticOnly, bool ExecutionAuthority, int AuthorizedOpeningCapCents, Frame[] Cuts,
            NativeTerminal[] Terminals, Funded? FinalFunded);

        private sealed partial class Book : IDisposable
        {
            private readonly Local data;
            private readonly Action<string, string?, int, string?> trace;
            private readonly WireShape shape;
            private readonly StringWriter wire = new(CultureInfo.InvariantCulture);
            private readonly PaperOrderProcessor native;
            private readonly IEnumerator<QuoteAudit> raw;
            private int observed, cursor, applies, fills, held, paid;
            private PaperOrder? last;
            private Accepted? accepted;
            private string? actualRequest;
            private bool ended;

            internal Book(Local data, Action<string, string?, int, string?> trace, WireShape? shape = null)
            {
                this.data = data;
                this.trace = trace;
                this.shape = shape ?? OriginalWire;
                trace("construct", data.Participant.Code, 0, null);
                native = new(new PaperLedger(wire), NativeCap);
                raw = new QuoteReplayReader(QuoteAge).Read(data.Tape.Raw).GetEnumerator();
                Need(Read() == new LocalState(0, null, null, null, 0, 0));
            }

            internal Quote Observe(int cut)
            {
                Need(!ended && cut == observed + 1 && cut <= shape.Cuts);
                trace("quote", data.Participant.Code, cut, null);
                Need(raw.MoveNext());
                var q = data.Tape.Quotes[cut - 1];
                Need(raw.Current == q.Audit);
                observed = cut;
                return q;
            }

            internal LocalState Read()
            {
                var state = native.ReadControlState();
                if (sale is not null) return ReadReducingState(state.WorkingOrder, state.EntryControl, state.HeldUnits);
                var w = state.WorkingOrder;
                Need(state.EntryControl == PaperEntryControl.Open && state.HeldUnits == held && held is >= 0 and <= NativeCap &&
                    paid is >= 0 and <= LocalCeiling && (last?.Filled ?? 0) == held && (accepted is null) == (last is null));
                Need(w == (last is { Outstanding: > 0 } ? last : null));
                int committed = 0;
                if (last is not null)
                {
                    var a = accepted;
                    Need(a is not null && a.Participant == data.Participant.Code && a.Market == data.Participant.Market &&
                        a.Owner == data.Participant.Owner && a.Order.OrderId == last.OrderId && a.Units == last.Original &&
                        last.Side == "buy" && checked(last.Filled + last.Canceled + last.Outstanding) == last.Original);
                    if (w is not null)
                        committed = checked(w.Outstanding * a.LimitCents * OneMultiplier);
                }
                Need(checked(held + (w?.Outstanding ?? 0)) <= NativeCap && checked(paid + committed) <= LocalCeiling);
                return new(held, w, last, accepted, paid, committed);
            }

            private string Next()
            {
                string value = wire.ToString();
                string line = value[cursor..];
                Need(line.Length > 1 && line[^1] == '\n' && line.IndexOf('\n') == line.Length - 1);
                cursor = value.Length;
                return line;
            }

            private static T Native<T>(string line) where T : class =>
                JsonSerializer.Deserialize<T>(line, ResultJson) ?? throw Bad();

            private (EvaluatedPaperAction Actual, LedgerAction Receipt, string Line) Apply(PaperAction cmd, Quote q)
            {
                Need(!ended && q.Cut == observed && cmd.Line == observed && q.Audit == raw.Current && q.Clock.Market == data.Participant.MarketScope);
                int i = checked(applies + 1);
                trace("apply", data.Participant.Code, q.Cut, cmd.Id);
                var actual = native.Apply(cmd, i, raw.Current);
                var line = Next();
                var rec = Native<LedgerAction>(line);
                Need(rec is { SchemaVersion: 1, Kind: "action", Outcome: "accepted", OriginalIndex: null, Reason: null } &&
                    rec.Index == i && rec.Line == q.Cut && rec.Id == cmd.Id && rec.Type == cmd.Type && rec.OrderId == cmd.OrderId &&
                    rec.Side == cmd.Side && rec.Units == cmd.Units && rec.QuoteResult == q.Audit.Result && actual.Index == i &&
                    actual.Audit == q.Audit && actual.Action == cmd && actual.Outcome == rec.Outcome && actual.Reason is null);
                return (actual, rec, line);
            }

            private NativeEdge Accept(PaperAction cmd, Quote q, LocalState before, PaperOrder expectedOrder, PaperFill? expectedFill,
                int nextHeld, int nextPaid, Accepted terms, (EvaluatedPaperAction Actual, LedgerAction Receipt, string Line) r)
            {
                var a = r.Actual; var w = r.Receipt;
                Need(a.Filled == (expectedFill is not null) && w.Fill == expectedFill && a.HeldAfter == nextHeld && w.Position == nextHeld &&
                    a.ReservedBuyAfter == expectedOrder.Outstanding && w.Order == expectedOrder &&
                    (cmd.Type == "submit" ? a.UnitCap is not null : a.UnitCap is null));
                var state = native.ReadControlState();
                Need(state.EntryControl == PaperEntryControl.Open && state.HeldUnits == nextHeld &&
                    state.WorkingOrder == (expectedOrder.Outstanding == 0 ? null : expectedOrder));
                applies = a.Index; last = expectedOrder; accepted = terms; held = nextHeld; paid = nextPaid;
                if (expectedFill is not null) fills++;
                return new(data.Participant.Code, q.Cut, cmd.Id, r.Line, before, Read());
            }

            internal NativeEdge Submit(Candidate proposal, Quote q, int qty)
            {
                var before = Read();
                Need(before.ActualAccepted is null && before.Working is null && qty > 0 && q.Audit.EntryDataReady &&
                    proposal.Market == data.Participant.Market && proposal.Owner == data.Participant.Owner &&
                    proposal.RawOwnQuoteLfSha256 == q.Pin && proposal.CohortReceiverOffsetTicks == q.Clock.Receiver &&
                    proposal.AuthorizedPhysicalCut == q.Cut);
                var cmd = new PaperAction(q.Cut, "submit", proposal.NativeSubmitId, proposal.Order.OrderId, "buy", qty);
                var r = Apply(cmd, q);
                var t = new Accepted(proposal.Participant, proposal.Market, proposal.Owner, proposal.Order, proposal.IntentId, r.Receipt.Id,
                    proposal.AuthorityId, proposal.ImmutableLimitCents, qty, q.Cut, q.Clock.Event, q.Clock.Receiver, q.Pin);
                return Accept(cmd, q, before, new(cmd.OrderId, "buy", qty, 0, 0, qty, "open", false), null, 0, 0, t, r);
            }

            internal LifeDecision Own(LifeWire e, Quote q)
            {
                var before = Read();
                var t = before.ActualAccepted;
                var w = before.Working;
                Need(data.Participant.Code == "A" && t is not null && w is not null && e.Participant == t.Participant &&
                    e.Market == t.Market && e.Owner == t.Owner && e.Order == t.Order && e.LinkedIntentId == t.IntentId &&
                    e.LinkedActualSubmitId == t.NativeId && e.LinkedAcceptingPhysicalCut == t.Cut &&
                    e.LinkedAcceptingReceiverOffsetTicks == t.Receiver && e.LinkedAcceptingQuoteLfSha256 == t.RawQuoteLfSha256 &&
                    e.ExpectedImmutableLimitCents == t.LimitCents && e.RawOwnQuoteLfSha256 == q.Pin &&
                    e.EventOffsetTicks == q.Clock.Event && e.ReceiptOffsetTicks == q.Clock.Receiver);
                string kind = e.Domain[(shape.ScopeDomain.Length + 7)..]; // Exact closed prepare shape is Domain + "/owned-" + action.
                PaperOrder expect;
                PaperFill? fill = null;
                int nextHeld = held, nextPaid = paid;
                int? units = null;
                switch (kind)
                {
                    case "requestCancel":
                        Need(actualRequest is null && !w.CancelPending && e.OneShot == true);
                        expect = w with { CancelPending = true };
                        break;
                    case "partial-fill":
                        Need(actualRequest is not null && actualRequest == e.LinkedRequestNativeId && w.CancelPending &&
                            e.EligibleWholeUnits is int && e.EligibleWholeUnits > 0 && e.EligibleWholeUnits < w.Outstanding);
                        if (!q.Audit.EntryDataReady || q.Clock.Event <= t.Receiver || q.Clock.Receiver <= t.Receiver)
                        {
                            Need(Read() == before);
                            return new("fill", "fillQuoteUnavailable", e.EvidenceId, null);
                        }
                        if (!SyntheticBuyGrid.AskPermitted(q.Ask, t.LimitCents))
                            return new("fill", "aboveAcceptedLimit", e.EvidenceId, null);
                        kind = "fill";
                        units = e.EligibleWholeUnits.Value;
                        int u = units.Value;
                        expect = w with { Filled = checked(w.Filled + u), Outstanding = checked(w.Outstanding - u), Lifecycle = "partial" };
                        fill = new(e.NativeActionId, w.OrderId, "buy", u, q.Audit.Quote.Ask);
                        nextHeld = checked(held + u);
                        // No principal is booked until the owned native fill is verified below.
                        break;
                    case "confirmCancel":
                        Need(actualRequest is not null && e.LinkedAcceptedRequestId == actualRequest &&
                            w is { CancelPending: true, Lifecycle: "partial", Outstanding: > 0 });
                        // Confirmation can be valid even on the stale native quote; it reads no price.
                        expect = w with { Canceled = w.Outstanding, Outstanding = 0, Lifecycle = "canceled", CancelPending = false };
                        break;
                    default: throw Bad();
                }
                var cmd = new PaperAction(q.Cut, kind, e.NativeActionId, w.OrderId, null, units);
                var r = Apply(cmd, q);
                if (fill is not null)
                {
                    var actual = r.Receipt.Fill;
                    Need(actual is not null && actual == fill);
                    nextPaid = checked(paid + checked(actual.Units * Cents(actual.Price)));
                }
                var result = Accept(cmd, q, before, expect, fill, nextHeld, nextPaid, t, r);
                if (kind == "requestCancel") actualRequest = r.Receipt.Id;
                return new(kind, "accepted", e.EvidenceId, result);
            }

            internal NativeTerminal Finish()
            {
                Need(!ended && observed == shape.Cuts && raw.Current.Result == QuoteResult.MarketClosed && !raw.MoveNext());
                var result = Read();
                trace("complete", data.Participant.Code, shape.Cuts, null);
                native.Complete(new PaperScenario(data.Tape.Pin, data.Tape.Raw, []), QuoteAge, applies);
                string line = Next();
                var c = Native<LedgerComplete>(line);
                PaperOrder[] roster = sale is {} s ? [last ?? throw Bad(), s] : last is null ? [] : [last];
                Need(c is { SchemaVersion: 1, Kind: "complete", MaxQuoteAgeMs: QuoteAge } && c.QuoteCount == shape.Cuts &&
                    c.QuoteSha256 == data.Tape.Pin && c.ActionCount == applies && c.FillCount == fills && c.Index == applies + 1 &&
                    c.Position == result.Held && c.WorkingOrderId == result.Working?.OrderId && c.Orders.SequenceEqual(roster) && Read() == result);
                ended = true;
                return new(data.Participant.Code, result, line);
            }

            public void Dispose()
            {
                raw.Dispose();
                wire.Dispose();
            }
        }

        private static Funded? AccountReading(Book[] books, int cap, bool current)
        {
            if (!current) return null;
            int paid = 0, working = 0;
            foreach (var b in books)
            {
                var s = b.Read();
                paid = checked(paid + s.ActualPaidCents);
                working = checked(working + s.WorkingCommitmentCents);
            }
            int funded = checked(paid + working);
            Need(funded <= cap);
            return new(paid, working, funded, checked(cap - funded));
        }

        private static Decision Evaluate(Local l, Book book, Candidate p, Quote q, Funded headroom)
        {
            Decision No(string why, int? limit = null, Sizing? size = null, GridView? grid = null, Gates? gates = null) =>
                new(p.Participant, p.IntentId, why, limit, size, grid, gates);
            if (!q.Audit.EntryDataReady) return No("quoteUnavailable", size: new("notEvaluated"));
            var g = ObserveGates(l.Membership, l.Civil, l.Calendar, l.Window, l.Trades, q.Clock);
            var v = new[] { g.Membership.State, g.Calendar.State, g.Prints.State };
            if (v.Any(x => x != "satisfied"))
                return No(v.Contains("rejected") ? "entryEligibilityRejected" : "entryEligibilityUnavailable", size: new("notEvaluated"), gates: g);
            var a = l.Allowances[p.AuthorizedPhysicalCut];
            bool Prior(AllowanceWire e) => e.ReceiptOffsetTicks < q.Clock.Receiver && e.SourceOffsetTicks >= q.Clock.Receiver - AllowanceAge;
            if (!Prior(a.Parts[0]) || a.Limit is not int limit)
                return No("authorizationUnavailable", size: new("notEvaluated"), gates: g);
            if (!a.Parts.Skip(1).All(Prior) || a.Risk is null || a.Stop is null || a.Stress is null ||
                a.Notional is null || a.BuyingPower is null || a.Participation is null)
                return No("evidenceUnavailable", limit, new("unavailable"), gates: g);
            if (a.Stop <= 0 || a.Stop >= q.Ask || a.Stop >= limit)
                return No("invalidStop", limit, new("invalidStop"), gates: g);

            (string Name, BigInteger N, BigInteger D)[] ratios = [
                ("risk", a.Risk.Value, limit - a.Stop.Value + a.Stress.Value),
                ("notional", a.Notional.Value, limit),
                ("buyingPower", a.BuyingPower.Value, limit),
                ("participation", a.Participation.Value, BigInteger.One),
                ("fundedPrincipalRoom", headroom.RoomCents, limit)];
            var s = ExactSizingBounds.Floor(ratios, l.Grid.Step);
            var size = new Sizing("exact", ratios.Select(x => new BoundCell(x.Name, StringN(x.N), StringN(x.D))).ToArray(),
                s.Binders, StringN(s.Rounded));
            if (s.MinimumIsZero) return No("knownZero", limit, size, gates: g);
            if (s.Rounded.IsZero) return No("belowLot", limit, size, gates: g);
            if (s.Rounded > int.MaxValue) return No("outsideNativeRange", limit, size, gates: g);
            if (s.Rounded > NativeCap) return No("nativeUnitCap", limit, size, gates: g);

            var b = book.Read();
            int qty = (int)s.Rounded;
            var m = l.Grid.Measure(qty, limit, q.Ask, checked(b.Held + (b.Working?.Outstanding ?? 0)));
            var agrid = new GridView(qty, limit, m.Nominal, m.AskValued, q.Ask, m.ValidLimitTick, m.ValidQuantityStep, m.MinOk, m.Open,
                m.NativeCapOk, m.CashCapOk, m.AskBelowOrAtLimit);
            string? why = !m.ValidLimitTick ? "offPriceTick" : !m.ValidQuantityStep ? "offQuantityStep" :
                !m.MinOk ? "belowMinimumOrderValue" : !m.NativeCapOk ? "nativeUnitCap" : !m.CashCapOk ? "openingCeiling" :
                !m.AskBelowOrAtLimit ? "askOverSubmittedLimit" : b.Working is not null ? "workingOrderExists" :
                checked(b.ActualPaidCents + b.WorkingCommitmentCents + m.Nominal) > LocalCeiling ? "localPrincipalUnavailable" :
                m.Nominal > headroom.RoomCents ? "fundedPrincipalInsufficient" : null;
            if (why is not null) return No(why, limit, size, agrid, g);
            var submitted = book.Submit(p, q, qty);
            Need(submitted.Before == b && submitted.After.WorkingCommitmentCents == m.Nominal &&
                submitted.After.ActualPaidCents == b.ActualPaidCents && submitted.After.Held == b.Held);
            return new(p.Participant, p.IntentId, "admitted", limit, size, agrid, g, submitted);
        }

        private static Report Execute(string[] args, bool enroll, Action<string, string?, int, string?> trace)
        {
            var input = Prepare(args, enroll); // Every enrolled and rebound physical role is resolved before either native object.
            using var a = new Book(input.Books[0], trace);
            using var b = new Book(input.Books[1], trace);
            Book[] books = [a, b];
            bool current = true;
            int cap = input.Opening.MaximumFundedPrincipalCents;
            var consumed = new Dictionary<string, (Candidate Input, Decision? Prior)>(StringComparer.Ordinal);
            var output = new List<Frame>(CutCount);
            foreach (var f in input.Cuts)
            {
                Quote[] quotes = [a.Observe(f.Physical), b.Observe(f.Physical)];
                Need(quotes.All(q => q.Clock.Receiver == f.Receiver));
                if (input.Loss is { } loss && loss.PhysicalCut == f.Physical)
                {
                    Need(current && loss.ReceiptOffsetTicks < f.Receiver);
                    current = false;
                    trace("portfolioUnavailable", null, f.Physical, loss.ObservationId);
                }
                var before = AccountReading(books, cap, current);
                LifeDecision? life = f.Lifecycle is null ? null : a.Own(f.Lifecycle, quotes[0]);
                var after = AccountReading(books, cap, current);
                Decision? next = null;
                if (f.Proposal is { } p)
                {
                    trace("consume", p.Participant, f.Physical, p.IntentId);
                    Need(consumed.TryAdd(p.IntentId, (p, null)));
                    if (after is not null)
                    {
                        int j = p.Participant == "A" ? 0 : 1;
                        trace("evaluate", p.Participant, f.Physical, p.IntentId);
                        next = Evaluate(input.Books[j], books[j], p, quotes[j], after);
                    }
                    else next = new(p.Participant, p.IntentId, "globalUnavailable");
                    consumed[p.IntentId] = (p, next);
                }
                ReplayDisposition? replay = null;
                if (f.Replay is { } repeat)
                {
                    Need(consumed.TryGetValue(repeat.Candidate.IntentId, out var old) && old.Input == repeat.Candidate && old.Prior is not null);
                    trace("replay", old.Input.Participant, f.Physical, old.Input.IntentId);
                    replay = new(old.Input.IntentId, repeat.OriginalPhysicalCut, old.Prior.Disposition);
                }
                var final = AccountReading(books, cap, current);
                if (next?.Edge is null) Need(final == after);
                if (life?.Edge is null) Need(before == after);
                var views = quotes.Select((q, i) => new ObservedBook(input.Books[i].Participant.Code,
                    new(q.Audit.Result.ToString(), q.Clock.Event, q.Clock.Receiver, q.Bid, q.Ask, q.Pin), books[i].Read())).ToArray();
                output.Add(new(f.Physical, f.Receiver, f.Terminal, current ? "known" : "unavailable", before, life, after, next,
                    replay, final, views));
            }
            NativeTerminal[] terminal = [a.Finish(), b.Finish()];
            var ending = AccountReading(books, cap, current);
            Need(ending == output[^1].Final && consumed.Count == input.Cuts.Count(c => c.Proposal is not null));
            return new(1, Domain + "/result", input.Profile, Scope, true, false, cap, output.ToArray(), terminal, ending);
        }

        private static string EvaluateText(string[] args, bool enroll, Action<string, string?, int, string?> trace) =>
            JsonSerializer.Serialize(Execute(args, enroll, trace), ResultJson) + "\n";

        internal static int Run(string[] args)
        {
            string report;
            try
            {
                report = EvaluateText(args, true, static (_, _, _, _) => { });
            }
            catch (Exception e) when (e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException
                or OverflowException or KeyNotFoundException or FormatException or NotSupportedException or System.Security.SecurityException)
            {
                Console.Error.Write(RefusalText + "\n");
                return 2;
            }
            Console.Out.Write(report);
            return 0;
        }
    }
}
