using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.PrivateSizing;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class SharedBudget
    {
        internal const string RefusalText = "Invalid sealed synthetic shared-budget sizing evidence.";
        private sealed record Accepted(string Participant, MarketIdentity Market, OwnerIdentity Owner, string IntentId,
            OrderVersion Order, string ActualSubmitId, string AuthorityId, int Units, int ImmutableLimitCents,
            int PhysicalCut, long EventOffsetTicks, long ReceiptOffsetTicks, string QuoteLfSha256);
        private sealed record CurrentBook(int HeldUnits, PaperOrder? Working, Accepted? AcceptedTerms, int CommittedCents);
        private sealed record Budget(int CommittedCents, int RemainingCents);
        private sealed record NativeAction(int SchemaVersion, string Kind, int Index, long Line, QuoteResult QuoteResult,
            string Type, string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason,
            int? OriginalIndex, PaperFill? Fill, PaperOrder? Order, int Position);
        private sealed record NativeCompletion(int SchemaVersion, string Kind, int Index, string QuoteSha256,
            int MaxQuoteAgeMs, int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId, PaperOrder[] Orders);
        private sealed record NativeEdge(string Participant, int Index, int PhysicalCut, string NativeSubmitId,
            int HeldUnits, int ReservedBuyUnits, PaperOrder Order, string LedgerLine);
        private sealed record Decision(string Participant, string IntentId, string Disposition, Budget? BudgetBefore,
            Budget? BudgetAfter, int? ApprovedLimitCents = null, Sizing? Arithmetic = null, Gates? Gates = null,
            GridView? Grid = null, Accepted? AcceptedTerms = null, NativeEdge? Native = null);
        private sealed record Replayed(string Participant, string IntentId, int OriginalCut, string OriginalDisposition);
        private sealed record BookView(string Participant, QuoteView Quote, CurrentBook Current);
        private sealed record CutView(int PhysicalCut, long ReceiverOffsetTicks, bool Terminal, BookView[]? Books,
            string[] FirstArrival, Decision[] Decisions, Replayed[] Replays, Budget? Snapshot);
        private sealed record Finished(string Participant, CurrentBook Current, string NativeCompleteLine);
        private sealed record Report(int SchemaVersion, string Domain, string Profile, bool SyntheticOnly,
            bool ExecutionAuthority, PortfolioKey Portfolio, string BudgetStatus, int AuthorizedCeilingCents,
            CutView[] Cuts, Budget? FinalBudget, Finished[]? NativeBooks);

        private static QuoteView Show(Quote q) =>
            new(q.Audit.Result.ToString(), q.Clock.Event, q.Clock.Receiver, q.Bid, q.Ask, q.Pin);

        private sealed class Book : IDisposable
        {
            private readonly Local data;
            private readonly Action<string, string?, int, string?> edge;
            private readonly StringWriter wire = new(CultureInfo.InvariantCulture);
            private readonly PaperOrderProcessor processor;
            private readonly IEnumerator<QuoteAudit> physical;
            private int cuts, cursor, applies;
            private bool ended;
            private Accepted? terms;

            internal Book(Local data, Action<string, string?, int, string?> edge)
            {
                this.data = data;
                this.edge = edge;
                int cap = data.Participant.OrderGrid.NativePotentialCapUnits;
                edge("construct", data.Participant.Code, 0, null);
                processor = new(new PaperLedger(wire), cap);
                physical = new QuoteReplayReader(Age).Read(data.Quotes.Raw).GetEnumerator();
                Need(Read() == new CurrentBook(0, null, null, 0));
            }

            internal Quote Observe(int physicalCut)
            {
                Need(!ended && physicalCut == cuts + 1 && physicalCut <= Count);
                edge("quote", data.Participant.Code, physicalCut, null);
                Need(physical.MoveNext());
                var row = data.Quotes.Audit[physicalCut - 1];
                Need(physical.Current == row.Audit);
                cuts = physicalCut;
                return row;
            }

            internal CurrentBook Read()
            {
                var state = processor.ReadControlState();
                Need(state is { EntryControl: PaperEntryControl.Open, HeldUnits: 0 });
                if (state.WorkingOrder is not { } order)
                {
                    Need(terms is null);
                    return new(state.HeldUnits, null, null, 0);
                }
                var t = terms;
                Need(t is not null && t.Participant == data.Participant.Code && t.Market == data.Participant.Market &&
                    t.Owner == data.Participant.Owner && t.Order.OrderId == order.OrderId && t.Units == order.Original &&
                    order is { Side: "buy", Lifecycle: "open", CancelPending: false, Filled: 0, Canceled: 0, Outstanding: > 0 } &&
                    order.Outstanding == order.Original && order.Outstanding <= data.Participant.OrderGrid.NativePotentialCapUnits);
                int reserved = checked(order.Outstanding * t.ImmutableLimitCents * data.Participant.OrderGrid.Multiplier);
                Need(reserved <= data.Participant.FictionalLocalOpeningCents);
                return new(state.HeldUnits, order, t, reserved);
            }

            internal NativeEdge Submit(Quote q, Candidate p, int size)
            {
                Need(!ended && cuts == 2 && q == data.Quotes.Audit[cuts - 1] && p == data.Candidate &&
                    size > 0 && Read().Working is null && q.Audit.EntryDataReady);
                var command = new PaperAction(q.Cut, "submit", p.NativeSubmitId, p.Order.OrderId, p.Side, size);
                int index = checked(applies + 1);
                edge("apply", data.Participant.Code, q.Cut, command.Id);
                var actual = processor.Apply(command, index, physical.Current);
                string line = Next();
                var row = Decode<NativeAction>(line);
                var expected = new PaperOrder(command.OrderId, "buy", size, 0, 0, size, "open", false);
                var state = processor.ReadControlState();
                Need(row is { SchemaVersion: 1, Kind: "action", Type: "submit", Side: "buy", Outcome: "accepted",
                        Reason: null, OriginalIndex: null, Fill: null, Position: 0 } &&
                    row.Index == index && row.Line == q.Cut && row.Id == command.Id && row.OrderId == command.OrderId &&
                    row.Units == size && row.QuoteResult == q.Audit.Result && row.Order == expected &&
                    actual is { Outcome: "accepted", Reason: null, Filled: false, HeldAfter: 0, UnitCap: not null } &&
                    actual.Index == index && actual.Action == command && actual.ReservedBuyAfter == expected.Outstanding &&
                    actual.Audit == q.Audit && state is { EntryControl: PaperEntryControl.Open, HeldUnits: 0 } &&
                    state.WorkingOrder == expected);
                // Bind private terms only after both the accepting raw receipt and actual own live working order agree.
                terms = new(p.Participant, p.Market, p.Owner, p.IntentId, p.Order, row.Id, p.AuthorityId, size,
                    p.ImmutableLimitCents, q.Cut, q.Clock.Event, q.Clock.Receiver, q.Pin);
                applies = index;
                Need(Read().AcceptedTerms == terms);
                return new(p.Participant, index, q.Cut, row.Id, state.HeldUnits, actual.ReservedBuyAfter, expected, line);
            }

            internal Finished Finish()
            {
                Need(!ended && cuts == Count && physical.Current.Result == QuoteResult.MarketClosed && !physical.MoveNext());
                var state = Read();
                edge("complete", data.Participant.Code, Count, null);
                processor.Complete(new PaperScenario(data.Quotes.Pin, data.Quotes.Raw, []), Age, applies);
                string line = Next();
                var c = Decode<NativeCompletion>(line);
                PaperOrder[] roster = state.Working is null ? [] : [state.Working];
                Need(c is { SchemaVersion: 1, Kind: "complete", Position: 0, FillCount: 0, MaxQuoteAgeMs: Age, QuoteCount: Count } &&
                    c.QuoteSha256 == data.Quotes.Pin && c.ActionCount == applies && c.Index == applies + 1 &&
                    c.WorkingOrderId == state.Working?.OrderId && c.Orders.SequenceEqual(roster) && Read() == state);
                ended = true;
                return new(data.Participant.Code, state, line);
            }

            private string Next()
            {
                string wireNow = wire.ToString();
                var row = wireNow[cursor..];
                Need(row.Length > 1 && row[^1] == '\n' && row.IndexOf('\n') == row.Length - 1);
                cursor = wireNow.Length;
                return row;
            }

            private static T Decode<T>(string line) where T : class =>
                JsonSerializer.Deserialize<T>(line, ResultJson) ?? throw Bad();

            public void Dispose()
            {
                physical.Dispose();
                wire.Dispose();
            }
        }

        private static Budget Current(int maximum, Book[] books)
        {
            int committed = 0;
            foreach (var book in books)
                committed = checked(committed + book.Read().CommittedCents);
            Need(committed <= maximum);
            return new(committed, checked(maximum - committed));
        }

        private static bool Current(AllowanceWire evidence, long receiver) =>
            evidence.ReceiptOffsetTicks < receiver && evidence.SourceOffsetTicks >= receiver - AllowanceAge;

        private static Decision Evaluate(int limitCents, Book[] books, int i, Local inputs, Quote q)
        {
            var proposal = inputs.Candidate;
            var before = Current(limitCents, books);
            var book = books[i];
            var state = book.Read();
            Decision Refuse(string reason, int? limit = null, Sizing? sizing = null, Gates? g = null, GridView? grid = null)
            {
                Need(Current(limitCents, books) == before && book.Read() == state);
                return new(proposal.Participant, proposal.IntentId, reason, before, before, limit, sizing, g, grid);
            }

            if (!q.Audit.EntryDataReady)
                return Refuse("quoteUnavailable", sizing: new("notEvaluated"));

            var gates = ObserveGates(inputs.Membership, inputs.Civil, inputs.Calendar, inputs.Window, inputs.Trade, q.Clock);
            var verdicts = new[] { gates.Membership.State, gates.Calendar.State, gates.Prints.State };
            if (verdicts.Any(v => v != "satisfied"))
                return Refuse(verdicts.Contains("rejected") ? "entryEligibilityRejected" : "entryEligibilityUnavailable",
                    sizing: new("notEvaluated"), g: gates);

            var f = inputs.Funds;
            if (!Current(f.Evidence[0], q.Clock.Receiver) || f.Limit is not int limit)
                return Refuse("authorizationUnavailable", sizing: new("notEvaluated"), g: gates);
            if (!f.Evidence.Skip(1).All(e => Current(e, q.Clock.Receiver)) || f.Risk is null || f.Stop is null ||
                f.Stress is null || f.Notional is null || f.BuyingPower is null || f.Participation is null)
                return Refuse("evidenceUnavailable", limit, new("unavailable"), gates);
            if (f.Stop <= 0 || f.Stop >= q.Ask || f.Stop >= limit)
                return Refuse("invalidStop", limit, new("invalidStop"), gates);

            (string Name, BigInteger N, BigInteger D)[] ratios =
            [
                ("risk", f.Risk.Value, limit - f.Stop.Value + f.Stress.Value),
                ("notional", f.Notional.Value, limit),
                ("buyingPower", f.BuyingPower.Value, limit),
                ("participation", f.Participation.Value, BigInteger.One),
                ("sharedWorkingBudget", before.RemainingCents, limit)
            ];
            var result = ExactSizingBounds.Floor(ratios, inputs.Grid.Step);
            var size = new Sizing("exact",
                ratios.Select(t => new BoundCell(t.Name, StringN(t.N), StringN(t.D))).ToArray(),
                result.Binders, StringN(result.Rounded));
            if (result.MinimumIsZero) return Refuse("knownZero", limit, size, gates);
            if (result.Rounded.IsZero) return Refuse("belowLot", limit, size, gates);
            if (result.Rounded > int.MaxValue) return Refuse("outsideNativeRange", limit, size, gates);
            if (result.Rounded > inputs.Grid.PotentialCap) return Refuse("nativeUnitCap", limit, size, gates);

            int units = (int)result.Rounded;
            var m = inputs.Grid.Measure(units, limit, q.Ask, checked(state.HeldUnits + (state.Working?.Outstanding ?? 0)));
            var view = new GridView(units, limit, m.Nominal, m.AskValued, q.Ask, m.ValidLimitTick,
                m.ValidQuantityStep, m.MinOk, m.Open, m.NativeCapOk, m.CashCapOk, m.AskBelowOrAtLimit);
            string? denied = !m.ValidLimitTick ? "offPriceTick" : !m.ValidQuantityStep ? "offQuantityStep" :
                !m.MinOk ? "belowMinimumOrderValue" : !m.NativeCapOk ? "nativeUnitCap" :
                !m.CashCapOk ? "openingCeiling" : !m.AskBelowOrAtLimit ? "askOverSubmittedLimit" :
                state.Working is not null ? "workingOrderExists" :
                m.Nominal > before.RemainingCents ? "sharedWorkingBudgetInsufficient" : null;
            if (denied is not null) return Refuse(denied, limit, size, gates, view);
            var accepted = book.Submit(q, proposal, units);
            var after = Current(limitCents, books);
            var currentBook = book.Read();
            Need(currentBook.AcceptedTerms is not null && after.CommittedCents == checked(before.CommittedCents + currentBook.CommittedCents) &&
                currentBook.CommittedCents == m.Nominal && accepted.ReservedBuyUnits == currentBook.Working?.Outstanding);
            return new(proposal.Participant, proposal.IntentId, "admitted", before, after, limit, size, gates, view,
                currentBook.AcceptedTerms, accepted);
        }

        private static string EvaluateText(string[] args, bool enroll, Action<string, string?, int, string?> edge) =>
            JsonSerializer.Serialize(Execute(args, enroll, edge), ResultJson) + "\n";

        private static Report Execute(string[] args, bool enroll, Action<string, string?, int, string?> edge)
        {
            var inputs = Prepare(args, enroll);
            var a = inputs.Opening;
            string readiness = a.ClosedRoster is null ? "rosterUnknown" : a.Opening is null ? "openingUnknown" : "known";
            int maximum = a.MaximumWorkingBuyCommitmentCents;
            bool known = readiness == "known";
            using var first = known ? new Book(inputs.Ranked[0], edge) : null;
            using var second = known ? new Book(inputs.Ranked[1], edge) : null;
            Book[]? books = first is not null && second is not null ? [first, second] : null;
            var consumed = new Dictionary<string, Decision>(StringComparer.Ordinal);
            var cuts = new List<CutView>(Count);
            foreach (var f in inputs.Frontiers)
            {
                int cut = f.PhysicalCut;
                Quote[]? current = books?.Select(book => book.Observe(cut)).ToArray();
                Budget? start = books is not null ? Current(maximum, books) : null;
                Decision[] decisions = [];
                Replayed[] repeats = [];
                if (cut == 2)
                {
                    foreach (var item in inputs.Ranked)
                    {
                        var p = item.Candidate;
                        edge("consume", p.Participant, cut, p.IntentId);
                        Need(consumed.TryAdd(p.IntentId, new(p.Participant, p.IntentId, "pending", null, null)));
                    }
                    decisions = inputs.Ranked.Select((item, index) =>
                    {
                        var p = item.Candidate;
                        Decision d;
                        if (books is null || current is null)
                            d = new(p.Participant, p.IntentId, readiness, null, null);
                        else
                        {
                            edge("evaluate", p.Participant, cut, p.IntentId);
                            d = Evaluate(maximum, books, index, item, current[index]);
                        }
                        consumed[p.IntentId] = d;
                        return d;
                    }).ToArray();
                }
                else if (cut == 3)
                {
                    repeats = inputs.RepeatArrival.Select(participant =>
                    {
                        var p = inputs.Ranked.Single(row => row.Participant.Code == participant).Candidate;
                        var d = consumed[p.IntentId];
                        Need(d.Participant == participant && d.Disposition != "pending");
                        edge("replay", participant, cut, p.IntentId);
                        return new Replayed(participant, p.IntentId, 2, d.Disposition);
                    }).ToArray();
                }
                var end = books is null ? null : Current(maximum, books);
                if (cut != 2) Need(start == end);
                BookView[]? visible = books is not null && current is not null ? books.Select((book, i) =>
                    new BookView(inputs.Ranked[i].Participant.Code, Show(current[i]), book.Read())).ToArray() : null;
                cuts.Add(new(cut, f.DecisionReceiptOffsetTicks, f.Terminal, visible,
                    cut == 2 ? inputs.FirstArrival : [], decisions, repeats, end));
            }
            Finished[]? finished = books?.Select(book => book.Finish()).ToArray();
            var final = books is null ? null : Current(maximum, books);
            Need(consumed.Count == inputs.Ranked.Length && final == cuts[^1].Snapshot);
            return new(1, Domain + "/result", inputs.Profile, true, false, Portfolio, readiness, maximum,
                cuts.ToArray(), final, finished);
        }

        internal static int Run(string[] args)
        {
            string output;
            try
            {
                output = EvaluateText(args, true, static (_, _, _, _) => { });
            }
            catch (Exception e) when (e is ArgumentException or IOException or InvalidDataException or JsonException
                or InvalidOperationException or KeyNotFoundException or OverflowException or FormatException
                or NotSupportedException or System.Security.SecurityException)
            {
                Console.Error.Write(RefusalText + "\n");
                return 2;
            }
            Console.Out.Write(output);
            return 0;
        }
    }
}
