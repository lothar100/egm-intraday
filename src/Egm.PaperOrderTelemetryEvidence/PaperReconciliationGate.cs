using System.Text;
using System.Text.Json;
using Egm.Snapshot;
using Egm.Replay;

// This fixture cannot route a paper action outside its compiled native scenario, quote clock and account bindings.
internal static partial class PaperReconciliationGate
{
    private const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioSha = "c7af1284e516f2f2034d3dd433faf7f238ba1ffe4f8b8dd99417df831d66b36c";
    private const string PolicySha = "92c268e8e25b81f93fc03c419dfd4888760ca0e57abe02a69493e99f062df865";
    private const string ObservationsSha = "7c108d65ff8e8294a1505f1004cc8ac7999544ba1b77006a016d54024737f159";
    private const string QuoteSource = "synthetic", Account = "PAPER-DEMO", Instrument = "DEMO",
        AccountSource = "recorded-account-observer-fixture", AccountEpoch = "fixture-epoch-v1";
    private const string Origin = "2026-01-05T14:30:00Z";
    private static readonly DateTimeOffset ClockOrigin = new(2026, 1, 5, 14, 30, 0, TimeSpan.Zero);
    private const int DotNetTicksPerFixtureTick = 1000, AgeMs = 250, EarlyCut = 3010, EntryCut = 11000;
    private const int EarlyLine = 3, EntryLine = 13, FinishLine = 23;

    private sealed record ObserverInput(int SchemaVersion, string Source, string ClockOriginUtc,
        int ClockTickNanoseconds, JsonElement Observations);
    private sealed record Anchor(string Case, int HighWater, int? CurrentCursor, long? SourceTick, long? ReceiptTick);
    private static readonly Anchor[] Early =
    [
        new("match-early", 10, 10, 3001, 3005),
        new("other-id-early", 10, 10, 3001, 3005),
        new("other-side-early", 10, 10, 3001, 3005),
        new("other-leaves-early", 10, 10, 3001, 3005),
        new("other-held-early", 10, 10, 3001, 3005),
        new("unknown-early", 12, null, null, null)
    ];
    private static readonly Anchor Later = new("match-later", 20, 20, 10994, 10999);
    private static readonly string[] ActionIds = ["C0", "C1", "F1", "C2", "F2", "A1", "C4", "C7", "A7", "C5", "F4"];
    private static readonly int[] ActionLines = [2, 2, 3, 4, 7, 8, 13, 14, 15, 18, 23];

    private sealed record Reconciliation(string Case, int CutTick, int LastPhysicalQuoteLine,
        string Placement, int StreamHighWater, AccountContinuityRehearsal.PreflightView? AccountCurrent,
        PaperControlState NativeBefore, string Comparison, string[] Differences, string? NativeControlDisposition,
        PaperControlState NativeAfter, string? FirstEntryFreeze);
    private sealed record NativeAction(int SealedOrdinal, int? NativeOrdinal, long PhysicalLine, string Id, string OrderId, string Type,
        string Disposition, string? Reason, PaperUnitCapEvaluation? UnitCap, PaperFill? Fill,
        PaperControlState Before, PaperControlState After);
    private sealed record Arm(string Name, Reconciliation[] Comparisons, NativeAction[] Actions,
        int NativeActions, int NativeFills, PaperControlState Terminal, string? FirstEntryFreeze);

    // A true PaperOrderProcessor callback supplies the fill, including the executable native side and price.
    private sealed class FillEvidence() : PaperLedger(TextWriter.Null)
    {
        internal PaperFill? Latest;
        internal int Calls, Fills;
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            Latest = fill;
            Calls++;
            if (fill is not null) Fills++;
        }
    }

    internal static void Write(string[] paths, Stream output)
    {
        var input = PinnedSyntheticInput.Read(paths[0], 16 << 10, QuoteSha, "sealed reconciliation quotes");
        var scenario = PinnedSyntheticInput.Read(paths[1], 4096, ScenarioSha, "sealed reconciliation scenario");
        var policy = PinnedSyntheticInput.Read(paths[2], 4096, PolicySha, "sealed reconciliation cap");
        var observed = PinnedSyntheticInput.Read(paths[3], 8192, ObservationsSha, "sealed independent fixture observations");
        WriteCaptured(input, scenario, policy, observed, output, null);
    }

    internal static void WriteCaptured(byte[] quotes, byte[] scenarioBytes, byte[] policyBytes, byte[] observations,
        Stream output, Action<string, string, string>? enteringNative)
    {
        Emit(quotes, scenarioBytes, policyBytes, observations, output, enteringNative, null);
    }

    private static void Emit(byte[] quotes, byte[] scenarioBytes, byte[] policyBytes, byte[] observations,
        Stream output, Action<string, string, string>? enteringNative, SizingRow[]? sizingRows)
    {
        Require(quotes.Length <= (16 << 10) && PinnedSyntheticInput.Hash(quotes) == QuoteSha &&
            scenarioBytes.Length <= 4096 && PinnedSyntheticInput.Hash(scenarioBytes) == ScenarioSha &&
            policyBytes.Length <= 4096 && PinnedSyntheticInput.Hash(policyBytes) == PolicySha &&
            observations.Length <= 8192 && PinnedSyntheticInput.Hash(observations) == ObservationsSha);
        var scenario = PaperScenario.DecodeCaptured(quotes, scenarioBytes);
        var policy = RiskPolicy.DecodeCaptured(policyBytes);
        Require(policy.QuoteSha256 == QuoteSha && policy.ScenarioSha256 == ScenarioSha &&
            policy.MaxPotentialUnits == 4 && scenario.Actions.Select(x => x.Id).SequenceEqual(ActionIds) &&
            scenario.Actions.Select(x => x.Line).SequenceEqual(ActionLines.Select(x => (long)x)));
        var audits = new QuoteReplayReader(AgeMs).Read(scenario.Quotes).ToArray();
        Require(audits.Length == FinishLine &&
            audits.All(x => x.Quote is { Source: QuoteSource, Instrument: Instrument }) &&
            Tick(audits[EarlyLine - 1].Quote.ReceivedAtUtc) == 3000 &&
            EarlyCut < Tick(audits[EarlyLine].Quote.ReceivedAtUtc) &&
            Tick(audits[EntryLine - 1].Quote.ReceivedAtUtc) == EntryCut &&
            Tick(audits[EntryLine - 2].Quote.ReceivedAtUtc) < Later.SourceTick &&
            audits[EntryLine - 1].EntryDataReady && audits[FinishLine - 1].EntryDataReady &&
            audits[FinishLine - 1].Quote.EventAtUtc > audits[17].Quote.ReceivedAtUtc);

        // Resolve every arm and both fixture-bound observation cuts before entering any native fold. No historical fallback.
        var observer = JsonSerializer.Deserialize<ObserverInput>(observations, QuoteReplayReader.Json);
        Require(observer is { SchemaVersion: 1, Source: AccountSource, ClockOriginUtc: Origin, ClockTickNanoseconds: 100_000 });
        var observerBytes = Encoding.UTF8.GetBytes(observer!.Observations.GetRawText());
        var evidence = Early.Select(anchor => Bound(observerBytes, anchor, EarlyCut, 3000)).ToArray();
        var after = Bound(observerBytes, Later, EntryCut, Tick(audits[EntryLine - 2].Quote.ReceivedAtUtc));

        if (sizingRows is not null)
        {
            var rows = sizingRows.Select(row =>
            {
                int earlyIndex = Array.FindIndex(Early, a => a.Case == row.Policy.Early);
                Require(earlyIndex >= 0);
                SizedDecision? size = null;
                var run = Run(row.Policy.Id, evidence[earlyIndex], after, scenario, audits, policy.MaxPotentialUnits,
                    enteringNative, row.Policy.Early, (quote, frozen) => size = Decide(row, quote, frozen));
                var candidate = run.Actions.Single(a => a.Id == "C4");
                var fill = run.Actions.Single(a => a.Id == "F4");
                return new { id = row.Policy.Id, comparisons = run.Comparisons, size, candidate,
                    candidateManagement = run.Actions.Where(a => a.Id is "C7" or "A7"), reduceFill = fill,
                    nativeActions = run.NativeActions, nativeFills = run.NativeFills, terminal = run.Terminal };
            }).ToArray();
            var report = JsonSerializer.SerializeToUtf8Bytes(new { schemaVersion = 1, kind = "sealedFictionalEntrySizing",
                scope = Account, instrument = Instrument, epoch = AccountEpoch, currency = "FIC", entryCut = EntryCut,
                quoteSha256 = QuoteSha, scenarioSha256 = ScenarioSha, capSha256 = PolicySha, accountSha256 = ObservationsSha,
                sizingPolicySha256 = SizingPolicySha, buyingPowerSha256 = PowerSha, participationSha256 = ParticipationSha,
                realBuyingPowerVerified = false, liquidityMeasured = false, realAccountAuthority = false, rows }, QuoteReplayReader.Json);
            Require(report.Length < (512 << 10));
            output.Write(report); output.WriteByte((byte)'\n'); return;
        }
        var arms = evidence.Select((early, i) => Run(Early[i].Case, early, after, scenario, audits,
            policy.MaxPotentialUnits, enteringNative)).ToArray();
        var result = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "sealedSyntheticAccountEntryGate", syntheticOnly = true,
            quoteSource = QuoteSource, observationSource = AccountSource, account = Account, instrument = Instrument,
            observationEpoch = AccountEpoch, clockOriginUtc = Origin, clockTickNanoseconds = 100_000,
            maxQuoteAgeMs = AgeMs, maxPotentialUnits = policy.MaxPotentialUnits, quoteSha256 = QuoteSha,
            scenarioSha256 = ScenarioSha, policySha256 = PolicySha, observationsSha256 = ObservationsSha,
            actualAccountAuthorityVerified = false, accountObservationsAreNotOrderInstructions = true,
            seededBuyIsSharedFixtureHistory = true, automaticReopen = false, arms
        }, QuoteReplayReader.Json);
        Require(result.Length < (128 << 10));
        output.Write(result);
        output.WriteByte((byte)'\n');
    }

    private static AccountContinuityRehearsal.PreflightEvidence Bound(byte[] observations, Anchor anchor, int cut,
        long nativePredecessorReceipt)
    {
        var result = AccountContinuityRehearsal.TerminalForReservation(observations, anchor.Case);
        Require(result.Account == Account && result.Instrument == Instrument && result.Epoch == AccountEpoch &&
            result.EvaluationCutTick == cut && result.StreamHighWater == anchor.HighWater &&
            result.Current?.Cursor == anchor.CurrentCursor && result.Current?.SourceTick == anchor.SourceTick &&
            result.Current?.OriginalReceivedTick == anchor.ReceiptTick &&
            result.RecoveryLock == (result.Current is null));
        if (result.Current is { } observed)
            Require(observed.Cursor == result.StreamHighWater && nativePredecessorReceipt < observed.SourceTick &&
                observed.SourceTick <= observed.OriginalReceivedTick && observed.OriginalReceivedTick < cut);
        return result;
    }

    private static long Tick(DateTimeOffset clock)
    {
        long since = (clock - ClockOrigin).Ticks;
        Require(since >= 0 && since % DotNetTicksPerFixtureTick == 0);
        return since / DotNetTicksPerFixtureTick;
    }

    private static Arm Run(string name, AccountContinuityRehearsal.PreflightEvidence early,
        AccountContinuityRehearsal.PreflightEvidence later, PaperScenario scenario, QuoteAudit[] audits, int cap,
        Action<string, string, string>? enteringNative, string? historicalCase = null,
        Func<QuoteAudit, bool, SizedDecision>? sizeCandidate = null)
    {
        var ledger = new FillEvidence();
        var native = new PaperOrderProcessor(ledger, cap);
        var comparisons = new List<Reconciliation>(2);
        var actions = new List<NativeAction>(scenario.Actions.Length);
        string? firstFreeze = null;
        bool candidateAccepted = false;

        void Observe(string observationCase, int cut, int line, string placement, AccountContinuityRehearsal.PreflightEvidence input)
        {
            var before = native.ReadControlState();
            var observed = input.RecoveryLock ? null : input.Current;
            var differences = new List<string>();
            if (observed is { } current)
            {
                if (current.HeldUnits != before.HeldUnits) differences.Add("heldUnits");
                var actual = before.WorkingOrder is { } order
                    ? new[] { new AccountContinuityRehearsal.PreflightWorking(order.OrderId, order.Side, order.Outstanding) }
                    : [];
                if (!current.WorkingOrders.SequenceEqual(actual)) differences.Add("workingOrderSet");
            }

            string match = observed is null ? "unknown" : differences.Count == 0 ? "matched" : "mismatch";
            string? disposition = null;
            if (match != "matched" && firstFreeze is null)
            {
                firstFreeze = match;
                enteringNative?.Invoke(name, "pause", observationCase);
                disposition = native.ApplyEntryControl(PaperEntryControl.Paused);
                Require(disposition == "workingOrderUnchanged");
            }
            var currentNative = native.ReadControlState();
            // Observation may close the entry gate, never modify a leaf, position, or cancel state.
            Require(currentNative.HeldUnits == before.HeldUnits && currentNative.WorkingOrder == before.WorkingOrder &&
                currentNative.EntryControl == (firstFreeze is null ? PaperEntryControl.Open : PaperEntryControl.Paused));
            comparisons.Add(new(observationCase, cut, line, placement, input.StreamHighWater, observed, before, match,
                differences.ToArray(), disposition, currentNative, firstFreeze));
        }

        int i = 0;
        foreach (var audit in audits)
        {
            var line = (int)audit.Line;
            if (line == EntryLine)
                Observe(Later.Case, EntryCut, line, "beforeActionsAtQuote", later);
            while (i < scenario.Actions.Length && scenario.Actions[i].Line == line)
            {
                var action = scenario.Actions[i++];
                var before = native.ReadControlState();
                string? withheld =
                    action.Id == "C4" ? firstFreeze is null ? null : "fixtureEntryFrozen" :
                    action.Id is "C7" or "A7" && !candidateAccepted ? "candidateOrderNeverAdmitted" : null;
                if (action.Id == "C4" && sizeCandidate is not null)
                {
                    Require(action is { OrderId: "Z", Type: "submit", Side: "buy", Units: 1, Line: EntryLine });
                    var selection = sizeCandidate(audit, firstFreeze is not null);
                    if (selection.Units is { } units) { Require(withheld is null); action = action with { Units = units }; }
                    else withheld = selection.Status;
                }
                if (withheld is not null)
                {
                    actions.Add(new(i, null, action.Line, action.Id, action.OrderId, action.Type, "notDispatched",
                        withheld, null, null, before, before));
                    continue;
                }

                enteringNative?.Invoke(name, "apply", action.Id);
                var result = native.Apply(action, ledger.Calls + 1, audit);
                Require((ledger.Latest is not null) == result.Filled);
                if (action.Id == "C4") candidateAccepted = result.Outcome == "accepted";
                actions.Add(new(i, result.Index, action.Line, action.Id, action.OrderId, action.Type, result.Outcome,
                    result.Reason, result.UnitCap, ledger.Latest, before, native.ReadControlState()));
            }
            if (line == EarlyLine)
                Observe(historicalCase ?? name, EarlyCut, line, "afterActionsBeforeNextPhysicalQuote", early);
        }
        Require(i == scenario.Actions.Length && comparisons.Count == 2);
        enteringNative?.Invoke(name, "complete", "physicalEOF");
        native.Complete(scenario, AgeMs, ledger.Calls);
        return new(name, comparisons.ToArray(), actions.ToArray(), ledger.Calls, ledger.Fills,
            native.ReadControlState(), firstFreeze);
    }

    private static void Require(bool condition)
    {
        if (!condition) throw new InvalidDataException("Invalid or unavailable sealed synthetic account evidence.");
    }
}
