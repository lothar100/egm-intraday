using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed class CurrentExplorerHistory
{
    internal const string Run = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747";
    internal const string Epoch = "incremental-fixture-epoch";
    private const string Quote = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string Scenario = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee";
    private const string FrameSha = "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae";
    private const string ReceiptSha = "4a4419b47c39a326be597bc1549f073593812cdbbcb23dfe04888a22292e108c";
    private const string ClockSha = "6f8b8c27ae81f288c491907b571e6e332631931f2ef53c7f1feb8cd2d3302e28";
    private const int FrameCount = 13;
    private sealed record PriceCut(RecordedQuotePlot Plot, string Caption);
    private readonly SnapshotFrame[] frames;
    private readonly IReadOnlyDictionary<int, PriceCut> cuts;
    private readonly (RecordedQuoteReceipt Tape, RecordedQuoteClock Clock)? jointProof;

    private CurrentExplorerHistory(SnapshotFrame[] frames, IReadOnlyDictionary<int, PriceCut> cuts,
        (RecordedQuoteReceipt Tape, RecordedQuoteClock Clock)? jointProof)
        => (this.frames, this.cuts, this.jointProof) = (frames, cuts, jointProof);

    internal static CurrentExplorerHistory Capture(string framePath, string receiptPath, string clockPath, bool joint = false)
    {
        var tape = RecordedQuoteReceiptCodec.Decode(Pin(receiptPath, 2903, ReceiptSha), ReceiptSha);
        var clock = RecordedQuoteClockCodec.Decode(Pin(clockPath, 3348, ClockSha), ClockSha, tape, ReceiptSha);
        if (tape.QuoteSha256 != Quote || tape.MaxQuoteAgeMs != 250 || tape.Source != "synthetic" ||
            tape.Instrument != "DEMO" || tape.Rows.Length != 23)
            throw new InvalidDataException("The recorded quote receipt is not the exact scoped fixture.");
        using var bytes = new MemoryStream(Pin(framePath, joint ? JointOperatorMode.FrameBytes : 8163,
            joint ? JointOperatorMode.FrameSha : FrameSha), writable: false);
        var exact = new SnapshotFrame[joint ? 5 : FrameCount];
        var cutViews = new Dictionary<int, PriceCut>();
        int previousCut = 0;
        for (int i = 0; i < exact.Length; i++)
        {
            var (status, payload) = SnapshotFraming.Read(bytes);
            if (status != FrameReadStatus.Message)
                throw new InvalidDataException("The portable cut witness has an incomplete native frame.");
            var decoded = SnapshotCodec.Decode(payload!);
            exact[i] = decoded;
            var snapshot = decoded.Snapshot;
            var state = snapshot.State;
            if (snapshot.RunId != (joint ? JointOperatorMode.RunId : Run) || snapshot.Epoch != Epoch || snapshot.Revision != i ||
                state.QuoteSha256 != tape.QuoteSha256 || state.ScenarioSha256 != (joint ? JointOperatorMode.ScenarioSha : Scenario) ||
                state.MaxPotentialUnits != 4 || state.Complete != (i == exact.Length - 1))
                throw new InvalidDataException("The cut witness does not name the expected native paper authority.");
            if (i == 0)
            {
                if (state.LastAction is not null)
                    throw new InvalidDataException("The genesis cursor cannot imply a quote cut.");
            }
            else if (i == exact.Length - 1)
            {
                if (state != (exact[i - 1].Snapshot.State with { Complete = true }))
                    throw new InvalidDataException("Completion is not another cut or a new action.");
            }
            else
            {
                if (state.LastAction is not { } action || action.Index != i ||
                    action.Line < 1 || action.Line < previousCut || action.Line > tape.Rows.Length ||
                    joint && action.Line != JointOperatorMode.ExpectedLine(i - 1))
                    throw new InvalidDataException("The exact native action has no approved physical cut.");
                previousCut = checked((int)action.Line);
                if (!cutViews.ContainsKey(previousCut))
                    cutViews.Add(previousCut, AtCut(tape, clock, previousCut));
            }
        }
        if (SnapshotFraming.Read(bytes).Status != FrameReadStatus.EndOfStream)
            throw new InvalidDataException("The exact finite native cut witness did not end cleanly.");
        return new(exact, cutViews, joint ? (tape, clock) : null);
    }

    internal void VerifyJointFrames(SnapshotFrame supplied)
    {
        if (jointProof is null || supplied.Snapshot.Revision is < 0 or > 4 ||
            supplied != frames[supplied.Snapshot.Revision])
            throw new InvalidDataException("The advisory and chart must use the exact same native frame.");
    }

    internal void VerifyJointQuote(int caseIndex, JsonElement input)
    {
        var quote = input.GetProperty("quote");
        if (jointProof is not { } source)
            throw new InvalidDataException("Expected the joint native quote witness.");
        int line = JointOperatorMode.ExpectedLine(caseIndex);
        var row = source.Tape.Rows[line - 1];
        var stamp = source.Clock.Rows[line - 1];
        long eventTick = quote.GetProperty("eventTick").GetInt64();
        long receivedTick = quote.GetProperty("receivedTick").GetInt64();
        long cutoff = input.GetProperty("inputCutoffTick").GetInt64();
        long request = input.GetProperty("requestTick").GetInt64();
        long deadline = input.GetProperty("deadlineTick").GetInt64();
        long application = input.GetProperty("applicationCutTick").GetInt64();
        long nextPhysicalReceipt = source.Clock.Rows[line].ReceivedAtUtc.UtcTicks;
        var action = input.GetProperty("action");
        if (!(receivedTick < cutoff && cutoff < request && request < deadline && deadline <= application &&
              application < nextPhysicalReceipt) ||
            action.GetProperty("line").GetInt64() != line || action.GetProperty("type").GetString() != "submit" ||
            action.GetProperty("side").GetString() != "buy")
            throw new InvalidDataException("Joint advisory cuts must precede the next actual native quote receipt.");
        // The receipt and clock codecs do not carry raw-line SHA. These
        // independent compiled raw-line pins cover the immutable tape bytes.
        if (quote.GetProperty("line").GetInt64() != line || quote.GetProperty("sequence").GetInt64() != row.Sequence ||
            quote.GetProperty("source").GetString() != source.Tape.Source ||
            quote.GetProperty("instrument").GetString() != source.Tape.Instrument ||
            quote.GetProperty("kind").GetString() != (line == 3 ? "update" : "snapshot") ||
            quote.GetProperty("marketStatus").GetString() != "open" ||
            quote.GetProperty("lineSha256").GetString() != JointOperatorMode.ExpectedLineSha(caseIndex) ||
            quote.GetProperty("result").GetString() != row.Result || row.Result != "ready" ||
            quote.GetProperty("bidCents").GetInt32() != row.Bid * 100 ||
            quote.GetProperty("askCents").GetInt32() != row.Ask * 100 ||
            eventTick != stamp.EventAtUtc.UtcTicks || receivedTick != stamp.ReceivedAtUtc.UtcTicks ||
            checked(receivedTick - eventTick) != stamp.SignedAgeTicks)
            throw new InvalidDataException("The advisory and chart do not bind the same exact native quote evidence.");
    }

    private static byte[] Pin(string path, int size, string expected)
    {
        using var stream = PinnedAdvisoryFile.Open(path, size);
        var read = new byte[size + 1];
        int count = stream.ReadAtLeast(read, read.Length, throwOnEndOfStream: false);
        if (count != size || SnapshotCodec.Hash(read.AsSpan(0, count)) != expected)
            throw new InvalidDataException("The Explorer fixture proof must be the independently pinned bytes.");
        return read[..count];
    }

    internal NativeWindowPlan Build(NativeFeedUpdate update)
    {
        var model = update.Projection;
        var baseline = NativePresentation.Build(model, update.EndReason);
        var cursor = model.Cursor;
        var state = model.State;
        const string title = "SYNTHETIC PAPER · bid/ask through the native action cut";
        var note = "Waiting for a verified native action cut. No chart or current prices.";
        PriceCut? chart = null;
        if (cursor.Status == "staleLastKnown")
            note = "Stale input. The last snapshot remains visible, but its quote chart and prices are cleared.";
        else if (update.EndReason is not null)
            note = "Input ended before a verified chart cut. No chart or current prices.";
        else if (cursor.Status == "validatedSnapshot")
        {
            if (cursor.Revision is int revision && revision >= 0 && revision < frames.Length &&
                frames[revision] is { } witness && cursor.RunId == witness.Snapshot.RunId &&
                model.SelectedRunId == witness.Snapshot.RunId && cursor.Epoch == witness.Snapshot.Epoch &&
                cursor.SnapshotSha256 == witness.SnapshotSha256 && state is not null && state == witness.Snapshot.State)
            {
                if (state.Complete)
                    note = "Replay complete. No active action cut or current prices.";
                else if (state.LastAction is { } action)
                {
                    chart = cuts[checked((int)action.Line)];
                    note = chart.Caption;
                }
            }
            else note = "No chart or prices bound to this native snapshot.";
        }
        return WithChart(baseline, title, note, chart);
    }

    // Only our already captured and verified Joint archive can supply these selections.
    // A historical selection never traverses the live ingress/status gate above.
    internal IEnumerable<(DesktopProjection Selection, NativeWindowPlan Explorer)> ReviewSelections()
    {
        if (jointProof is null || frames.Length != 5)
            throw new InvalidOperationException("Expected this exact bounded Joint archive.");
        foreach (var witness in frames)
        {
            var snapshot = witness.Snapshot;
            var state = snapshot.State;
            var selection = new DesktopProjection(snapshot.RunId,
                new("selectedHistoricalFixture", snapshot.RunId, snapshot.Epoch, snapshot.Revision, witness.SnapshotSha256), state);
            var chart = !state.Complete && state.LastAction is { } action ? cuts[checked((int)action.Line)] : null;
            var note = chart?.Caption ?? (state.Complete
                ? "Recorded replay complete. No action-cut chart or eligible bid/ask at this selection."
                : "Recorded start before any action. No action-cut chart or eligible bid/ask at this selection.");
            yield return (selection, WithChart(NativePresentation.Build(selection),
                "RECORDED SYNTHETIC PAPER · bid/ask through the selected action cut", note, chart));
        }
    }

    private static NativeWindowPlan WithChart(NativeWindowPlan baseline, string title, string note, PriceCut? chart) =>
        baseline with
        {
            InitialWindows = baseline.InitialWindows.Select(window => window.Role == "explorer"
                ? window with { Body = $"{title}\n{note}\n\n{window.Body}", RecordedQuotes = chart?.Plot }
                : window).ToArray()
        };

    private static PriceCut AtCut(RecordedQuoteReceipt tape, RecordedQuoteClock clock, int line)
    {
        // Derive every visible value, including extrema, time coordinates and clock rows,
        // from the physically available prefix only, independently of the prefetched suffix.
        var available = tape.Rows[..line];
        var clocks = clock with { Rows = clock.Rows[..line] };
        var ready = available.Where(row => row.Result == "ready").ToArray();
        long early = available[0].ReceivedAtUtc.UtcTicks, late = available[^1].ReceivedAtUtc.UtcTicks;
        bool center = ready.Length < 2 || ready[0].ReceivedAtUtc == ready[^1].ReceivedAtUtc || late == early;
        decimal? min = ready.Length == 0 ? null : ready.Min(row => row.Bid!.Value);
        decimal? max = ready.Length == 0 ? null : ready.Max(row => row.Ask!.Value);
        decimal Y(decimal price) => max == min ? 0.5m : (max!.Value - price) / (max.Value - min!.Value);
        var segments = new List<RecordedQuoteSegment>();
        var points = new List<RecordedQuotePoint>();
        void Break()
        {
            if (points.Count == 0) return;
            segments.Add(new(points.ToArray()));
            points.Clear();
        }
        RecordedQuoteRow? previous = null;
        foreach (var row in available)
        {
            if (row is not { Result: "ready", Bid: decimal bid, Ask: decimal ask })
            {
                Break();
                previous = null;
                continue;
            }
            if (previous is not null && row.Sequence - previous.Sequence != 1) Break();
            decimal x = center ? 0.5m : (decimal)(row.ReceivedAtUtc.UtcTicks - early) / (late - early);
            points.Add(new(row.Line, row.Sequence, bid, ask, x, Y(bid), Y(ask)));
            previous = row;
        }
        Break();

        var at = available[^1];
        const string horizontal = "Recorded receipt time within the physical prefix (not engine or live latency)";
        const string vertical = "Eligible synthetic bid/ask";
        const string bidStyle = "Bid: blue solid line and filled circle";
        const string askStyle = "Ask: orange dashed line and hollow circle";
        string status = at.Result == "ready" ? "readyAtActionCut" : "noPriceAtActionCut";
        var plot = new RecordedQuotePlot(status, tape.QuoteSha256, ReceiptSha, tape.Source, tape.Instrument,
            tape.MaxQuoteAgeMs, horizontal, vertical, bidStyle, askStyle, 1, line, min, max, ready.Length,
            available, segments.ToArray(), QuoteClock: clocks);
        var stamp = clocks.Rows[^1];
        string price = at.Result == "ready"
            ? FormattableString.Invariant($"Eligible at this cut: bid {at.Bid:0.00}, ask {at.Ask:0.00}.")
            : "No current price at this cut. Earlier eligible points are history only.";
        string caption = FormattableString.Invariant($"DEMO fixture · physical line {line}, sequence {at.Sequence} · {at.Result}. {price}\nSource event UTC: {stamp.EventAtUtc:O} · Recorded receipt UTC: {stamp.ReceivedAtUtc:O}\n{ready.Length} eligible of {line} recorded rows through the cut. No interpolated gaps. Blue solid bid, orange dashed ask.");
        return new(plot, caption);
    }
}

internal static class CurrentExplorerHistoryEntry
{
    internal static bool IsMode(string? mode) => mode is "--native-explorer-history-plan" or "--gtk-explorer-history";

    internal static int Run(string[] args)
    {
        if (args.Length != 6 ||
            !int.TryParse(args[1], NumberStyles.None, CultureInfo.InvariantCulture, out int first) ||
            !int.TryParse(args[2], NumberStyles.None, CultureInfo.InvariantCulture, out int spare))
            return 1;
        NativeReattachFeed feed;
        try { feed = new(CurrentExplorerHistory.Run, CurrentExplorerHistory.Epoch, first, spare); }
        catch (Exception) { return 1; }
        using var owned = feed;
        try
        {
            var history = CurrentExplorerHistory.Capture(args[3], args[4], args[5]);
            return args[0] == "--gtk-explorer-history"
                ? GtkDesktop.RunExplorerHistory(history, feed)
                : CurrentStreamAdvisoryEntry.Observe(feed, history.Build, Console.OpenStandardOutput());
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
            or InvalidOperationException or ArgumentException or OverflowException or FormatException or KeyNotFoundException)
        {
            Console.Error.WriteLine("Synthetic Explorer proof could not be verified or presented. No trading controls.");
            return 1;
        }
    }
}
