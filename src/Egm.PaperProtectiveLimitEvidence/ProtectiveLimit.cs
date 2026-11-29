using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.PaperProtectiveLimitEvidence;

internal static class ProtectiveLimit
{
    private const string Source = "synthetic", Instrument = "DEMO", ExitSource = "authoredSyntheticProtectiveExit";
    private const int Limit = 128;
    private static readonly int[] ByteLimits = [4096, 128 << 10, 64 << 10, 16 << 10];
    private static readonly UTF8Encoding Utf8 = new(false, true);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };

    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        int MaxQuoteAgeMs, int MaxPotentialUnits, string StopBid, string LowerSellLimit, string HigherSellLimit,
        string QuoteSha256, string ScenarioSha256, string ExitSha256);
    private sealed record ExitTape(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        string QuoteSha256, string ScenarioSha256, Offer? Offer, Callback[] Callbacks);
    private sealed record Offer(int PhysicalLine, string Id, string OrderId, int Units);
    private sealed record Callback(int PhysicalLine, string Id, int Units);
    private sealed record Inputs(Plan Plan, ExitTape Exit, PaperScenario Scenario, QuoteAudit[] Tape,
        BigInteger Stop, BigInteger Lower, BigInteger Higher);
    private sealed record Cut(long Line, long Sequence, DateTimeOffset EventAtUtc, DateTimeOffset ReceiptAtUtc,
        QuoteResult QuoteResult, string? ReadyBid);
    private sealed record Book(PaperEntryControl EntryMode, int HeldUnits, int ContingentBuyUnits, PaperOrder? WorkingOrder);
    private sealed record Trigger(Cut Cut, Cut FirstAcquisition, Book Before, Book After, string DrainDisposition,
        bool HeldObservationUnavailableOrSequenceGap);
    private sealed record Native(string Id, long Line, string Type, string OrderId, string? Side, int? Units,
        string Outcome, string? Reason, int ApplyOrdinal, PaperFill? Fill, Book After);
    private sealed record Stage(Cut Cut, string Operation, string Id, int Units, string Disposition, Native? NativeResult,
        Book Before, Book After);
    private sealed record Observation(Cut Cut, Book BeforeActions, string StopObservation);
    private sealed record Arm(string Id, string SellLimit, Cut? FirstAcquisition, Trigger? Trigger,
        Observation[] Observations, Native[] CommonActions, Stage[] ExitStages, int NativeApplyCount,
        int NativeFillCount, string NativeLedgerSha256, int ExitFilledUnits, string ExitDisposition,
        string PositionDisposition, Book EndingBook);

    internal static void Write(string[] args, Stream output)
    {
        var pins = new[] { args[2], args[4], args[6], args[8] };
        Require(pins.Distinct(StringComparer.Ordinal).Count() == 4);
        var roles = new[] { "protective-limit plan", "protective-limit quotes", "protective-limit scenario", "sealed exit cuts" };
        var captured = roles.Select((role, i) =>
            PinnedSyntheticInput.Read(args[1 + 2 * i], ByteLimits[i], pins[i], role)).ToArray();
        WriteCaptured(captured, pins, output, null);
    }

    internal static void WriteCaptured(byte[][] captured, string[] pins, Stream output, Action<string, string, string>? enteringNative)
    {
        // Whole immutable structural/scope preflight comes before either arm.
        var input = Preflight(captured, pins);
        var lower = Run(input, "lowerLimit", input.Lower, enteringNative);
        var higher = Run(input, "higherLimit", input.Higher, enteringNative);
        Require(lower.Trigger == higher.Trigger);
        var bytes = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticPaperBidTriggeredLimit", syntheticOnly = true,
            source = Source, instrument = Instrument, input.Plan.FixtureDateUtc, input.Plan.MaxQuoteAgeMs,
            input.Plan.MaxPotentialUnits, input.Plan.StopBid,
            triggerBasis = "firstObservedEligibleNativeBidAfterActualAcquisition",
            pricedExitBasis = "laterSealedCallbacksOnlyAtOrAboveFixtureSellLimit",
            inputPins = new { planSha256 = pins[0], quoteSha256 = pins[1], scenarioSha256 = pins[2], exitSha256 = pins[3] },
            lowerLimit = lower, higherLimit = higher, nativeCompletedFixture = true,
            firstMarketCrossingVerified = false, fillOrProtectionGuaranteed = false, realFlatnessVerified = false,
            brokerOrderSent = false, tradingAuthority = false
        }, Json);
        Require(bytes.Length < 1 << 20);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static Arm Run(Inputs input, string arm, BigInteger floor, Action<string, string, string>? enteringNative)
    {
        using var output = new StringWriter(CultureInfo.InvariantCulture);
        var ledger = new CapturedLedger(output);
        var processor = new PaperOrderProcessor(ledger, input.Plan.MaxPotentialUnits);
        var observations = new List<Observation>(input.Tape.Length);
        var management = new List<Native>(input.Scenario.Actions.Length);
        var stages = new List<Stage>(1 + input.Exit.Callbacks.Length);
        Cut? acquisition = null, lastRelease = null, sentAt = null;
        Trigger? trigger = null;
        int next = 0, callback = 0, nativeCount = 0, nativeFills = 0, filled = 0;
        Stage? offer = null;
        long? lastSequence = null;
        bool incompleteHeldObservation = false;

        Book Read()
        {
            var b = processor.ReadControlState();
            return new(b.EntryControl, b.HeldUnits, b.WorkingOrder is { Side: "buy" } w ? w.Outstanding : 0, b.WorkingOrder);
        }

        Native Apply(PaperAction action, QuoteAudit audit)
        {
            int index = ++nativeCount;
            enteringNative?.Invoke(arm, "apply", action.Id);
            var result = processor.Apply(action, index, audit);
            var fill = ledger.Take(index);
            Require(result.Filled == (fill is not null) && result.Audit.Line == action.Line);
            if (fill is not null)
            {
                Require(result.Outcome == "accepted" && fill.Id == action.Id && fill.OrderId == action.OrderId &&
                    fill.Units == action.Units && fill.Price > 0 &&
                    fill.Price == (fill.Side == "buy" ? audit.Quote.Ask : audit.Quote.Bid));
                nativeFills++;
            }
            var after = Read();
            Require(after.HeldUnits == result.HeldAfter && after.ContingentBuyUnits == result.ReservedBuyAfter);
            return new(action.Id, action.Line, action.Type, action.OrderId, action.Side, action.Units, result.Outcome,
                result.Reason, index, fill, after);
        }

        foreach (var audit in input.Tape)
        {
            var q = audit.Quote;
            BigInteger? bid = audit.EntryDataReady ? PaperMoney.Scaled(q.Bid) : null;
            var cut = new Cut(audit.Line, q.Sequence, q.EventAtUtc, q.ReceivedAtUtc, audit.Result,
                bid is { } amount ? PaperMoney.Format(amount) : null);
            var beforeActions = Read();
            if (trigger is null && beforeActions.HeldUnits > 0 &&
                (bid is null || acquisition is null || !Later(cut, acquisition) ||
                    lastSequence is long priorSequence && q.Sequence - 1 > priorSequence))
                incompleteHeldObservation = true;
            string stopEvidence;
            if (beforeActions.HeldUnits == 0) stopEvidence = "noHeldUnitsAtThisCut";
            else if (bid is null) stopEvidence = "heldPriceUnknownAtNonReadyCut";
            else if (acquisition is null || !Later(cut, acquisition)) stopEvidence = "quoteNotStrictlyAfterActualAcquisition";
            else if (trigger is not null) stopEvidence = "triggerAlreadyObserved";
            else if (bid > input.Stop) stopEvidence = "readyBidAboveTrigger";
            else
            {
                stopEvidence = incompleteHeldObservation
                    ? "triggerObservedAtReadyQuoteAfterUnavailableOrDiscontinuousEvidence"
                    : "triggerObservedAtReadyQuote";
                enteringNative?.Invoke(arm, "drain", audit.Line.ToString(CultureInfo.InvariantCulture));
                var disposition = processor.ApplyEntryControl(PaperEntryControl.Draining);
                var drained = Read();
                Require(drained.HeldUnits == beforeActions.HeldUnits &&
                    drained.ContingentBuyUnits == beforeActions.ContingentBuyUnits &&
                    drained.WorkingOrder == (beforeActions.WorkingOrder is { Side: "buy" } pending
                        ? pending with { CancelPending = true } : beforeActions.WorkingOrder));
                trigger = new(cut, acquisition, beforeActions, drained, disposition, incompleteHeldObservation);
            }
            observations.Add(new(cut, beforeActions, stopEvidence));
            lastSequence = q.Sequence;

            // Inspect the sealed offer before common actions on this physical row.
            // A cancellation or acquisition from this same row cannot make it eligible.
            if (input.Exit.Offer is { } request && request.PhysicalLine == audit.Line)
            {
                var state = Read();
                Native? sent = null;
                string status;
                if (trigger is null) status = "triggerNotYetObservedAtOffer";
                else if (bid is null) status = "offerQuoteNonReady";
                else if (!Later(cut, trigger.Cut)) status = "offerNotStrictlyAfterTrigger";
                else if (state.WorkingOrder is not null) status = "nativeSlotStillWorking";
                else if (lastRelease is { } release && !Later(cut, release)) status = "offerNotStrictlyAfterSlotRelease";
                else if (state.HeldUnits != request.Units) status = "fixedOfferQuantityDoesNotMatchHeld";
                else
                {
                    sent = Apply(new(audit.Line, "submit", request.Id, request.OrderId, "sell", request.Units), audit);
                    status = sent.Outcome == "accepted" ? "nativeRestingSellAccepted" : "nativeOfferRejected";
                    if (sent.Outcome == "accepted")
                    {
                        sentAt = cut;
                        Require(sent.Fill is null && sent.After.HeldUnits == state.HeldUnits &&
                            sent.After.WorkingOrder is { Side: "sell" } w && w.OrderId == request.OrderId &&
                            w.Outstanding == request.Units);
                    }
                }
                offer = new(cut, "offer", request.Id, request.Units, status, sent, state, Read());
                stages.Add(offer);
            }

            while (callback < input.Exit.Callbacks.Length && input.Exit.Callbacks[callback].PhysicalLine == audit.Line)
            {
                var received = input.Exit.Callbacks[callback++];
                var state = Read();
                Native? called = null;
                string status;
                if (sentAt is null) status = "noAcceptedExitToFill";
                else if (bid is null) status = "callbackQuoteNonReady";
                else if (!Later(cut, sentAt)) status = "callbackNotStrictlyAfterAcceptance";
                else if (state.WorkingOrder is not { Side: "sell" } w || w.OrderId != input.Exit.Offer!.OrderId)
                    status = "sealedExitNoLongerWorking";
                else if (received.Units > w.Outstanding) status = "callbackExceedsNativeLeaves";
                else if (bid < floor) status = "readyBidBelowSellLimit";
                else
                {
                    called = Apply(new(audit.Line, "fill", received.Id, w.OrderId, null, received.Units), audit);
                    status = called.Fill is null ? "nativeCallbackRejected" : "nativeFillObserved";
                    if (called.Fill is { } executed)
                    {
                        Require(executed.Side == "sell" && called.After.HeldUnits == state.HeldUnits - executed.Units);
                        filled = checked(filled + executed.Units);
                    }
                }
                stages.Add(new(cut, "callback", received.Id, received.Units, status, called, state, Read()));
            }

            while (next < input.Scenario.Actions.Length && input.Scenario.Actions[next].Line == audit.Line)
            {
                var before = Read();
                var acted = Apply(input.Scenario.Actions[next++], audit);
                if (before.HeldUnits == 0 && acted.After.HeldUnits > 0)
                {
                    Require(acquisition is null && acted.Fill is { Side: "buy" });
                    acquisition = cut;
                }
                if (before.WorkingOrder is { Side: "buy" } && acted.After.WorkingOrder is null)
                {
                    Require(acted.Outcome == "accepted" && (acted.Type is "confirmCancel" or "fill"));
                    lastRelease = cut;
                }
                management.Add(acted);
            }
        }

        Require(next == input.Scenario.Actions.Length && callback == input.Exit.Callbacks.Length);
        enteringNative?.Invoke(arm, "complete", "");
        processor.Complete(input.Scenario, input.Plan.MaxQuoteAgeMs, nativeCount);
        var end = Read();
        string exitState = sentAt is null ? offer?.Disposition ?? "noSealedOffer"
            : filled == input.Exit.Offer!.Units ? "fullyFilledInFixture"
            : filled == 0 ? "workingUnfilledInFixture" : "workingPartiallyFilledInFixture";
        return new(arm, PaperMoney.Format(floor), acquisition, trigger, observations.ToArray(), management.ToArray(),
            stages.ToArray(), nativeCount, nativeFills, PinnedSyntheticInput.Hash(Utf8.GetBytes(output.ToString())), filled,
            exitState, (end.HeldUnits,end.WorkingOrder) switch
            {
                (0,null) => "fixtureZeroHeldNoWorkingOrder",
                (0,_) => "noHeldUnitsButWorkingOrderRemains",
                (_,null) => "heldUnitsWithoutWorkingExit",
                (_,{ Side: "sell" }) => "heldUnitsAndWorkingExitRemain",
                _ => "heldUnitsAndWorkingBuyRemain"
            }, end);
    }

    private static bool Later(Cut current, Cut prior) =>
        current.Line > prior.Line && current.EventAtUtc > prior.ReceiptAtUtc && current.ReceiptAtUtc > prior.ReceiptAtUtc;

    private static Inputs Preflight(byte[][] raw, string[] pins)
    {
        Require(raw.Length == 4 && pins.Length == 4 && pins.All(PinnedSyntheticInput.IsPin) &&
            pins.Distinct(StringComparer.Ordinal).Count() == 4);
        for (int i = 0; i < 4; i++)
            Require(raw[i].Length > 0 && raw[i].Length <= ByteLimits[i] && PinnedSyntheticInput.Hash(raw[i]) == pins[i]);
        var plan = JsonSerializer.Deserialize<Plan>(raw[0], Json);
        var exit = JsonSerializer.Deserialize<ExitTape>(raw[3], Json);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticPaperProtectiveLimitPlan", Source: Source, Instrument: Instrument,
                MaxQuoteAgeMs: >= 1 and <= 60_000, MaxPotentialUnits: > 0 } ||
            exit is not { SchemaVersion: 1, Kind: "syntheticPaperProtectiveLimitExit", Source: ExitSource,
                Instrument: Instrument, Callbacks.Length: <= Limit } ||
            !DateOnly.TryParseExact(plan.FixtureDateUtc,"yyyy-MM-dd",CultureInfo.InvariantCulture,DateTimeStyles.None,out var day))
            throw Refuse();
        Require(plan.QuoteSha256 == pins[1] && plan.ScenarioSha256 == pins[2] && plan.ExitSha256 == pins[3] &&
            exit.QuoteSha256 == pins[1] && exit.ScenarioSha256 == pins[2] && exit.FixtureDateUtc == plan.FixtureDateUtc);
        var stop = SyntheticPaperCostBasis.ReadExactFixtureMoney(plan.StopBid);
        var low = SyntheticPaperCostBasis.ReadExactFixtureMoney(plan.LowerSellLimit);
        var high = SyntheticPaperCostBasis.ReadExactFixtureMoney(plan.HigherSellLimit);
        Require(stop.Sign > 0 && low.Sign > 0 && high > low);

        _ = Utf8.GetCharCount(raw[1]);
        var scenario = PaperScenario.DecodeCaptured(raw[1], raw[2]);
        Require(scenario.Quotes.Length is >= 1 and <= Limit && scenario.Actions.Length <= Limit &&
            scenario.Quotes.All(q => q.Length is > 0 and <= 4096));
        var tape = new QuoteReplayReader(plan.MaxQuoteAgeMs).Read(scenario.Quotes).ToArray();
        Require(tape.All(a => a.Quote.Source == Source && a.Quote.Instrument == Instrument &&
            DateOnly.FromDateTime(a.Quote.EventAtUtc.UtcDateTime) == day &&
            DateOnly.FromDateTime(a.Quote.ReceivedAtUtc.UtcDateTime) == day));
        var ids = new Dictionary<(bool Operator, string Id), PaperAction>();
        var versions = new HashSet<string>(StringComparer.Ordinal);
        var commonKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var a in scenario.Actions)
        {
            Require(a.Line <= tape.Length && (a.Type != "submit" || a.Side == "buy"));
            if (!ids.TryAdd((a.Operator,a.Id),a))
                Require(a.SamePayload(ids[(a.Operator,a.Id)]));
            if (a.Type == "submit") versions.Add(a.OrderId);
            Require(versions.Contains(a.OrderId));
            commonKeys.Add(a.Id);
            commonKeys.Add(a.OrderId);
        }

        if (exit.Offer is { } offer)
        {
            Require(offer.PhysicalLine >= 1 && offer.PhysicalLine <= tape.Length &&
                Id(offer.Id) && Id(offer.OrderId) && offer.Units > 0 && offer.Units <= plan.MaxPotentialUnits &&
                commonKeys.Add(offer.Id) && commonKeys.Add(offer.OrderId));
            int previous = offer.PhysicalLine - 1;
            foreach (var c in exit.Callbacks)
            {
                Require(c is not null && c.PhysicalLine > previous && c.PhysicalLine <= tape.Length &&
                    c.Units > 0 && c.Units <= offer.Units && Id(c.Id) && commonKeys.Add(c.Id));
                previous = c.PhysicalLine;
            }
        }
        else Require(exit.Callbacks.Length == 0);
        return new(plan, exit, scenario, tape, stop, low, high);
    }

    private sealed class CapturedLedger(StringWriter output) : PaperLedger(output)
    {
        private int index;
        private PaperFill? latest;
        public override void Action(int i, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? working, int position)
        {
            base.Action(i, action, audit, outcome, reason, originalIndex, fill, order, working, position);
            (index, latest) = (i, fill);
        }

        internal PaperFill? Take(int expected)
        {
            Require(index == expected);
            var fill = latest;
            (index, latest) = (0, null);
            return fill;
        }
    }

    private static bool Id(string s) => s.Length is >= 1 and <= 64 &&
        s.All(c => char.IsAsciiLetterOrDigit(c) || c is '.' or '-' or '_');

    private static void Require([DoesNotReturnIf(false)] bool ok)
    {
        if (!ok) throw Refuse();
    }
    private static InvalidDataException Refuse() => new("Expected a closed and pinned synthetic protective-limit fixture.");
}
