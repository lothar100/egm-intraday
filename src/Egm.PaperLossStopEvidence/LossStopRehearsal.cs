using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.PaperLossStopEvidence;

internal static class LossStopRehearsal
{
    private const string Source = "synthetic", Instrument = "DEMO", Basis = "fromFlatZeroFeeNativeBid";
    private const int MaxRecords = 128, MaxCheckpointBytes = 8192;
    private const string QuotePhase = "beforeActionsAtQuote", ActionPhase = "afterNativeAction";
    private const string PrefixDomain = "egm-synthetic-marked-loss-native-prefix-v1";
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 9 };

    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        string Basis, int MaxQuoteAgeMs, int MaxPotentialUnits, string LossStop, string QuoteSha256, string ScenarioSha256);
    private sealed record QuoteCut(long Line, long Sequence, QuoteResult Result, DateTimeOffset SourceAtUtc,
        DateTimeOffset ReceiptAtUtc, string? CurrentExecutableBid);
    private sealed record Cut(int AfterActions, string Phase, QuoteCut Quote);
    private sealed record Position(PaperEntryControl EntryControl, int HeldUnits, int ContingentBuyUnits, PaperOrder? Working);
    private sealed record Value(string BookedGrossCash, string? MarkedGrossTradingResult, Position Position);
    private sealed record MarkObservation(Cut Cut, Value BeforeStop, Value AfterStop);
    private sealed record Trigger(Cut Cut, Value Before, Value After, string CancellationDisposition);
    private sealed record Fill(string Id, string OrderId, string Side, int Units, string Price);
    private sealed record NativeAction(int Index, long QuoteLine, string Type, string Id, string OrderId,
        string? Side, int? Units, string Outcome, string? Reason, PaperUnitCapEvaluation? UnitCap, Fill? Fill,
        Position ImmediatelyAfterNativeAction, MarkObservation? AfterFill);

    internal sealed record Boundary(string Phase, int QuoteLine, int AfterActions);
    private sealed record Restart(Boundary Target, byte[]? Receipt, string? ReceiptPin);
    private sealed class HistoricalCutReached : Exception;

    internal static Boundary? ParseBoundary(string phase, string quoteLine, string afterActions) =>
        (phase is QuotePhase or ActionPhase) && CanonicalCount(quoteLine, 1, out int q) &&
        CanonicalCount(afterActions, phase == QuotePhase ? 0 : 1, out int a)
            ? new(phase, q, a) : null;

    private static bool CanonicalCount(string value, int min, out int result) =>
        int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out result) &&
        result >= min && result <= MaxRecords && value == result.ToString(CultureInfo.InvariantCulture);

    internal static void Write(string[] args, Stream output)
    {
        var expected = new[] { args[2], args[4], args[6] };
        Require(expected.Distinct(StringComparer.Ordinal).Count() == 3);
        var plan = PinnedSyntheticInput.Read(args[1], 4096, expected[0], "marked-loss plan");
        var quote = PinnedSyntheticInput.Read(args[3], 128 << 10, expected[1], "marked-loss quotes");
        var scenario = PinnedSyntheticInput.Read(args[5], 64 << 10, expected[2], "marked-loss scenario");
        if (args[0] == "rehearse")
        {
            WriteCaptured(plan, quote, scenario, expected, output, null);
            return;
        }
        var target = ParseBoundary(args[7], args[8], args[9]) ?? throw Refuse();
        byte[]? receipt = args[0] == "resume"
            ? PinnedSyntheticInput.Read(args[10], MaxCheckpointBytes, args[11], "marked-loss checkpoint") : null;
        WriteCore(plan, quote, scenario, expected, output, null,
            new(target, receipt, receipt is null ? null : args[11]), null);
    }

    // The real CLI calls this after same-inode pinned capture. Tests can observe
    // entry to the native Drain seam without altering the evidence or exposing a callback on the CLI.
    internal static void WriteCaptured(byte[] planBytes, byte[] quoteBytes, byte[] scenarioBytes, string[] expected,
        Stream output, Action? enteringDrain) =>
        WriteCore(planBytes, quoteBytes, scenarioBytes, expected, output, enteringDrain, null, null);

    // Same captured mode as the public CLI, with a test-only observer of actual
    // native Walk/ledger/Drain stages, not the earlier structural scan.
    internal static void WriteRestartCaptured(byte[] planBytes, byte[] quoteBytes, byte[] scenarioBytes, string[] expected,
        string phase, string quoteLine, string afterActions, byte[]? receipt, string? receiptPin, Stream output,
        Action<string, int>? step) =>
        WriteCore(planBytes, quoteBytes, scenarioBytes, expected, output, null,
            new(ParseBoundary(phase, quoteLine, afterActions) ?? throw Refuse(), receipt, receiptPin), step);

    private static void WriteCore(byte[] planBytes, byte[] quoteBytes, byte[] scenarioBytes, string[] expected,
        Stream output, Action? enteringDrain, Restart? restart, Action<string, int>? step)
    {
        Require(expected.Length == 3 && expected.Distinct(StringComparer.Ordinal).Count() == 3 &&
            expected.All(PinnedSyntheticInput.IsPin) && planBytes.Length is > 0 and <= 4096 &&
            quoteBytes.Length is > 0 and <= (128 << 10) && scenarioBytes.Length is > 0 and <= (64 << 10) &&
            PinnedSyntheticInput.Hash(planBytes) == expected[0] && PinnedSyntheticInput.Hash(quoteBytes) == expected[1] &&
            PinnedSyntheticInput.Hash(scenarioBytes) == expected[2]);

        var plan = JsonSerializer.Deserialize<Plan>(planBytes, Json);
        Require(plan is { SchemaVersion: 1, Kind: "syntheticPaperMarkedLossStopPlan", Source: Source, Instrument: Instrument,
            Basis: Basis, MaxQuoteAgeMs: >= 1 and <= 60_000, MaxPotentialUnits: > 0 } &&
            plan.QuoteSha256 == expected[1] && plan.ScenarioSha256 == expected[2]);
        if (!DateOnly.TryParseExact(plan!.FixtureDateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture,
            DateTimeStyles.None, out var day))
            throw Refuse();
        var limit = SyntheticPaperCostBasis.ReadExactFixtureMoney(plan.LossStop);
        Require(limit.Sign > 0);

        _ = StrictUtf8.GetCharCount(quoteBytes);
        var scenario = PaperScenario.DecodeCaptured(quoteBytes, scenarioBytes);
        Require(scenario.Quotes.Length is > 0 and <= MaxRecords && scenario.Actions.Length <= MaxRecords &&
            scenario.Quotes.All(row => row.Length is > 0 and <= 4096));
        // Structural preflight checks all physical rows (including quote-only
        // suffixes) and action identities. None of these future observations is
        // given to the stop fold; its own Walk observes each quote in turn.
        foreach (var audit in new QuoteReplayReader(plan.MaxQuoteAgeMs).Read(scenario.Quotes))
        {
            var q = audit.Quote;
            Require(q.Source == Source && q.Instrument == Instrument && DateOnly.FromDateTime(q.ReceivedAtUtc.UtcDateTime) == day &&
                DateOnly.FromDateTime(q.EventAtUtc.UtcDateTime) == day);
        }
        var firstById = new Dictionary<(bool, string), PaperAction>();
        foreach (var action in scenario.Actions)
        {
            var key = (action.Operator, action.Id);
            Require(action.Line <= scenario.Quotes.Length);
            if (!firstById.TryAdd(key, action))
                Require(action.SamePayload(firstById[key]));
        }

        var target = restart?.Target;
        if (target is not null)
        {
            Require(target.QuoteLine <= scenario.Quotes.Length && target.AfterActions <= scenario.Actions.Length);
            if (target.Phase == QuotePhase)
                Require(scenario.Actions.Count(a => a.Line < target.QuoteLine) == target.AfterActions);
            else
                Require(scenario.Actions[target.AfterActions - 1].Line == target.QuoteLine);
            Require(restart!.Receipt is null ? restart.ReceiptPin is null :
                restart.Receipt is { Length: > 0 and <= MaxCheckpointBytes } &&
                restart.ReceiptPin is { } pin && !expected.Contains(pin, StringComparer.Ordinal) &&
                PinnedSyntheticInput.IsPin(pin) && PinnedSyntheticInput.Hash(restart.Receipt) == pin);
        }

        var ledger = new FilledActionLedger(step);
        var processor = new PaperOrderProcessor(ledger, plan.MaxPotentialUnits);
        var marks = new List<MarkObservation>(scenario.Quotes.Length);
        var actions = new List<NativeAction>(scenario.Actions.Length);
        BigInteger grossCash = BigInteger.Zero;
        Trigger? stop = null;
        QuoteCut? current = null;
        BigInteger? currentBid = null;
        byte[]? verifiedCheckpoint = null;
        int historicalQuotes = 0, historicalActions = 0, historicalDrainCalls = 0;
        var pins = new { planSha256 = expected[0], quoteSha256 = expected[1], scenarioSha256 = expected[2] };

        Position State()
        {
            var s = processor.ReadControlState();
            return new(s.EntryControl, s.HeldUnits, s.WorkingOrder is { Side: "buy" } w ? w.Outstanding : 0, s.WorkingOrder);
        }

        BigInteger? Mark(Position state) =>
            state.HeldUnits == 0 ? grossCash : grossCash + currentBid * state.HeldUnits;

        Value ReadValue(Position state, BigInteger? marked) =>
            new(PaperMoney.Format(grossCash), marked is { } m ? PaperMoney.Format(m) : null, state);

        MarkObservation ObserveValue(string phase, int afterActions)
        {
            var cut = new Cut(afterActions, phase, current!);
            var beforeState = State();
            var marked = Mark(beforeState);
            var before = ReadValue(beforeState, marked);
            Value after = before;
            if (stop is null && marked is { } loss && loss <= -limit)
            {
                enteringDrain?.Invoke();
                step?.Invoke("nativeDrain", checked((int)cut.Quote.Line));
                var disposition = processor.ApplyEntryControl(PaperEntryControl.Draining);
                var afterState = State();
                Require(afterState.HeldUnits == beforeState.HeldUnits &&
                    afterState.ContingentBuyUnits == beforeState.ContingentBuyUnits &&
                    afterState.Working == (beforeState.Working is { Side: "buy" } old
                        ? old with { CancelPending = true } : beforeState.Working));
                after = ReadValue(afterState, marked);
                stop = new(cut, before, after, disposition);
            }
            return new(cut, before, after);
        }

        void CheckBoundary(string phase)
        {
            if (target is null || verifiedCheckpoint is not null || target.Phase != phase ||
                target.AfterActions != actions.Count || target.QuoteLine != current!.Line)
                return;
            var book = State();
            var value = ReadValue(book, Mark(book));
            // Bind interpreted ordered native results and the explicit physical
            // boundary independently of which receipt was handed to resume.
            var prefixBytes = JsonSerializer.SerializeToUtf8Bytes(new
            {
                domain = PrefixDomain, pins, boundary = target, currentQuote = current, value,
                firstStop = stop, quotes = marks, actions
            }, Json);
            var body = new
            {
                schemaVersion = 1, kind = "syntheticPaperMarkedLossCheckpoint", source = Source, instrument = Instrument,
                plan.FixtureDateUtc, basis = Basis, plan.MaxQuoteAgeMs, plan.MaxPotentialUnits, plan.LossStop,
                pins, boundary = target, currentQuote = current, value, firstStop = stop,
                nativePrefixSha256 = PinnedSyntheticInput.Hash(prefixBytes), nativeQuoteCount = marks.Count,
                nativeActionCount = actions.Count, nativeDrainCalls = stop is null ? 0 : 1,
                nativeCompleted = false, historicalOnly = true, tradingAuthority = false
            };
            var canonical = JsonSerializer.SerializeToUtf8Bytes(body, Json);
            Require(canonical.Length < MaxCheckpointBytes);
            var line = new byte[canonical.Length + 1];
            canonical.CopyTo(line, 0);
            line[^1] = (byte)'\n';
            if (restart!.Receipt is null)
            {
                verifiedCheckpoint = line;
                // A single MoveNext may internally consume multiple physical
                // quotes. Stop here, inside the native quote observer, not on a later yield.
                throw new HistoricalCutReached();
            }
            Require(restart.Receipt.AsSpan().SequenceEqual(line));
            verifiedCheckpoint = line;
            historicalQuotes = marks.Count;
            historicalActions = actions.Count;
            historicalDrainCalls = stop is null ? 0 : 1;
            step?.Invoke("checkpointVerified", target.AfterActions);
        }

        void ObserveQuote(QuoteAudit audit)
        {
            step?.Invoke("nativeQuote", checked((int)audit.Line));
            var q = audit.Quote;
            currentBid = audit.EntryDataReady ? PaperMoney.Scaled(q.Bid) : null;
            current = new(audit.Line, q.Sequence, audit.Result, q.EventAtUtc, q.ReceivedAtUtc,
                currentBid is { } bid ? PaperMoney.Format(bid) : null);
            marks.Add(ObserveValue(QuotePhase, actions.Count));
            CheckBoundary(QuotePhase);
        }

        bool completed = false;
        try
        {
            foreach (var next in processor.Walk(scenario, new QuoteReplayReader(plan.MaxQuoteAgeMs), plan.MaxQuoteAgeMs,
                observe: ObserveQuote))
            {
                if (next is not { } action) { completed = true; break; }
                var post = State();
                var fill = ledger.Take(action.Index);
                Require(action.Filled == (fill is not null) && action.HeldAfter == post.HeldUnits &&
                    action.ReservedBuyAfter == post.ContingentBuyUnits && action.Audit.Line == current!.Line);
                MarkObservation? markAfterFill = null;
                Fill? reportFill = null;
                if (fill is not null)
                {
                    Require(action.Audit.EntryDataReady && fill.Units > 0 && fill.Price > 0 && (fill.Side is "buy" or "sell"));
                    var price = PaperMoney.Scaled(fill.Price);
                    var amount = price * fill.Units;
                    grossCash += fill.Side == "buy" ? -amount : amount;
                    reportFill = new(fill.Id, fill.OrderId, fill.Side, fill.Units, PaperMoney.Format(price));
                    // Walk has yielded the native result; Evaluate and stop before
                    // its iterator is advanced into the next action (even this same quote row).
                    markAfterFill = ObserveValue("afterNativeFill", action.Index);
                }
                var req = action.Action;
                actions.Add(new(action.Index, action.Audit.Line, req.Type, req.Id, req.OrderId, req.Side, req.Units, action.Outcome,
                    action.Reason, action.UnitCap, reportFill, post, markAfterFill));
                CheckBoundary(ActionPhase);
            }
        }
        catch (HistoricalCutReached) when (verifiedCheckpoint is not null && restart is { Receipt: null })
        {
            output.Write(verifiedCheckpoint);
            return;
        }
        Require(completed && marks.Count == scenario.Quotes.Length && actions.Count == scenario.Actions.Length && current is not null);
        var terminal = State();
        if (restart is not null)
        {
            Require(restart.Receipt is not null && verifiedCheckpoint is not null);
            using var recovered = JsonDocument.Parse(verifiedCheckpoint!);
            var continuation = new
            {
                schemaVersion = 1, kind = "syntheticPaperMarkedLossContinuation", pins,
                checkpointSha256 = restart.ReceiptPin, recovered = recovered.RootElement,
                historicalReplay = new { quoteCount = historicalQuotes, actionCount = historicalActions, nativeDrainCalls = historicalDrainCalls },
                continuation = new
                {
                    quotes = marks.Skip(historicalQuotes), actions = actions.Skip(historicalActions),
                    nativeDrainCalls = (stop is null ? 0 : 1) - historicalDrainCalls, nativeCompleted = true
                },
                firstStop = stop, terminal = new { lastQuote = current, value = ReadValue(terminal, Mark(terminal)) },
                syntheticOnly = true, externalExactlyOnce = false, durabilityVerified = false, maximumLossGuaranteed = false, tradingAuthority = false
            };
            WriteReport(continuation, output);
            return;
        }
        var report = new
        {
            schemaVersion = 1, kind = "syntheticPaperMarkedLossStop", source = Source, instrument = Instrument,
            plan.FixtureDateUtc, basis = Basis, plan.MaxQuoteAgeMs, plan.MaxPotentialUnits, plan.LossStop,
            pins,
            firstStop = stop, actualNativeDrainCalls = stop is null ? 0 : 1,
            quotes = marks, actions, terminal = new { lastQuote = current, value = ReadValue(terminal, Mark(terminal)) },
            syntheticOnly = true, accountLossVerified = false, maximumLossGuaranteed = false, tradingAuthority = false
        };
        WriteReport(report, output);
    }

    private static void WriteReport<T>(T report, Stream output)
    {
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        Require(bytes.Length < 1 << 20);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private sealed class FilledActionLedger(Action<string, int>? step) : PaperLedger(TextWriter.Null)
    {
        private int lastIndex;
        private PaperFill? fill;

        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? nativeFill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            step?.Invoke("nativeAction", index);
            lastIndex = index;
            fill = nativeFill;
        }

        public override void Complete(PaperScenario scenario, int maxQuoteAgeMs, int actionCount, int fillCount,
            int position, string? workingOrderId, IEnumerable<PaperOrder> orders) =>
            step?.Invoke("nativeComplete", actionCount);

        internal PaperFill? Take(int index)
        {
            Require(lastIndex == index);
            var value = fill;
            fill = null;
            return value;
        }
    }

    private static void Require(bool condition)
    {
        if (!condition) throw Refuse();
    }

    private static InvalidDataException Refuse() => new("Invalid exact synthetic marked-loss evidence.");
}
