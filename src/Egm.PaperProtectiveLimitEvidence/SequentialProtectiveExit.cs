using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.PaperProtectiveLimitEvidence;

// This sealed alternative-arm rehearsal never runs orders outside its local synthetic processor.
internal static class SequentialProtectiveExit
{
    private static readonly string[] Pins =
    [
        "f8605a97d6f090d879d8d87360a9f5aea1b9496b0976bd31cfc8f9ad64a9d3a1",
        "29e8e67be9ae37d5b4c9f6660e2f9d0db41b2a650206d066729d7b68f037000b",
        "70811b516fe1e9f529a359ca6adf53cbff7a1de4195e4e07d33f17c13daf26f1",
        "dd06824cf045041e300da40220d7009c158867e8c500115f765108fc142a9ed2"
    ];
    private static readonly int[] Limits = [4096, 32768, 4096, 16384];
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json)
    {
        MaxDepth = 12
    };
    private const string Entry = "ENTRY", Target = "TARGET", Backup = "BACKUP";
    private const int Age = 250, Stop = 9500, TargetFloor = 10000, BackupFloor = 9000;
    private const int MinDelay = 2000, MaxDelay = 4000;

    private sealed record Scope(string Account, string Epoch, string Instrument, string Group, string Run);
    private sealed record Scheduled(int Line, string Id, string OrderId, int? Units = null);
    private sealed record Retry(int ArrivalLine, string Kind, int OriginalLine, string Id);
    private sealed record ArmInput(string Id, Scope Scope, Scheduled TargetCancelRequest, Scheduled TargetCallback,
        Scheduled? TargetConfirmation, Scheduled FallbackOffer, Scheduled[] FallbackCallbacks, Retry[] RepeatedObservations);
    private sealed record Alternatives(int SchemaVersion, string Kind, string QuoteSha256, string CommonSha256, ArmInput[] Cases);
    private sealed record Input(Scope Scope, string[] Quotes, QuoteAudit[] Audit, PaperAction[] Common, ArmInput[] Cases);
    private sealed record Cut(long Line, long Sequence, long SourceTicks, long ReceiptTicks, string QuoteVerdict, decimal? ReadyBidCents);
    private sealed record Book(string EntryMode, int HeldUnits, PaperOrder? Working);
    private sealed record Native(int ApplyOrdinal, Cut Cut, string Id, string OrderId, string Type, string Outcome,
        string? Reason, PaperFill? Fill, PaperOrder? ResultingOrder, Book Before, Book After);
    private sealed record OldTerminal(Cut Cut, Native Receipt, int ExactResidual, string Evidence);
    private sealed record Event(Cut Cut, string Label, string Disposition, Book Before, Book After, Native? Apply = null);
    private sealed record Row(Cut Cut, string TriggerObservation, string? TerminalClockDiagnostic, string AfterActionsCoverage, Book After);
    private sealed record Arm(string Id, Book End, OldTerminal? TargetTerminal, Row[] Rows, Event[] Events, Native[] Applies,
        string[] NativeLedgerLines, string NativeLedgerSha256, int ActualApplyCount, int ActualDrainCount,
        int AcceptedSellSubmits, int ActualNativeFills, int MaximumWorkingSellSlots, bool BackupAdmissionConsumed, string Outcome);

    private sealed record Captured(PaperAction Action, int Index, string Outcome, string? Reason, PaperFill? Fill,
        PaperOrder? Order, PaperOrder? Working, int Position);
    private sealed class CapturingLedger(TextWriter writer) : PaperLedger(writer)
    {
        public Captured? Last { get; private set; }

        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            base.Action(index, action, audit, outcome, reason, originalIndex, fill, order, workingOrder, position);
            Last = new(action, index, outcome, reason, fill, order, workingOrder, position);
        }
    }

    private sealed class OneAdmission
    {
        public bool Consumed { get; private set; }
        public bool TryTake()
        {
            if (Consumed) return false;
            Consumed = true;
            return true;
        }
    }

    internal static void Write(string[] args, Stream output)
    {
        // A caller cannot re-pin a new tape to this rehearsed authority profile.
        var supplied = new[] { args[2], args[4], args[6], args[8] };
        Require(supplied.SequenceEqual(Pins, StringComparer.Ordinal));
        string[] roles = ["sequential exit plan", "sequential exit quotes", "sequential exit common actions", "sequential exit arms"];
        var bytes = roles.Select((role, i) => PinnedSyntheticInput.Read(args[1 + 2 * i], Limits[i], Pins[i], role)).ToArray();
        var input = Preflight(bytes);
        var proof = ControlledRuleProof();
        var arms = input.Cases.Select(x => Run(input, x)).ToArray();
        var result = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticSingleSlotSequentialProtectiveHandoff",
            input.Scope, exactInputPins = Pins,
            postTerminalWindowMs = new[] { MinDelay, MaxDelay }, nativeQuoteMaxAgeMs = Age,
            targetContract = new { fixtureType = "sellLimit", minimumExecutableBidCents = TargetFloor },
            fallbackContract = new { fixtureType = "sellLimit", minimumExecutableBidCents = BackupFloor },
            firstTriggerBasis = "explicitFixedL4WithNativeReadyBid",
            controlledRuleProof = proof, arms,
            syntheticOnly = true, tradingAuthority = false, venueProtectionVerified = false, accountFlatnessVerified = false,
            atomicOcoAssumed = false, brokerOrderSent = false
        }, Json);
        Require(result.Length < 512 << 10);
        output.Write(result);
        output.WriteByte((byte)'\n');
    }

    private static Input Preflight(byte[][] bytes)
    {
        // Whole preflight precedes processor construction or any mutation.
        for (int i = 0; i < Pins.Length; ++i)
            Require(bytes[i].Length is > 0 && bytes[i][^1] == 10 && PinnedSyntheticInput.Hash(bytes[i]) == Pins[i]);
        using var plan = Parse(bytes[0]);
        using var common = Parse(bytes[2]);
        using var armCheck = Parse(bytes[3]);  // Closed duplicate-property check on the whole tape.
        var p = plan.RootElement;
        var c = common.RootElement;
        var scope = p.GetProperty("scope").Deserialize<Scope>(Json)!;
        var alternatives = armCheck.RootElement.Deserialize<Alternatives>(Json)!;
        Require(p.GetProperty("kind").GetString() == "egmSingleSlotProtectiveSwitchV1" &&
            p.GetProperty("quoteSha256").GetString() == Pins[1] && p.GetProperty("commonSha256").GetString() == Pins[2] &&
            p.GetProperty("alternativesSha256").GetString() == Pins[3] && c.GetProperty("quoteSha256").GetString() == Pins[1] &&
            p.GetProperty("capUnits").GetInt32() == 4 && p.GetProperty("bootstrapHeldUnits").GetInt32() == 0 &&
            p.GetProperty("maxQuoteAgeMilliseconds").GetInt32() == Age &&
            p.GetProperty("target").GetProperty("minimumExecutableBidCents").GetInt32() == TargetFloor &&
            p.GetProperty("fallback").GetProperty("minimumExecutableBidCents").GetInt32() == BackupFloor &&
            p.GetProperty("stop").GetProperty("triggerBidAtOrBelowCents").GetInt32() == Stop &&
            p.GetProperty("offer").GetProperty("terminalReceiptAgeMinimumMillisecondsInclusive").GetInt32() == MinDelay &&
            p.GetProperty("offer").GetProperty("terminalReceiptAgeMaximumMillisecondsInclusive").GetInt32() == MaxDelay &&
            alternatives is { SchemaVersion: 1, Kind: "egmSingleSlotProtectiveAlternativesV1" } &&
            alternatives.QuoteSha256 == Pins[1] && alternatives.CommonSha256 == Pins[2] &&
            alternatives.Cases.Length == 7 && alternatives.Cases.All(a => a.Scope == scope));

        var lines = new UTF8Encoding(false, true).GetString(bytes[1])[..^1].Split('\n');
        var audit = new QuoteReplayReader(Age).Read(lines).ToArray();
        Require(audit.Length == 14 && audit.Select(q => q.Line).SequenceEqual(Enumerable.Range(1,14).Select(i => (long)i)) &&
            audit.All(q => q.Quote.Source == "synthetic" && q.Quote.Instrument == scope.Instrument));
        for (int i=0; i<audit.Length; ++i)
            Require(audit[i].EntryDataReady == (i != 8));  // The sealed cohort has no native sequence gap.
        var actions = c.GetProperty("actions").EnumerateArray().Select(PaperScenario.ParseAction).ToArray();
        Require(actions.Length == 3 && actions[0] is { Line: 1, Type: "submit", OrderId: Entry, Side: "buy", Units: 4 } &&
            actions[1] is { Line: 2, Type: "fill", OrderId: Entry, Units: 4 } &&
            actions[2] is { Line: 3, Type: "submit", OrderId: Target, Side: "sell", Units: 4 });
        return new(scope,lines,audit,actions,alternatives.Cases);
    }

    private static JsonDocument Parse(byte[] bytes) =>
        JsonDocument.Parse(bytes, new JsonDocumentOptions { MaxDepth = 12, AllowDuplicateProperties = false });

    private static Cut ToCut(QuoteAudit audit) => new(audit.Line, audit.Quote.Sequence, audit.Quote.EventAtUtc.UtcTicks,
        audit.Quote.ReceivedAtUtc.UtcTicks, audit.Result.ToString(), audit.EntryDataReady ? audit.Quote.Bid * 100m : null);

    private static string TerminalClock(Cut current, Cut terminal)
    {
        if (current.Line <= terminal.Line || current.SourceTicks <= terminal.ReceiptTicks ||
            current.ReceiptTicks <= terminal.ReceiptTicks)
            return "notStrictlyAfterOriginalTerminal";
        var age = current.ReceiptTicks - terminal.ReceiptTicks;
        if (age < MinDelay * TimeSpan.TicksPerMillisecond) return "beforeSealedMinimumDelay";
        if (age > MaxDelay * TimeSpan.TicksPerMillisecond) return "pastSealedTerminalDeadline";
        return "eligibleTerminalClock";
    }

    private static bool Later(Cut current, Cut before) =>
        current.Line > before.Line && current.SourceTicks > before.ReceiptTicks && current.ReceiptTicks > before.ReceiptTicks;

    private static object ControlledRuleProof()
    {
        // A pure predicate test, deliberately not a native or Ready quote claim.
        // At receipt +2000ms, line/receipt/minimum are fixed and only source changes.
        // In the actual fixture L8 also misses minimum interval and isn't an offer.
        var t = new Cut(7,7,100,100,"controlledNotQuote",null);
        var two = t with { Line=8, ReceiptTicks=t.ReceiptTicks + 2000 * TimeSpan.TicksPerMillisecond };
        var equalSource = TerminalClock(two,t);
        var validMinimum = TerminalClock(two with { SourceTicks=t.ReceiptTicks + 1 },t);
        var max = two with { SourceTicks=t.ReceiptTicks + 1, ReceiptTicks=t.ReceiptTicks + 4000 * TimeSpan.TicksPerMillisecond };
        var validMaximum = TerminalClock(max,t);
        var afterMaximum = TerminalClock(max with { ReceiptTicks=max.ReceiptTicks+1 },t);
        var state = new OneAdmission();
        var injectedCount = 0;
        try
        {
            Require(state.TryTake());
            ++injectedCount;
            throw new ControlledFault();
        }
        catch (ControlledFault)
        {
            Require(!state.TryTake());
        }
        Require(equalSource == "notStrictlyAfterOriginalTerminal" && validMinimum == "eligibleTerminalClock" &&
            validMaximum == "eligibleTerminalClock" && afterMaximum == "pastSealedTerminalDeadline");
        return new { provenance = "controlledPredicateNoNativeCall", equalSource, validMinimum, validMaximum, afterMaximum,
            injectedCalls = injectedCount, cannotRetakeAfterControlledFault = state.Consumed };
    }

    private sealed class ControlledFault : Exception { }

    private static Arm Run(Input input, ArmInput arm)
    {
        using var memory = new StringWriter(CultureInfo.InvariantCulture) { NewLine = "\n" };
        var ledger = new CapturingLedger(memory);
        var processor = new PaperOrderProcessor(ledger, 4);
        var calls = new List<Native>();
        var rows = new List<Row>();
        var events = new List<Event>();
        var actionLog = new List<PaperAction>();
        var ticket = new OneAdmission();
        OldTerminal? terminal = null;
        Cut? targetSubmit = null, fallbackSubmit = null, entryFilled = null;
        bool triggered = false;
        int drains = 0, maxSellSlots = 0;
        string? offerDecision = null;

        Book Read()
        {
            var b = processor.ReadControlState();
            if (b.WorkingOrder is { Side: "sell" } w)
            {
                Require(w.Outstanding > 0 && w.Outstanding <= b.HeldUnits);
                maxSellSlots = Math.Max(1,maxSellSlots);
            }
            return new(b.EntryControl.ToString(),b.HeldUnits,b.WorkingOrder);
        }

        Native Apply(PaperAction action, QuoteAudit audit, Cut cut)
        {
            var before = Read();
            var result = processor.Apply(action,calls.Count+1,audit);
            var truth = ledger.Last!;
            var record = Read();
            Require(ReferenceEquals(truth.Action,action) && truth.Index == result.Index && truth.Outcome == result.Outcome &&
                truth.Reason == result.Reason && action.Line == audit.Line && truth.Working == record.Working &&
                truth.Position == record.HeldUnits && result.HeldAfter == record.HeldUnits && (truth.Fill is not null) == result.Filled);
            if (truth.Fill is {} fill)
                Require(result.Outcome == "accepted" && fill.Id == action.Id && fill.OrderId == action.OrderId &&
                    fill.Units == action.Units && fill.Price == (fill.Side == "buy" ? audit.Quote.Ask : audit.Quote.Bid));
            var captured = new Native(result.Index,cut,action.Id,action.OrderId,action.Type,result.Outcome,
                result.Reason,truth.Fill,truth.Order,before,record);
            calls.Add(captured);
            actionLog.Add(action);
            return captured;
        }

        void Mark(Cut cut,string label,string reason,Book before,Native? n = null) =>
            events.Add(new(cut,label,reason,before,Read(),n));

        void BindOldTerminal(Native n, string evidence)
        {
            Require(terminal is null && n.OrderId == Target && n.Outcome == "accepted" &&
                n.Before.Working is { Side: "sell", OrderId: Target, CancelPending: true } &&
                n.After.Working is null && n.ResultingOrder is { OrderId: Target, Side:"sell", Outstanding:0, CancelPending:false });
            var prior = n.Before.Working!;
            var o = n.ResultingOrder!;
            Require(o.Original == o.Filled + o.Canceled &&
                ((evidence == "explicitAcceptedTargetCancelConfirmation" && n.Type == "confirmCancel" && n.Fill is null &&
                    o.Lifecycle == "canceled" && o.Canceled == prior.Outstanding && o.Filled == prior.Filled &&
                    n.After.HeldUnits == n.Before.HeldUnits) ||
                 (evidence == "actualAcceptedFullTargetFill" && n.Type == "fill" && n.Fill?.Units == prior.Outstanding &&
                    o.Lifecycle == "filled" && o.Canceled == 0 && o.Filled == prior.Original &&
                    n.After.HeldUnits == 0)));
            terminal = new(n.Cut,n,n.After.HeldUnits,evidence);
        }

        foreach (var q in input.Audit)
        {
            var cut = ToCut(q);
            var l = cut.Line;
            var gate = cut.ReadyBidCents;
            var before = Read();
            string stopObservation = triggered ? "firstStopAlreadyLatched" : "stopNotLatched";
            if (l == 4)
            {
                Require(!triggered && entryFilled is not null && Later(cut, entryFilled) && gate is <= Stop &&
                    before is { HeldUnits:4, Working:{ OrderId:Target, Side:"sell", Outstanding:4, CancelPending:false } });
                triggered = true;
                ++drains;
                var disposition = processor.ApplyEntryControl(PaperEntryControl.Draining);
                Require(disposition == "workingSellUntouched" && Read() == (before with { EntryMode = "Draining" }));
                Mark(cut,"fixedL4Drain",disposition,before);
                stopObservation = "fixedFirstStopLatched";
            }

            var oldClock = terminal is { } t ? TerminalClock(cut,t.Cut) : null;
            if (l == arm.FallbackOffer.Line)
            {
                var offer = arm.FallbackOffer;
                var book = Read();
                Native? native = null;
                string reason;
                var old = terminal;
                if (!triggered) reason = "explicitStopNotLatched";
                else if (ticket.Consumed) reason = "backupAdmissionAlreadyConsumed";
                else if (book.Working is not null) reason = "originalTargetStillOccupiesNativeSlot";
                else if (old is null) reason = "originalTargetTerminalUnknown";
                else if (old.ExactResidual == 0 || book.HeldUnits == 0) reason = "noNonzeroResidualAfterOriginalTarget";
                else if (oldClock != "eligibleTerminalClock") reason = oldClock!;
                else if (gate is null) reason = "sealedOfferQuoteNonReady";
                else if (book.HeldUnits != old.ExactResidual || offer.Units != old.ExactResidual)
                    reason = "sealedOfferUnitsDoNotMatchResidual";
                else
                {
                    Require(ticket.TryTake());
                    native = Apply(new(l,"submit",offer.Id,offer.OrderId,"sell",offer.Units),q,cut);
                    if (native.Outcome == "accepted")
                    {
                        Require(native.Fill is null && native.After.HeldUnits == book.HeldUnits &&
                            native.After.Working is { Side:"sell", OrderId:Backup } b &&
                            b.Outstanding == offer.Units);
                        fallbackSubmit = cut;
                        reason = "actualBackupSellAcceptedUnfilled";
                    }
                    else reason = "nativeBackupOfferRejectedConsumed";
                }
                offerDecision = reason;
                Mark(cut,"soleSealedBackupOffer",reason,book,native);
            }

            foreach (var a in input.Common.Where(a=>a.Line == l))
            {
                var native = Apply(a,q,cut);
                Require(native.Outcome == "accepted");
                if (a is { OrderId:Entry, Type:"fill" })
                {
                    Require(native.Fill is { Side:"buy", Units:4 } && native.After.HeldUnits==4 && native.After.Working is null);
                    entryFilled = cut;
                }
                if (a is { OrderId:Target, Type:"submit" })
                {
                    Require(entryFilled is not null && native.Fill is null && native.After.Working is
                        { OrderId:Target, Side:"sell", Outstanding:4 });
                    targetSubmit = cut;
                }
                Mark(cut,a.Id,"actualNativeCommonAction",native.Before,native);
            }

            if (arm.TargetCancelRequest.Line == l)
            {
                var c = arm.TargetCancelRequest;
                var n = Apply(new(l,"requestCancel",c.Id,c.OrderId,null,null),q,cut);
                Require(n.Outcome == "accepted" && n.Fill is null && n.Before.HeldUnits == n.After.HeldUnits &&
                    n.Before.Working is { OrderId:Target, CancelPending:false } w &&
                    n.After.Working == (w with { CancelPending=true }));
                Mark(cut,"explicitTargetCancelRequest","requestedNotTerminal",n.Before,n);
            }
            if (arm.TargetCallback.Line == l)
            {
                var f = arm.TargetCallback;
                Require(targetSubmit is not null && Later(cut,targetSubmit) && gate is >= TargetFloor &&
                    Read().Working is { OrderId:Target, CancelPending:true } w && f.Units <= w.Outstanding);
                var n = Apply(new(l,"fill",f.Id,f.OrderId,null,f.Units),q,cut);
                Require(n.Outcome == "accepted" && n.Fill is { Side:"sell" } && n.After.HeldUnits == n.Before.HeldUnits-f.Units);
                if (n.After.Working is null)
                    BindOldTerminal(n,"actualAcceptedFullTargetFill");
                else
                    Require(n.After.Working is { OrderId:Target, CancelPending:true });
                Mark(cut,"sealedTargetCallback","actualTargetBidFillWhileCancelPending",n.Before,n);
            }
            if (arm.TargetConfirmation is {} ack && ack.Line == l)
            {
                var n = Apply(new(l,"confirmCancel",ack.Id,ack.OrderId,null,null),q,cut);
                if (n.Outcome == "accepted")
                    BindOldTerminal(n,"explicitAcceptedTargetCancelConfirmation");
                else
                    Require(terminal is { Evidence:"actualAcceptedFullTargetFill" } && n.Reason == "terminalOrder" &&
                        n.Before == n.After && n.Fill is null);
                Mark(cut,"explicitTargetConfirmation",n.Outcome == "accepted" ? "actualTerminalCancelConfirmed" :
                    "nativeRejectedConfirmationForAlreadyFilledTarget",n.Before,n);
            }

            foreach (var f in arm.FallbackCallbacks.Where(f=>f.Line == l))
            {
                var book = Read();
                string verdict;
                Native? action = null;
                if (fallbackSubmit is null) verdict = "noAdmittedBackupToFill";
                else if (!Later(cut,fallbackSubmit)) verdict = "notStrictlyAfterBackupSubmit";
                else if (gate is null) verdict = "sealedCallbackQuoteNonReady";
                else if (gate < BackupFloor) verdict = "readyBidBelowBackupSellLimit";
                else if (book.Working is not { Side:"sell", OrderId:Backup } b || f.Units > b.Outstanding)
                    verdict = "callbackDoesNotMatchActualBackupLeaves";
                else
                {
                    action = Apply(new(l,"fill",f.Id,f.OrderId,null,f.Units),q,cut);
                    Require(action.Outcome == "accepted" && action.Fill is { Side:"sell" } &&
                        action.After.HeldUnits == book.HeldUnits-f.Units);
                    verdict = "actualBackupBidFill";
                }
                Mark(cut,"sealedBackupCallback",verdict,book,action);
            }

            foreach (var retry in arm.RepeatedObservations.Where(x=>x.ArrivalLine == l))
            {
                Require(retry.Kind is "exactOfferRepeat" or "exactCallbackRepeat" && ticket.Consumed &&
                    calls.Count(n=>n.Id == retry.Id && n.Cut.Line == retry.OriginalLine && n.OrderId == Backup &&
                        (retry.Kind == "exactOfferRepeat" ? n.Type == "submit" : n.Type == "fill")) == 1);
                Mark(cut,retry.Kind,"originalReceiptRetainedNoNewNativeApply",Read());
            }

            var after = Read();
            string coverage = after.HeldUnits==0 ? "noFixtureResidualNotVerifiedFlat" :
                after.Working is { OrderId:Target, CancelPending:true } ? "originalExitCancelPendingStillExecutable" :
                after.Working is { OrderId:Target } ? "originalSellWorkingNotCoverageGuarantee" :
                after.Working is { OrderId:Backup } ? "backupSellWorkingNotCoverageGuarantee" :
                "fixtureCoverageGapKnownHeldNoWorkingExit";
            rows.Add(new(cut,stopObservation,oldClock,coverage,after));
        }
        Require(triggered && drains == 1 && offerDecision is not null);
        var scenario = new PaperScenario(Pins[1],input.Quotes,actionLog.ToArray()) { ScenarioSha256 = Pins[2] };
        processor.Complete(scenario,Age,calls.Count);
        var raw = memory.ToString();
        Require(raw.EndsWith('\n'));
        return new(arm.Id,Read(),terminal,rows.ToArray(),events.ToArray(),calls.ToArray(),raw[..^1].Split('\n'),
            PinnedSyntheticInput.Hash(Encoding.UTF8.GetBytes(raw)),calls.Count,drains,
            calls.Count(n=>n.Type=="submit" && n.OrderId!=Entry && n.Outcome=="accepted"),calls.Count(n=>n.Fill is not null),
            maxSellSlots,ticket.Consumed,offerDecision!);
    }

    private static void Require(bool ok)
    {
        if (!ok) throw new InvalidDataException("Closed sequential synthetic protective contract did not validate.");
    }
}
