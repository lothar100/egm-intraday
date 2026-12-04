namespace Egm.Omarchy.Preview;

internal sealed partial class PaperHourMode
{
    // Stable native keys are not input permissions. Only the frame-local
    // handle returned to the renderer can select a visible key.
    internal sealed record ChartActivityScope(string Key, string PlotStatus, string Source, string Instrument,
        string InputQuoteSha256, string ReceiptSha256, string? OwnerRunId);
    internal sealed record ChartEventKey(string OwnerRunId, string ChartKey, int Cut, int PhysicalLine,
        string RawQuoteSha256, string Owner, string ActionId, int NativeActionIndex);
    internal sealed record ChartOrderKey(string OwnerRunId, string Owner, string OrderId);
    internal sealed class ChartFrameHandle(long generation, int cut, string rawQuoteSha256, ChartActivityScope scope)
    {
        public long Generation { get; } = generation;
        public int Cut { get; } = cut;
        public string RawQuoteSha256 { get; } = rawQuoteSha256;
        public ChartActivityScope Scope { get; } = scope;
    }

    internal readonly record struct ChartPointEvidence(int Cut, long Sequence, decimal Bid, decimal Ask);
    internal sealed record ChartWork(string Owner, string OrderId, string Side, int Leaves, bool CancelPending);
    internal sealed record ChartOwnerHolding(string Owner, int HeldUnits);
    internal sealed record ChartBook(int HeldUnits, int ReservedBuyUnits, ChartWork? Working,
        IReadOnlyList<ChartOwnerHolding> OwnerHoldings);
    internal sealed record ChartCap(int HeldBefore, int ReservedBuyBefore, int Limit, int RequestedUnits, bool Passed);
    // A rail event deliberately has no price or price-space Y.
    internal sealed record ChartRailEvent(ChartEventKey Key, long QuoteSequence, decimal X, string QuoteStatus,
        string Kind, string? Reason, string RecordedOrderId, string? PlannedSide, int? PlannedUnits,
        ChartOrderKey? AcceptedOrder, ChartCap? NativeCap, ChartBook BookBefore, ChartBook BookAfter, string Label);
    internal sealed record ChartPriceMark(ChartEventKey Key, long QuoteSequence, string Side, string ExecutableSide,
        int Units, decimal Price, decimal X, decimal Y, string Label);
    internal sealed record ChartOrderStep(ChartEventKey Key, string Kind, bool EarlierThanPlot,
        ChartWork? TargetBefore, ChartWork? TargetAfter);
    internal sealed record ChartOrderAtDisplay(ChartOrderKey Target, string State, ChartWork? TargetWorking,
        IReadOnlyList<ChartOrderStep> History);
    internal sealed record ChartEventInspection(ChartRailEvent Event, ChartPriceMark? Fill,
        ChartOrderAtDisplay? AcceptedOrder, ChartBook DisplayBook);
    internal sealed record ChartActivityFrame(ChartFrameHandle Handle, int FirstCut, string CurrentQuoteStatus,
        RecordedQuotePlot? Plot, IReadOnlyList<ChartRailEvent> Events, IReadOnlyList<ChartPriceMark> Marks,
        ChartEventInspection? Inspection);

    // The owner of the actual chart calls Show with the exact frame it is
    // presenting. This state machine neither builds another plot/frame nor
    // owns a clock, data source, preferences or trade authority.
    private sealed class ChartActivity(PaperHourMode hour, Ownership ownership)
    {
        private ChartActivityFrame? shown;
        private ChartEventKey? selection;
        private long generation;
        internal ChartActivityFrame? Current => shown;

        internal ChartActivityFrame Show(NativeWindowPlan frame, SymbolExplorer? explorer, bool restart = false)
        {
            int cut = frame.Cursor.Revision ?? -1;
            Require(cut is >= 0 and <= HourPlayback.Last);
            var actual = hour.report.Cuts[cut];
            Require(frame is { SchemaVersion: 1, Kind: "omarchySyntheticPaperHour" } &&
                frame.SelectedRunId == hour.run &&
                frame.Cursor == new PresentedCursor("syntheticSessionCut", hour.run, "hour-v1", cut, actual.RawQuoteSha256));
            var chart = frame.InitialWindows.Single(x => x.Role == "explorer");
            var plot = chart.RecordedQuotes;
            int left = Math.Max(0, cut - 59);
            string key = explorer?.Selected ?? SymbolExplorer.TestKey;
            bool isTest = key == SymbolExplorer.TestKey;
            ChartActivityScope scope;
            string quoteStatus;
            IReadOnlyList<ChartRailEvent> events;
            IReadOnlyList<ChartPriceMark> marks;
            if (isTest)
            {
                scope = new(key, "verifiedRollingSyntheticHour", hour.report.Source, hour.report.Symbol,
                    hour.run, ReportSha, ownership.RunId);
                quoteStatus = actual.QuoteStatus;
                var ready = hour.report.Cuts[left..(cut + 1)].Where(row => row.QuoteStatus == "ready")
                    .Select(row => new ChartPointEvidence(row.Index, row.Sequence, row.Bid!.Value, row.Ask!.Value)).ToArray();
                var points = ValidateActivityPlot(plot, scope, left, cut, hour.report.AgeMs, "executable bid/ask", ready);
                var rail = new List<ChartRailEvent>();
                var prices = new List<ChartPriceMark>();
                for (int i = left; i <= cut; i++)
                {
                    foreach (var attempt in ownership.Cuts[i].Attempts)
                    {
                        var row = Event(ownership, attempt, X(i, left, cut));
                        rail.Add(row);
                        if (attempt.Fill is { } fill)
                        {
                            Require(row.Kind == "acceptedFill" && points.ContainsKey(i));
                            var point = points[i];
                            bool buy = fill.Side == "buy";
                            Require(fill.Side is "buy" or "sell" && fill.Price == (buy ? point.Ask : point.Bid) &&
                                row.X == point.X && row.QuoteSequence == point.Sequence);
                            string side = buy ? "Ask" : "Bid";
                            prices.Add(new(row.Key, point.Sequence, fill.Side, side, fill.Units, fill.Price,
                                point.X, buy ? point.AskY : point.BidY, FormattableString.Invariant(
                                    $"{OwnerName(attempt.Owner)}: simulated {fill.Side} {fill.Units} at {side} {fill.Price:F2}.")));
                        }
                    }
                }
                events = rail.AsReadOnly();
                marks = prices.AsReadOnly();
            }
            else
            {
                var companion = explorer!.DescribeSelectedCompanion(cut, left);
                scope = new(key, "verifiedExplorerFictionalTrack", companion.Source, companion.Instrument,
                    hour.run, companion.ReceiptSha256, null);
                quoteStatus = companion.CurrentQuoteStatus;
                ValidateActivityPlot(plot, scope, left, cut, 250, "fictional bid/ask", companion.ReadyPoints);
                events = Array.Empty<ChartRailEvent>();
                marks = Array.Empty<ChartPriceMark>();
            }

            var nextSelection = selection;
            if (restart || shown is null || scope != shown.Handle.Scope || cut < shown.Handle.Cut ||
                !events.Any(e => e.Key == nextSelection))
                nextSelection = null;
            long nextGeneration = checked(generation + 1);
            var view = new ChartActivityFrame(new(nextGeneration, cut, actual.RawQuoteSha256, scope), left,
                quoteStatus, plot, events, marks, null);
            if (nextSelection is not null)
                view = view with { Inspection = Inspect(view, events.Single(e => e.Key == nextSelection)) };
            // No state is installed until the supplied authoritative frame and
            // its scopes/prices/selection all pass.
            generation = nextGeneration;
            selection = nextSelection;
            shown = view;
            return view;
        }

        internal bool TrySelect(ChartFrameHandle handle, ChartEventKey key)
        {
            var view = shown;
            if (view is null || !ReferenceEquals(view.Handle, handle) ||
                view.Events.SingleOrDefault(row => row.Key == key) is not { } found)
                return false;
            var detail = Inspect(view, found);
            selection = key;
            shown = view with { Inspection = detail };
            return true;
        }

        internal bool TryClearSelection(ChartFrameHandle handle,ChartEventKey key)
        {
            var view=shown;
            if (view is null || !ReferenceEquals(view.Handle,handle) ||
                selection!=key || view.Inspection?.Event.Key!=key)
                return false;
            selection=null;
            shown=view with { Inspection=null };
            return true;
        }

        private ChartEventInspection Inspect(ChartActivityFrame frame, ChartRailEvent picked)
        {
            var display = Book(ownership.Cuts[frame.Handle.Cut]);
            ChartOrderAtDisplay? lineage = null;
            if (picked.AcceptedOrder is { } order)
            {
                var steps = new List<ChartOrderStep>();
                for (int i = 0; i <= frame.Handle.Cut; i++)
                {
                    foreach (var a in ownership.Cuts[i].Attempts)
                    {
                        if (a.Outcome != "accepted" || a.Owner != order.Owner || a.OrderId != order.OrderId) continue;
                        var row = Event(ownership, a, 0);
                        steps.Add(new(row.Key, row.Kind, i < frame.FirstCut, Target(row.BookBefore.Working, order),
                            Target(row.BookAfter.Working, order)));
                    }
                }
                Require(steps.Count > 0 && steps[0].Kind == "submitAccepted");
                var target = Target(display.Working, order);
                var last = steps[^1];
                string state = target is not null ? target.CancelPending ? "cancelPending" : "working" :
                    last.Kind switch
                    {
                        "cancelConfirmed" => "canceled",
                        "acceptedFill" => "filled",
                        _ => throw new InvalidDataException("Unverified recorded order lifecycle.")
                    };
                lineage = new(order, state, target, steps.AsReadOnly());
            }
            return new(picked, frame.Marks.SingleOrDefault(mark => mark.Key == picked.Key), lineage, display);
        }

        private ChartRailEvent Event(Ownership owned, OwnerAttempt a, decimal x)
        {
            var at = owned.Cuts[a.Cut];
            var rawCut = hour.report.Cuts[a.Cut];
            var original = rawCut.Actions.Single();
            var key = new ChartEventKey(owned.RunId, SymbolExplorer.TestKey, a.Cut, checked((int)a.PhysicalLine),
                at.QuoteSha256, a.Owner, a.Id, a.Index);
            var before = Book(a.Cut == 0 ? null : owned.Cuts[a.Cut - 1]);
            var after = Book(at);
            var order = a.Outcome == "accepted" ? new ChartOrderKey(owned.RunId, a.Owner, a.OrderId) : null;
            string kind = (a.Outcome, a.Type, a.Fill is not null) switch
            {
                ("accepted", "submit", false) => "submitAccepted",
                ("accepted", "requestCancel", false) => "cancelRequested",
                ("accepted", "confirmCancel", false) => "cancelConfirmed",
                ("accepted", "fill", true) => "acceptedFill",
                ("rejected", _, false) => "nativeRejected",
                _ => throw new InvalidDataException("Unknown native chart action.")
            };
            var cap = a.NativeCap is { } c
                ? new ChartCap(c.HeldBefore, c.ReservedBuyBefore, c.Cap,
                    original.Units ?? throw new InvalidDataException("Missing captured cap request."), c.Passed)
                : null;
            string note = kind switch
            {
                "submitAccepted" => "Simulated submit accepted; no fill",
                "cancelRequested" => "Cancellation requested; remaining leaves not released",
                "cancelConfirmed" => "Cancellation confirmed; only remaining leaves released",
                "acceptedFill" => "Accepted simulated fill; see exact fill mark",
                _ => a.Reason switch
                {
                    "potentialUnitCap" => "Native shared cap blocked the buy; no order",
                    "workingOrderExists" => "Native working slot blocked the order; cap not evaluated",
                    "quoteNotReady" => "Native quote gate refused the attempt; no price mark",
                    _ => throw new InvalidDataException("Unknown recorded rejection.")
                }
            };
            string label = $"{OwnerName(a.Owner)} · {a.Id} / {a.OrderId} · {note}.";
            return new(key, rawCut.Sequence, x, at.QuoteStatus, kind, a.Reason, a.OrderId,
                original.Side, original.Units, order, cap, before, after, label);
        }

        private static ChartWork? Target(ChartWork? working, ChartOrderKey key) =>
            working is not null && working.Owner == key.Owner && working.OrderId == key.OrderId ? working : null;

        private static ChartBook Book(OwnerCut? cut)
        {
            if (cut is null) return new(0, 0, null, Array.Empty<ChartOwnerHolding>());
            var work = cut.Working;
            return new(cut.Owners.Sum(owner => owner.HeldUnits), work?.Side == "buy" ? work.Leaves : 0,
                work is null ? null : new(work.Owner, work.OrderId, work.Side, work.Leaves, work.CancelPending),
                Array.AsReadOnly(cut.Owners.Select(owner => new ChartOwnerHolding(owner.Key, owner.HeldUnits)).ToArray()));
        }

        private static string OwnerName(string owner) => owner switch
        {
            "momentum" => "Momentum Watch",
            "range" => "Range Guard",
            _ => throw new InvalidDataException("Unknown chart activity owner.")
        };
    }

    private static decimal X(int cut, int left, int right) => right == left ? .5m : (cut - left) / (decimal)(right - left);

    // Verify the supplied plot against actual captured Ready observations,
    // for both TEST and the selected companion. Use the supplied points as-is.
    // This does not create a plot, substitute points or read a second source.
    private static Dictionary<int, RecordedQuotePoint> ValidateActivityPlot(RecordedQuotePlot? plot, ChartActivityScope scope,
        int left, int cut, int age, string verticalAxis, ChartPointEvidence[] ready)
    {
        Require((plot is not null) == (ready.Length != 0));
        var points = new Dictionary<int, RecordedQuotePoint>();
        if (plot is null) return points;
        var low = ready.Min(row => row.Bid);
        var high = ready.Max(row => row.Ask);
        if (high == low) high += .01m;
        Require(plot.Status == scope.PlotStatus && plot.Source == scope.Source && plot.Instrument == scope.Instrument &&
            plot.InputQuoteSha256 == scope.InputQuoteSha256 && plot.ReceiptSha256 == scope.ReceiptSha256 &&
            plot.FirstLine == left + 1 && plot.LastLine == cut + 1 &&
            plot.ArchiveMarkers is null && plot.QuoteClock is null &&
            plot.ReadyCount == ready.Length && plot.MinPrice == low && plot.MaxPrice == high &&
            plot.MaxQuoteAgeMs == age && plot.Rows.Length == 0 &&
            plot.HorizontalAxis == "fixture time" && plot.VerticalAxis == verticalAxis &&
            plot.BidStyle == "solid/filled" && plot.AskStyle == "dashed/hollow");
        int i = 0;
        foreach (var segment in plot.Segments)
        {
            Require(segment.Points.Length > 0);
            int? previous = null;
            foreach (var point in segment.Points)
            {
                Require(i < ready.Length);
                var actual = ready[i];
                bool consecutive = i != 0 && ready[i - 1].Cut + 1 == actual.Cut;
                Require(consecutive == previous.HasValue &&
                    (!previous.HasValue || previous.Value + 1 == actual.Cut));
                Require(point.Line == actual.Cut + 1 && point.Sequence == actual.Sequence &&
                    point.Bid == actual.Bid && point.Ask == actual.Ask && point.X == X(actual.Cut, left, cut) &&
                    point.BidY == (high - actual.Bid) / (high - low) &&
                    point.AskY == (high - actual.Ask) / (high - low));
                points.Add(actual.Cut, point);
                previous = actual.Cut;
                i++;
            }
        }
        Require(i == ready.Length);
        return points;
    }
}
