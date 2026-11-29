using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.PaperSessionBoundaryEvidence;

internal static class SessionBoundary
{
    private const string Source = "synthetic", Symbol = "DEMO", Basis = "fixtureUtc100nsSinceMidnight";
    private const int Limit = 128;
    private static readonly int[] ByteLimits = [8192, 128 << 10, 64 << 10, 8192];
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };

    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument, string SessionId, string DateUtc,
        int MaxQuoteAgeMs, int MaxPotentialUnits, string QuoteSha256, string ManagementSha256, string CalendarSha256, Reduction Reduction);
    private sealed record Reduction(int QuoteLine, string Id, string OrderId, int Units, Callback[] Callbacks);
    private sealed record Callback(int QuoteLine, string Id, int Units);
    private sealed record Calendar(int SchemaVersion, string Kind, string Source, string Instrument, string SessionId,
        string DateUtc, string ClockBasis, string QuoteSha256, long OpenTick, long EntryCutoffTick, long SessionEndTick, Pulse[] Pulses);
    private sealed record Pulse(string Id, int AfterQuoteLine, long Tick);
    private sealed record Quote(QuoteAudit Audit, long SourceTick, long ReceiptTick) { public int Line => (int)Audit.Line; }
    private sealed record Inputs(Plan Plan, Calendar Calendar, Quote[] Quotes, PaperAction[] Actions);
    private sealed record Cut(string Kind, int PhysicalQuoteLine, long Tick, string? PulseId);
    private sealed record Book(PaperEntryControl EntryControl, int HeldUnits, int ContingentBuyUnits, PaperOrder? Working);
    private sealed record EntryStop(Cut Observed, Book Before, Book After, string NativeDisposition);
    private sealed record ObservedEnd(Cut Observed, Book BeforeActions);
    private sealed record ReductionAnchor(int QuoteLine, long ReceiptTick);
    private sealed record NativeResult(int Index, int QuoteLine, string Id, string OrderId, string Type, string? Side, int? Units,
        string Outcome, string? Reason, PaperUnitCapEvaluation? UnitCap, PaperFill? Fill, PaperOrder? Order, Book After);
    private sealed record Arm(string Policy, EntryStop? Cutoff, ObservedEnd? SessionEnd, int NativeActions, object[] Rows, Book Final,
        string FinalDisposition);

    internal static void Write(string[] args, Stream output)
    {
        var pins = new[] { args[2], args[4], args[6], args[8] };
        var roles = new[] { "session plan", "session quotes", "session management", "session calendar" };
        var captured = new byte[4][];
        Require(pins.Distinct(StringComparer.Ordinal).Count() == 4);
        for (int i = 0; i < roles.Length; i++)
            captured[i] = PinnedSyntheticInput.Read(args[1 + 2 * i], ByteLimits[i], pins[i], roles[i]);
        WriteCaptured(captured, pins, output, null);
    }

    // Test observation surrounds actual PaperOrderProcessor calls, not parser, report, or label counters.
    internal static void WriteCaptured(byte[][] captured, string[] pins, Stream output, Action<string, string, string>? onNative)
    {
        var inputs = Preflight(captured, pins);
        var close = Run(inputs, true, onNative);
        var hold = Run(inputs, false, onNative);
        Require(close.Cutoff == hold.Cutoff);
        var bytes = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticPaperSessionBoundary", syntheticOnly = true,
            source = Source, instrument = Symbol, inputs.Plan.SessionId, inputs.Plan.DateUtc, clockBasis = Basis,
            inputs.Calendar.OpenTick, inputs.Calendar.EntryCutoffTick, inputs.Calendar.SessionEndTick,
            inputs.Plan.MaxQuoteAgeMs, inputs.Plan.MaxPotentialUnits,
            pins = new { planSha256 = pins[0], quoteSha256 = pins[1], managementSha256 = pins[2], calendarSha256 = pins[3] },
            closeAttempt = close, holdResidual = hold,
            realCalendarVerified = false, afterHoursOrOvernightCoverageVerified = false,
            realFlatnessVerified = false, shutdownSafetyVerified = false, tradingAuthority = false
        }, Json);
        Require(bytes.Length < 1 << 20);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static Inputs Preflight(byte[][] captured, string[] pins)
    {
        Require(captured.Length == 4 && pins.Length == 4 && pins.All(PinnedSyntheticInput.IsPin) &&
            pins.Distinct(StringComparer.Ordinal).Count() == 4);
        for (int i = 0; i < 4; i++)
            Require(captured[i].Length > 0 && captured[i].Length <= ByteLimits[i] &&
                PinnedSyntheticInput.Hash(captured[i]) == pins[i]);
        var plan = JsonSerializer.Deserialize<Plan>(captured[0], Json);
        var cal = JsonSerializer.Deserialize<Calendar>(captured[3], Json);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticPaperSessionPlan", Source: Source, Instrument: Symbol,
                MaxQuoteAgeMs: >= 1 and <= 60_000, MaxPotentialUnits: >= 1 and <= 64,
                Reduction: { Units: >= 1 and <= 64, Callbacks.Length: <= Limit } } ||
            cal is not { SchemaVersion: 1, Kind: "syntheticPaperSessionCalendar", Source: Source, Instrument: Symbol,
                ClockBasis: Basis, Pulses.Length: <= Limit } ||
            !DateOnly.TryParseExact(plan.DateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day))
            throw Refuse();
        var reduction = plan.Reduction;
        Require(ValidId(plan.SessionId) && plan.SessionId == cal.SessionId && plan.DateUtc == cal.DateUtc &&
            plan.QuoteSha256 == pins[1] && plan.ManagementSha256 == pins[2] && plan.CalendarSha256 == pins[3] &&
            cal.QuoteSha256 == pins[1] && InDay(cal.OpenTick) && InDay(cal.EntryCutoffTick) && InDay(cal.SessionEndTick) &&
            cal.OpenTick < cal.EntryCutoffTick && cal.EntryCutoffTick < cal.SessionEndTick &&
            ValidId(reduction.Id) && ValidId(reduction.OrderId) && reduction.Id != reduction.OrderId &&
            reduction.Units <= plan.MaxPotentialUnits);
        // Reject alternative encodings up front; all native capture is the same
        // strict UTF-8, finite physical quote stream, regardless of later decisions.
        Require(!captured[1].AsSpan().StartsWith(new byte[] { 0xef, 0xbb, 0xbf }));
        _ = StrictUtf8.GetCharCount(captured[1]);
        var scenario = PaperScenario.DecodeCaptured(captured[1], captured[2]);
        Require(scenario.Quotes.Length is >= 1 and <= Limit && scenario.Actions.Length <= Limit &&
            scenario.Quotes.All(q => q.Length is >= 1 and <= 4096) &&
            reduction.QuoteLine >= 1 && reduction.QuoteLine <= scenario.Quotes.Length);
        long midnight = day.ToDateTime(TimeOnly.MinValue, DateTimeKind.Utc).Ticks;
        var quotes = new QuoteReplayReader(plan.MaxQuoteAgeMs).Read(scenario.Quotes).Select(audit =>
        {
            var q = audit.Quote;
            long source = q.EventAtUtc.UtcTicks - midnight, received = q.ReceivedAtUtc.UtcTicks - midnight;
            Require(q.Source == Source && q.Instrument == Symbol && InDay(source) && InDay(received));
            return new Quote(audit, source, received);
        }).ToArray();

        var actionIds = new Dictionary<(bool, string), PaperAction>();
        var nativeIdentities = new HashSet<string>(StringComparer.Ordinal) { reduction.Id, reduction.OrderId };
        foreach (var action in scenario.Actions)
        {
            Require(action.Line <= quotes.Length && action.Units is null or <= 64 &&
                action.Id != reduction.Id && action.Id != reduction.OrderId &&
                action.OrderId != reduction.Id && action.OrderId != reduction.OrderId);
            var key = (action.Operator, action.Id);
            if (!actionIds.TryAdd(key, action)) Require(action.SamePayload(actionIds[key]));
            nativeIdentities.Add(action.Id);
            nativeIdentities.Add(action.OrderId);
        }
        var callbacks = new Dictionary<string, int>(StringComparer.Ordinal);
        int previousLine = reduction.QuoteLine - 1;
        foreach (var c in reduction.Callbacks)
        {
            Require(c is not null && ValidId(c.Id) && !nativeIdentities.Contains(c.Id) &&
                c.Units >= 1 && c.Units <= reduction.Units && c.QuoteLine >= previousLine &&
                c.QuoteLine >= reduction.QuoteLine && c.QuoteLine <= quotes.Length);
            previousLine = c!.QuoteLine;
            if (!callbacks.TryAdd(c.Id, c.Units)) Require(callbacks[c.Id] == c.Units);
        }
        var pulses = new Dictionary<string, Pulse>(StringComparer.Ordinal);
        long previous = -1;
        foreach (var p in cal.Pulses)
        {
            Require(p is not null && ValidId(p.Id) && InDay(p.Tick) && p.Tick >= previous &&
                p.AfterQuoteLine >= 0 && p.AfterQuoteLine <= quotes.Length &&
                (p.AfterQuoteLine == 0 || quotes[p.AfterQuoteLine - 1].ReceiptTick < p.Tick) &&
                (p.AfterQuoteLine == quotes.Length || p.Tick < quotes[p.AfterQuoteLine].ReceiptTick));
            if (pulses.TryAdd(p!.Id, p)) Require(p.Tick > previous);
            else Require(pulses[p.Id] == p);
            previous = p.Tick;
        }
        return new(plan, cal, quotes, scenario.Actions);
    }

    private static Arm Run(Inputs input, bool attemptClose, Action<string, string, string>? onNative)
    {
        string policy = attemptClose ? "closeAttempt" : "holdResidual";
        var calendar = input.Calendar;
        var reduction = input.Plan.Reduction;
        var nativeLedger = new NativeLedger();
        var paper = new PaperOrderProcessor(nativeLedger, input.Plan.MaxPotentialUnits);
        var rows = new List<object>();
        EntryStop? cutoff = null;
        ObservedEnd? end = null;
        ReductionAnchor? acceptedReduction = null;
        Quote? slotRelease = null;
        int nativeIndex = 0, nextAction = 0, nextPulse = 0, nextCallback = 0;
        var seenPulses = new HashSet<string>(StringComparer.Ordinal);
        var seenCallbacks = new HashSet<string>(StringComparer.Ordinal);
        var seenManagement = new HashSet<(bool, string)>();

        Book BookNow()
        {
            var state = paper.ReadControlState();
            return new(state.EntryControl, state.HeldUnits,
                state.WorkingOrder is { Side: "buy" } buy ? buy.Outstanding : 0, state.WorkingOrder);
        }

        string? Observe(Cut observed)
        {
            string? transition = null;
            if (cutoff is null && observed.Tick >= calendar.EntryCutoffTick)
            {
                var before = BookNow();
                onNative?.Invoke(policy, "drain", observed.PulseId ?? $"quote:{observed.PhysicalQuoteLine}");
                string disposition = paper.ApplyEntryControl(PaperEntryControl.Draining);
                var after = BookNow();
                Require(after == before with { EntryControl = PaperEntryControl.Draining,
                    Working = before.Working is { Side: "buy" } buy ? buy with { CancelPending = true } : before.Working });
                cutoff = new(observed, before, after, disposition);
                transition = "entryCutoff";
            }
            if (end is null && observed.Tick >= calendar.SessionEndTick)
            {
                end = new(observed, BookNow());
                transition = transition is null ? "sessionEnd" : "entryCutoffAndSessionEnd";
            }
            return transition;
        }

        void ObservePulsesAfter(int line)
        {
            while (nextPulse < calendar.Pulses.Length && calendar.Pulses[nextPulse].AfterQuoteLine == line)
            {
                var pulse = calendar.Pulses[nextPulse++];
                bool duplicate = !seenPulses.Add(pulse.Id);
                string? transition = duplicate ? null : Observe(new("pulse", line, pulse.Tick, pulse.Id));
                rows.Add(new { kind = "clock", pulse.Id, pulse.AfterQuoteLine, pulse.Tick, duplicate, transition, after = BookNow() });
            }
        }

        NativeResult Apply(string role, PaperAction action, Quote quote)
        {
            var before = BookNow();
            int index = ++nativeIndex;
            onNative?.Invoke(policy, role, action.Id);
            var result = paper.Apply(action, index, quote.Audit);
            var (fill, order) = nativeLedger.At(index);
            var after = BookNow();
            Require(after.HeldUnits == result.HeldAfter && after.ContingentBuyUnits == result.ReservedBuyAfter &&
                result.Filled == (fill is not null));
            if (before.Working is not null && after.Working is null && result.Outcome == "accepted")
                slotRelease = quote;
            return new(index, quote.Line, action.Id, action.OrderId, action.Type, action.Side, action.Units,
                result.Outcome, result.Reason, result.UnitCap, fill, order, after);
        }

        string? PriceWindow(Quote quote) =>
            quote.ReceiptTick < calendar.OpenTick || quote.SourceTick < calendar.OpenTick ? "beforeSessionOpen" :
            quote.ReceiptTick >= calendar.SessionEndTick || quote.SourceTick >= calendar.SessionEndTick ? "atOrAfterSessionEnd" : null;

        string? CloseVeto(Quote quote, Book before)
        {
            if (!attemptClose) return "holdPolicyNoAutomaticReduction";
            if (PriceWindow(quote) is { } window) return window;
            if (cutoff is not { } stop || quote.Line <= stop.Observed.PhysicalQuoteLine ||
                quote.ReceiptTick <= stop.Observed.Tick) return "notStrictlyAfterObservedCutoff";
            if (!quote.Audit.EntryDataReady) return "quoteNotReady";
            if (quote.SourceTick <= stop.Observed.Tick) return "sourceNotAfterObservedCutoff";
            if (before.Working is not null) return "workingSlotNotClear";
            if (slotRelease is { } release && (quote.Line <= release.Line || quote.SourceTick <= release.ReceiptTick))
                return "notAfterNativeSlotRelease";
            return before.HeldUnits != reduction.Units ? "holdingDoesNotMatchSealedReduction" : null;
        }

        ObservePulsesAfter(0);
        foreach (var quote in input.Quotes)
        {
            int line = quote.Line;
            string? transition = Observe(new("quote", line, quote.ReceiptTick, null));
            rows.Add(new { kind = "quote", quoteLine = line, quote.Audit.Quote.Sequence, quoteResult = quote.Audit.Result,
                quote.SourceTick, quote.ReceiptTick, transition, beforeActions = BookNow() });

            // There is exactly one sealed offer, evaluated before native actions
            // on that row. A same-row cancel can neither retroactively clear it
            // nor cause automatic repricing at a later row.
            if (line == reduction.QuoteLine)
            {
                string? withheld = CloseVeto(quote, BookNow());
                NativeResult? result = null;
                if (withheld is null)
                {
                    result = Apply("closeSubmit", new(line, "submit", reduction.Id, reduction.OrderId, "sell", reduction.Units), quote);
                    if (result.Outcome == "accepted") acceptedReduction = new(line, quote.ReceiptTick);
                }
                rows.Add(new { kind = "sealedCloseOffer", quoteLine = line, reduction.Id, reduction.OrderId, reduction.Units,
                    withheld, result, after = BookNow() });
            }
            while (nextAction < input.Actions.Length && input.Actions[nextAction].Line == line)
            {
                var action = input.Actions[nextAction++];
                string? withheld = !seenManagement.Add((action.Operator, action.Id)) ? "duplicateManagement" :
                    action.Type is "submit" or "fill" ? PriceWindow(quote) : null;
                // A fresh authored protective sell is not a session-end offer.
                // This fixture permits it only on the pre-cutoff ordinary path;
                // its already-working fills and cancellations remain admissible.
                if (withheld is null && action is { Type: "submit", Side: "sell" } && cutoff is not null)
                    withheld = "noNewOrdinarySellAfterCutoff";
                var result = withheld is null ? Apply("management", action, quote) : null;
                rows.Add(new { kind = "management", quoteLine = line, action.Id, action.OrderId, action.Type, action.Side, action.Units,
                    withheld, result, after = BookNow() });
            }
            while (nextCallback < reduction.Callbacks.Length && reduction.Callbacks[nextCallback].QuoteLine == line)
            {
                var callback = reduction.Callbacks[nextCallback++];
                string? withheld = !seenCallbacks.Add(callback.Id) ? "duplicateCloseCallback" :
                    !attemptClose ? "holdPolicyNoAutomaticReduction" :
                    PriceWindow(quote) is { } window ? window :
                    acceptedReduction is not { } anchor ? "noAcceptedCloseOffer" :
                    line <= anchor.QuoteLine || quote.ReceiptTick <= anchor.ReceiptTick ? "notLaterThanCloseOffer" :
                    !quote.Audit.EntryDataReady ? "quoteNotReady" :
                    quote.SourceTick <= anchor.ReceiptTick ? "sourceNotAfterCloseOffer" : null;
                var result = withheld is null
                    ? Apply("closeCallback", new(line, "fill", callback.Id, reduction.OrderId, null, callback.Units), quote) : null;
                rows.Add(new { kind = "sealedCloseCallback", quoteLine = line, callback.Id, callback.Units,
                    withheld, result, after = BookNow() });
            }
            ObservePulsesAfter(line);
        }
        Require(nextAction == input.Actions.Length && nextCallback == reduction.Callbacks.Length && nextPulse == calendar.Pulses.Length);
        var final = BookNow();
        return new(policy, cutoff, end, nativeIndex, rows.ToArray(), final,
            final.Working is not null ? "workingLeavesRemainInFixture" :
            final.HeldUnits != 0 ? "positionRemainsInFixture" : "noModeledPositionOrWorkingLeaves");
    }

    private sealed class NativeLedger() : PaperLedger(TextWriter.Null)
    {
        private int lastIndex;
        private PaperFill? fill;
        private PaperOrder? order;
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? nativeFill, PaperOrder? nativeOrder, PaperOrder? workingOrder, int position)
            => (lastIndex, fill, order) = (index, nativeFill, nativeOrder);

        internal (PaperFill?, PaperOrder?) At(int index)
        {
            Require(lastIndex == index);
            return (fill, order);
        }
    }

    private static bool InDay(long ticks) => ticks >= 0 && ticks < TimeSpan.TicksPerDay;
    private static bool ValidId(string id) => id.Length is >= 1 and <= 64 &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_' or '.');
    private static void Require(bool condition) { if (!condition) throw Refuse(); }
    private static InvalidDataException Refuse() => new("Invalid session-boundary fixture.");
}
