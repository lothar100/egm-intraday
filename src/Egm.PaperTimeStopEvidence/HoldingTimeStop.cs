using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.PaperTimeStopEvidence;

internal static class HoldingTimeStop
{
    private const string Source = "synthetic", Instrument = "DEMO", Basis = "fixtureUtc100nsSinceMidnight";
    private const int Limit = 128;
    private static readonly int[] ByteLimits = [8192, 128 << 10, 64 << 10, 8192];
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 10 };

    private sealed record Plan(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc, string ClockBasis,
        int MaxQuoteAgeMs, int MaxPotentialUnits, long HoldingDurationTicks, string OpeningBuyOrderId,
        string ReducingOrderId, string ReducingIntentId, int ExpectedReducingUnits,
        string QuoteSha256, string ManagementSha256, string ClockSha256, Callback[] ExitFillCallbacks);
    private sealed record PulseFile(int SchemaVersion, string Kind, string Source, string Instrument, string FixtureDateUtc,
        string ClockBasis, string QuoteSha256, Pulse[] Pulses);
    private sealed record Pulse(string Id, int AfterQuoteLine, long Tick);
    private sealed record Callback(int QuoteLine, string Id, int Units);
    private sealed record BoundQuote(QuoteAudit Audit, long SourceTick, long ReceiptTick);
    private sealed record Book(PaperEntryControl EntryControl, int HeldUnits, int ContingentBuyUnits, PaperOrder? Working);
    private sealed record Cut(string Kind, long Tick, int PhysicalQuoteLine, string? PulseId);
    private sealed record Acquisition(int QuoteLine, string FillId, long ReceiptTick, int Units);
    private sealed record Stop(Cut Observed, long ScheduledDueTick, Book Before, Book After, string Disposition);
    private sealed record Intent(int QuoteLine, long ReceiptTick, int Units, string OrderId, string ActionId);
    private sealed record NativeResult(int Index, int QuoteLine, string Type, string Id, string OrderId, string? Side, int? Units,
        string Outcome, string? Reason, PaperUnitCapEvaluation? UnitCap, PaperFill? Fill, PaperOrder? Order, Book After);

    internal static void Write(string[] args, Stream output)
    {
        var expected = new[] { args[2], args[4], args[6], args[8] };
        Require(expected.Distinct(StringComparer.Ordinal).Count() == 4);
        var captured = new byte[4][];
        var roles = new[] { "time-stop plan", "time-stop quotes", "time-stop management", "time-stop clock" };
        for (int i = 0; i < roles.Length; i++)
            captured[i] = PinnedSyntheticInput.Read(args[1 + 2 * i], ByteLimits[i], expected[i], roles[i]);
        WriteCaptured(captured, expected, output, null);
    }

    // The actual CLI passes no observer. Offline tests can observe the native
    // call sent to the fixture processor, separately from structural preflight.
    internal static void WriteCaptured(byte[][] captured, string[] expected, Stream output, Action<string, string>? enteringNative)
    {
        Require(captured.Length == 4 && expected.Length == 4 && expected.All(PinnedSyntheticInput.IsPin) &&
            expected.Distinct(StringComparer.Ordinal).Count() == 4);
        for (int i = 0; i < 4; i++)
            Require(captured[i].Length > 0 && captured[i].Length <= ByteLimits[i] &&
                PinnedSyntheticInput.Hash(captured[i]) == expected[i]);

        var plan = JsonSerializer.Deserialize<Plan>(captured[0], Json);
        var clock = JsonSerializer.Deserialize<PulseFile>(captured[3], Json);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticPaperHoldingTimePlan", Source: Source, Instrument: Instrument,
                ClockBasis: Basis, MaxQuoteAgeMs: >= 1 and <= 60_000, MaxPotentialUnits: >= 1 and <= 64,
                HoldingDurationTicks: >= 1 and <= 3_000_000_000L, ExpectedReducingUnits: >= 1 and <= 64,
                ExitFillCallbacks.Length: <= Limit } ||
            clock is not { SchemaVersion: 1, Kind: "syntheticPaperHoldingClock", Source: Source, Instrument: Instrument,
                ClockBasis: Basis, Pulses.Length: <= Limit } ||
            !DateOnly.TryParseExact(plan.FixtureDateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day))
            throw Refuse();
        Require(plan.QuoteSha256 == expected[1] && plan.ManagementSha256 == expected[2] && plan.ClockSha256 == expected[3] &&
            clock.QuoteSha256 == expected[1] && clock.FixtureDateUtc == plan.FixtureDateUtc &&
            ValidId(plan.OpeningBuyOrderId) && ValidId(plan.ReducingOrderId) && ValidId(plan.ReducingIntentId) &&
            plan.OpeningBuyOrderId != plan.ReducingOrderId && plan.ExpectedReducingUnits <= plan.MaxPotentialUnits);
        long zero = day.ToDateTime(TimeOnly.MinValue, DateTimeKind.Utc).Ticks;
        _ = StrictUtf8.GetCharCount(captured[1]);
        var scenario = PaperScenario.DecodeCaptured(captured[1], captured[2]);
        Require(scenario.Quotes.Length is >= 1 and <= Limit && scenario.Actions.Length <= Limit &&
            scenario.Quotes.All(q => q.Length is >= 1 and <= 4096));

        // This complete decoded audit preflight cannot invoke paper controls.
        // The replay fold sees precisely one quote or independent clock pulse at a time.
        var quotes = new QuoteReplayReader(plan.MaxQuoteAgeMs).Read(scenario.Quotes).Select(audit =>
        {
            var q = audit.Quote;
            long src = q.EventAtUtc.UtcTicks - zero, recv = q.ReceivedAtUtc.UtcTicks - zero;
            Require(q.Source == Source && q.Instrument == Instrument && InDay(src) && InDay(recv));
            return new BoundQuote(audit, src, recv);
        }).ToArray();

        var managementIds = new Dictionary<(bool, string), PaperAction>();
        foreach (var a in scenario.Actions)
        {
            Require(a.Line <= quotes.Length && a.OrderId != plan.ReducingOrderId && a.Id != plan.ReducingIntentId &&
                (a.Type switch
                {
                    "submit" => a.Side == "buy" && a.Units <= 64,
                    "fill" => a.OrderId == plan.OpeningBuyOrderId && a.Units <= 64 &&
                        quotes[(int)a.Line - 1].ReceiptTick + plan.HoldingDurationTicks < TimeSpan.TicksPerDay,
                    "requestCancel" or "confirmCancel" => true,
                    _ => false
                }));
            var key = (a.Operator, a.Id);
            if (!managementIds.TryAdd(key, a))
                Require(a.SamePayload(managementIds[key]));
        }
        var callbackKeys = new Dictionary<string, int>(StringComparer.Ordinal);
        int lastCallbackLine = 0;
        foreach (var callback in plan.ExitFillCallbacks)
        {
            Require(callback is not null && ValidId(callback.Id) && callback.Id != plan.ReducingIntentId &&
                !managementIds.Keys.Any(k => k.Item2 == callback.Id) &&
                callback.QuoteLine >= lastCallbackLine && callback.QuoteLine >= 1 && callback.QuoteLine <= quotes.Length &&
                callback.Units >= 1 && callback.Units <= plan.ExpectedReducingUnits);
            lastCallbackLine = callback!.QuoteLine;
            if (!callbackKeys.TryAdd(callback.Id, callback.Units))
                Require(callbackKeys[callback.Id] == callback.Units);
        }
        var clockKeys = new Dictionary<string, Pulse>(StringComparer.Ordinal);
        long precedingPulse = -1;
        foreach (var pulse in clock.Pulses)
        {
            Require(pulse is not null && ValidId(pulse.Id) && InDay(pulse.Tick) && pulse.Tick >= precedingPulse &&
                pulse.AfterQuoteLine >= 0 && pulse.AfterQuoteLine <= quotes.Length &&
                (pulse.AfterQuoteLine == 0 || pulse.Tick > quotes[pulse.AfterQuoteLine - 1].ReceiptTick) &&
                (pulse.AfterQuoteLine == quotes.Length || pulse.Tick < quotes[pulse.AfterQuoteLine].ReceiptTick));
            bool fresh = clockKeys.TryAdd(pulse!.Id, pulse);
            Require(fresh ? pulse.Tick > precedingPulse : clockKeys[pulse.Id] == pulse);
            precedingPulse = pulse.Tick;
        }

        var ledger = new Ledger();
        var paper = new PaperOrderProcessor(ledger, plan.MaxPotentialUnits);
        var rows = new List<object>();
        var seenPulses = new HashSet<string>(StringComparer.Ordinal);
        var seenCallbacks = new HashSet<string>(StringComparer.Ordinal);
        Acquisition? first = null;
        Stop? stop = null;
        Intent? intent = null;
        bool attempted = false;
        long? mostRecentBuyReleaseTick = null;
        int? mostRecentBuyReleaseLine = null;
        long? due = null;
        int nativeIndex = 0, clockIndex = 0, managementIndex = 0, callbackIndex = 0;

        Book State()
        {
            var b = paper.ReadControlState();
            return new(b.EntryControl, b.HeldUnits, b.WorkingOrder is { Side: "buy" } buy ? buy.Outstanding : 0, b.WorkingOrder);
        }

        bool Observe(Cut cut)
        {
            if (stop is not null || due is not { } deadline || cut.Tick < deadline || State().HeldUnits == 0)
                return false;
            var before = State();
            enteringNative?.Invoke("drain", cut.PulseId ?? "quote:" + cut.PhysicalQuoteLine.ToString(CultureInfo.InvariantCulture));
            var disposition = paper.ApplyEntryControl(PaperEntryControl.Draining);
            var after = State();
            Require(after.HeldUnits == before.HeldUnits && after.ContingentBuyUnits == before.ContingentBuyUnits &&
                after.Working == (before.Working is { Side: "buy" } currentBuy
                    ? currentBuy with { CancelPending = true } : before.Working));
            stop = new(cut, deadline, before, after, disposition);
            return true;
        }

        void ClockAfter(int physicalLine)
        {
            while (clockIndex < clock.Pulses.Length && clock.Pulses[clockIndex].AfterQuoteLine == physicalLine)
            {
                var pulse = clock.Pulses[clockIndex++];
                bool duplicate = !seenPulses.Add(pulse.Id);
                bool started = !duplicate && Observe(new("clock", pulse.Tick, physicalLine, pulse.Id));
                rows.Add(new { kind = "clock", pulse.Id, pulse.AfterQuoteLine, pulse.Tick, duplicate, started, state = State() });
            }
        }

        NativeResult Apply(string role, PaperAction a, BoundQuote q)
        {
            var before = State();
            int index = ++nativeIndex;
            enteringNative?.Invoke(role, a.Id);
            var result = paper.Apply(a, index, q.Audit);
            var (fill, order) = ledger.Take(index);
            var after = State();
            Require(result.Filled == (fill is not null) && after.HeldUnits == result.HeldAfter &&
                after.ContingentBuyUnits == result.ReservedBuyAfter);
            if (fill is { Side: "buy" } && first is null)
            {
                Require(fill.OrderId == plan.OpeningBuyOrderId && before.HeldUnits == 0 && after.HeldUnits > 0);
                first = new((int)a.Line, fill.Id, q.ReceiptTick, fill.Units);
                due = checked(q.ReceiptTick + plan.HoldingDurationTicks);
            }
            if (before.Working is { Side: "buy" } && after.Working is null && result.Outcome == "accepted")
            {
                mostRecentBuyReleaseTick = q.ReceiptTick;
                mostRecentBuyReleaseLine = (int)a.Line;
            }
            return new(index, (int)a.Line, a.Type, a.Id, a.OrderId, a.Side, a.Units, result.Outcome, result.Reason,
                result.UnitCap, fill, order, after);
        }

        string? OfferVeto(BoundQuote q, int line, Book pre)
        {
            if (stop is not { } currentStop) return "timeStopNotObserved";
            if (attempted) return "reducingIntentAlreadyAttempted";
            if (pre.HeldUnits == 0) return "noHoldingToReduce";
            if (line <= currentStop.Observed.PhysicalQuoteLine || q.ReceiptTick <= currentStop.Observed.Tick)
                return "notAfterObservedStopCut";
            if (!q.Audit.EntryDataReady) return "quoteNotReady";
            if (q.SourceTick <= currentStop.Observed.Tick) return "sourceNotAfterObservedStop";
            if (pre.Working is not null) return "workingOrderStillOpen";
            if (mostRecentBuyReleaseLine is { } releaseLine && (line <= releaseLine || q.SourceTick <= mostRecentBuyReleaseTick!.Value))
                return "quoteNotAfterNativeBuyRelease";
            // This finite rehearsal authorizes only the sealed quantity at the
            // selected native holding. It neither resizes nor sends another order.
            return pre.HeldUnits != plan.ExpectedReducingUnits ? "heldDiffersFromSealedReducingUnits" : null;
        }

        ClockAfter(0);
        foreach (var q in quotes)
        {
            int line = checked((int)q.Audit.Line);
            bool started = Observe(new("quote", q.ReceiptTick, line, null));
            var pre = State();
            string? veto = OfferVeto(q, line, pre);
            NativeResult? submitted = null;
            if (veto is null)
            {
                attempted = true;
                submitted = Apply("reducingSubmit",
                    new(line, "submit", plan.ReducingIntentId, plan.ReducingOrderId, "sell", plan.ExpectedReducingUnits), q);
                if (submitted.Outcome == "accepted")
                    intent = new(line, q.ReceiptTick, plan.ExpectedReducingUnits, plan.ReducingOrderId, plan.ReducingIntentId);
            }
            rows.Add(new { kind = "quote", quoteLine = line, q.Audit.Quote.Sequence, quoteResult = q.Audit.Result,
                q.SourceTick, q.ReceiptTick, started, reducingOfferVeto = veto, reducingSubmit = submitted, beforeOffer = pre, state = State() });

            // A cancellation or fill on this quote does not make it a new offer:
            // the only offer is evaluated using state before this row's actions.
            while (managementIndex < scenario.Actions.Length && scenario.Actions[managementIndex].Line == line)
                rows.Add(new { kind = "authoredManagement", result = Apply("authoredManagement", scenario.Actions[managementIndex++], q) });

            while (callbackIndex < plan.ExitFillCallbacks.Length && plan.ExitFillCallbacks[callbackIndex].QuoteLine == line)
            {
                var c = plan.ExitFillCallbacks[callbackIndex++];
                string? withheld = !seenCallbacks.Add(c.Id) ? "duplicateCallback" :
                    intent is null ? "noAcceptedReducingIntent" :
                    line <= intent.QuoteLine || q.ReceiptTick <= intent.ReceiptTick ? "notAfterReducingIntentCut" :
                    !q.Audit.EntryDataReady ? "quoteNotReady" :
                    q.SourceTick <= intent.ReceiptTick ? "sourceNotAfterReducingIntent" : null;
                NativeResult? result = null;
                if (withheld is null)
                    result = Apply("reducingCallback", new(line, "fill", c.Id, plan.ReducingOrderId, null, c.Units), q);
                rows.Add(new { kind = "reducingCallback", c.QuoteLine, c.Id, c.Units, withheld, result, state = State() });
            }
            ClockAfter(line);
        }
        Require(managementIndex == scenario.Actions.Length && clockIndex == clock.Pulses.Length && callbackIndex == plan.ExitFillCallbacks.Length);
        var terminal = State();
        var report = new
        {
            schemaVersion = 1, kind = "syntheticPaperHoldingTimeStop", source = Source, instrument = Instrument,
            plan.FixtureDateUtc, clockBasis = Basis, plan.HoldingDurationTicks, plan.MaxQuoteAgeMs, plan.MaxPotentialUnits,
            pins = new { planSha256 = expected[0], quoteSha256 = expected[1], managementSha256 = expected[2], clockSha256 = expected[3] },
            firstAcquisition = first, scheduledDueTick = due, firstStop = stop, acceptedReducingIntent = intent,
            actualNativeDrainCalls = stop is null ? 0 : 1, actualReducingSubmitCalls = attempted ? 1 : 0, nativeActionCount = nativeIndex, rows,
            end = new { state = terminal, disposition = first is null ? "noAcquisition" : terminal.HeldUnits == 0 && terminal.Working is null
                ? "syntheticHoldingClosed" : stop is null ? "holdingOpenBeforeObservedTimeStop" : terminal.Working is { Side: "sell" }
                ? "timeStopWithWorkingReduction" : terminal.Working is { Side: "buy" } ? "timeStopWithPendingBuy"
                : "timeStopWithRemainingHolding" },
            syntheticOnly = true, wallClockUsed = false, liquidityVerified = false, realFlatnessVerified = false, tradingAuthority = false
        };
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        Require(bytes.Length < 1 << 20);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private sealed class Ledger() : PaperLedger(TextWriter.Null)
    {
        private int lastIndex;
        private PaperFill? fill;
        private PaperOrder? order;

        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? nativeFill, PaperOrder? nativeOrder, PaperOrder? workingOrder, int position)
        {
            lastIndex = index;
            fill = nativeFill;
            order = nativeOrder;
        }

        internal (PaperFill?, PaperOrder?) Take(int index)
        {
            Require(lastIndex == index);
            return (fill, order);
        }
    }

    private static bool InDay(long tick) => tick >= 0 && tick < TimeSpan.TicksPerDay;

    private static bool ValidId(string? id) => id is { Length: >= 1 and <= 48 } &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');

    private static void Require(bool condition)
    {
        if (!condition) throw Refuse();
    }

    private static InvalidDataException Refuse() => new("Invalid exact synthetic paper holding-time evidence.");
}
