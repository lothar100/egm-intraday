using System.Globalization;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

// A finite, local shared bottleneck. The transport starts only closed fixture
// functions, not an exchange interface; inbound native observations do not spend it.
internal static class SyntheticSharedBudget
{
    private const string Domain = "egm-synthetic-shared-budget-v1";
    private const string Source = "synthetic-shared-budget", Instrument = "DEMO", Order = "working-sell";
    private const string Ordinary = "ordinaryFixture", Protected = "reconcileWorkingSell";
    private const string NativeExecutionPrefix = "fixture-exec-";
    private const int MaxRows = 80, MaxQuotes = 40, Age = 250;
    private const long MaxTick = 60 * TimeSpan.TicksPerSecond;
    private static readonly DateTimeOffset Origin = new(2026, 1, 5, 14, 30, 0, TimeSpan.Zero);
    private static readonly UTF8Encoding Utf8 = new(false, true);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 10 };
    private static readonly JsonDocumentOptions RawJson = new() { AllowDuplicateProperties = false, MaxDepth = 9 };

    private sealed record OpeningFile(int SchemaVersion, string Domain, string QuoteSha256,
        JsonElement NativeScenario, string NativeLedgerSha256);
    private sealed record Tape(int SchemaVersion, string Domain, string QuoteSha256, string OpeningSha256, Row[] Rows);
    private sealed record Plan(int SchemaVersion, string Domain, string QuoteSha256, string OpeningSha256, string TapeSha256,
        long WindowTicks, int SharedStarts, int[] ProtectedReserves);
    private sealed record Row(long ObserverTick, string Kind, Request? Request, Reply? Reply, Execution? Inbound);
    private sealed record Request(string Id, string Operation, long OriginalTick, string? TargetOrderId, long? DeadlineTick);
    private sealed record Reply(string RequestId, string RequestSha256, string Kind, Execution? Execution);
    private sealed record Execution(string Id, string OrderId, int Units, int QuoteLine, string RawQuoteSha256);
    private sealed record Anchored(QuoteAudit Audit, string RawSha256, long SourceTick, long ReceiptTick);
    private sealed record CapturedOpening(PaperAction[] Actions, string NativeLedgerSha256, long LastReceiptTick);
    private sealed record First(Request Request, string RequestSha256, int Ordinal);
    private sealed record CheckedRow(Row Row, int Ordinal, First? First);
    private sealed record Position(int HeldUnits, PaperOrder? WorkingSell);
    private sealed record Counts(int TotalStarts, int OrdinaryStarts);
    private sealed record Evidence(int PhysicalOrdinal, long ObserverTick, long WindowStartTick, long WindowEndExclusiveTick,
        string Role, string Identity, string? RequestSha256, string Disposition, Counts Before, Counts After, bool StartedCallback,
        Position BeforePaper, Position AfterPaper, PaperFill? NativeFixtureFill);
    private sealed record Arm(int ProtectedReserve, Evidence[] Rows, int StartedCallbacks,
        string[] UnansweredProtectedRequests, string[] UnresolvedProtectedRequests, Position TerminalPaper);

    internal static void Write(string[] args, Stream output)
    {
        byte[] quotes = PinnedSyntheticInput.Read(args[0], 48 << 10, args[1], "shared-budget quotes");
        byte[] opening = PinnedSyntheticInput.Read(args[2], 8 << 10, args[3], "shared-budget opening");
        byte[] tape = PinnedSyntheticInput.Read(args[4], 48 << 10, args[5], "shared-budget tape");
        byte[] plan = PinnedSyntheticInput.Read(args[6], 8 << 10, args[7], "shared-budget plan");
        WriteCaptured(quotes, opening, tape, plan, output, null);
    }

    // Private reflection seam for the independent offline harness. It sees
    // actual function starts, not a projection of what the budget might grant.
    internal static void WriteCaptured(byte[] quotes, byte[] openingRaw, byte[] tapeRaw, byte[] planRaw,
        Stream output, Action<int, string, string>? entering)
    {
        string quotePin = PinnedSyntheticInput.Hash(quotes);
        string openingPin = PinnedSyntheticInput.Hash(openingRaw);
        string tapePin = PinnedSyntheticInput.Hash(tapeRaw);
        var plan = JsonSerializer.Deserialize<Plan>(planRaw, Json);
        var opening = JsonSerializer.Deserialize<OpeningFile>(openingRaw, Json);
        var tape = JsonSerializer.Deserialize<Tape>(tapeRaw, Json);
        if (plan is not { SchemaVersion: 1, Domain: Domain + "/plan", WindowTicks: >= 1 and <= MaxTick,
                SharedStarts: >= 1 and <= 8, ProtectedReserves.Length: >= 1 and <= 4 } ||
            opening is not { SchemaVersion: 1, Domain: Domain + "/opening" } ||
            tape is not { SchemaVersion: 1, Domain: Domain + "/tape", Rows.Length: >= 1 and <= MaxRows } ||
            plan.QuoteSha256 != quotePin || opening.QuoteSha256 != quotePin || tape.QuoteSha256 != quotePin ||
            plan.OpeningSha256 != openingPin || tape.OpeningSha256 != openingPin || plan.TapeSha256 != tapePin ||
            !PinnedSyntheticInput.IsPin(opening.NativeLedgerSha256) ||
            plan.ProtectedReserves.Distinct().Count() != plan.ProtectedReserves.Length ||
            plan.ProtectedReserves.Any(r => r < 0 || r > plan.SharedStarts))
            throw Refuse();

        var capturedQuotes = CaptureQuotes(quotes);
        var nativeOpening = VerifyOpening(quotes, opening, capturedQuotes);
        var checkedRows = Preflight(tape.Rows, nativeOpening, capturedQuotes);

        var arms = plan.ProtectedReserves.Select(r => Run(r, plan, checkedRows, capturedQuotes, nativeOpening, entering)).ToArray();
        byte[] report = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticSharedDispatchBudget", domain = Domain, syntheticOnly = true,
            plan.WindowTicks, plan.SharedStarts, quoteSha256 = quotePin, openingSha256 = openingPin,
            tapeSha256 = tapePin, planSha256 = PinnedSyntheticInput.Hash(planRaw),
            openingNativeLedgerSha256 = nativeOpening.NativeLedgerSha256, clock = "synthetic-100ns-offset",
            providerCalls = 0, liveVenueQuotaVerified = false, brokerFlatVerified = false,
            protectionVerified = false, tradingAuthority = false, arms
        }, Json);
        if (report.Length > 1_048_576) throw Refuse();
        output.Write(report);
        output.WriteByte((byte)'\n');
    }

    private static Anchored[] CaptureQuotes(byte[] raw)
    {
        var text = Utf8.GetString(raw);
        if (!text.EndsWith('\n') || text.Contains('\r') || text[0] == '\uFEFF') throw Refuse();
        var lines = text[..^1].Split('\n');
        if (lines.Length is < 4 or > MaxQuotes || lines.Any(l => l.Length is < 1 or > 1024)) throw Refuse();
        foreach (var line in lines)
        {
            using var doc = JsonDocument.Parse(line, RawJson);
            var q = doc.RootElement;
            if (q.GetProperty("source").GetString() != Source || q.GetProperty("instrument").GetString() != Instrument ||
                !ExactUtc(q.GetProperty("eventAtUtc")) || !ExactUtc(q.GetProperty("receivedAtUtc")) ||
                !Cents(q.GetProperty("bid")) || !Cents(q.GetProperty("ask"))) throw Refuse();
        }
        return new QuoteReplayReader(Age).Read(lines).Select(a => new Anchored(a,
            PinnedSyntheticInput.Hash(Utf8.GetBytes(lines[checked((int)a.Line - 1)])),
            Tick(a.Quote.EventAtUtc), Tick(a.Quote.ReceivedAtUtc))).ToArray();
    }

    private static bool ExactUtc(JsonElement token)
    {
        string? s = token.GetString();
        return s is { Length: >= 20 and <= 28 } && s[^1] == 'Z' && s[10] == 'T' &&
            (s.Length == 20 || s.Length >= 22 && s[19] == '.' && s[20..^1].All(char.IsAsciiDigit)) &&
            token.TryGetDateTimeOffset(out var dt) && dt.Offset == TimeSpan.Zero;
    }

    private static bool Cents(JsonElement token)
    {
        if (!token.TryGetDecimal(out var dec) || Math.Abs(dec) > 10_000m) return false;
        string s = token.GetRawText();
        int point = s.IndexOf('.');
        return s.Length <= 9 && !s.Contains('e') && !s.Contains('E') && (point < 0 || s.Length - point is 2 or 3);
    }

    private static long Tick(DateTimeOffset dt)
    {
        long ticks = (dt - Origin).Ticks;
        return ticks is >= 0 and <= MaxTick ? ticks : throw Refuse();
    }

    private static CapturedOpening VerifyOpening(byte[] quotes, OpeningFile input, Anchored[] rows)
    {
        var scenario = PaperScenario.DecodeCaptured(quotes, Utf8.GetBytes(input.NativeScenario.GetRawText()));
        if (scenario.Actions is not
            [{ Type: "submit", OrderId: "opening-buy", Side: "buy", Units: 3 } buy,
             { Type: "fill", OrderId: "opening-buy", Units: 3 } fill,
             { Type: "submit", OrderId: Order, Side: "sell", Units: 2 } sell] ||
            buy.Line >= fill.Line || fill.Line >= sell.Line || sell.Line >= rows.Length)
            throw Refuse();
        using var wire = new StringWriter(CultureInfo.InvariantCulture);
        var native = new PaperOrderProcessor(new PaperLedger(wire));
        native.Run(scenario, new QuoteReplayReader(Age), Age);
        if (PinnedSyntheticInput.Hash(Utf8.GetBytes(wire.ToString())) != input.NativeLedgerSha256 ||
            Read(native) is not { HeldUnits: 3, WorkingSell: { OrderId: Order, Side: "sell", Original: 2,
                Filled: 0, Canceled: 0, Outstanding: 2, CancelPending: false } })
            throw Refuse();
        return new(scenario.Actions, input.NativeLedgerSha256, rows[checked((int)sell.Line - 1)].ReceiptTick);
    }

    private static CheckedRow[] Preflight(Row[] rows, CapturedOpening opening, Anchored[] quotes)
    {
        long tick = opening.LastReceiptTick;
        var first = new Dictionary<string, First>(StringComparer.OrdinalIgnoreCase);
        var replies = new HashSet<string>(StringComparer.Ordinal);
        // An accepted new execution becomes a native action. Reserve all
        // historical action/order identities (not only the fill namespace)
        // before either arm can start a callback. Identical possible evidence
        // across different lookups remains legal and is deduplicated at use.
        var historicalIds = new HashSet<string>(opening.Actions.SelectMany(a => new[] { a.Id, a.OrderId }),
            StringComparer.OrdinalIgnoreCase);
        var captured = new CheckedRow[rows.Length];
        for (int i = 0; i < rows.Length; ++i)
        {
            var r = rows[i];
            int ordinal = i + 1;
            if (r is null || r.ObserverTick < tick || r.ObserverTick <= opening.LastReceiptTick ||
                r.ObserverTick > MaxTick) throw Refuse();
            tick = r.ObserverTick;
            First? link = null;
            switch (r)
            {
                case { Kind: "request", Request: { } request, Reply: null, Inbound: null }:
                    if (!IsId(request.Id) || request.OriginalTick <= opening.LastReceiptTick ||
                        request.OriginalTick > tick || !ValidRequest(request))
                        throw Refuse();
                    if (first.TryGetValue(request.Id, out var prior))
                    {
                        if (prior.Request != request) throw Refuse();
                        link = prior;
                    }
                    else
                    {
                        if (request.OriginalTick != tick) throw Refuse();
                        link = new(request, RequestHash(request, opening.NativeLedgerSha256), ordinal);
                        first.Add(request.Id, link);
                    }
                    break;
                case { Kind: "reply", Request: null, Reply: { } reply, Inbound: null }:
                    if (!IsId(reply.RequestId) || !first.TryGetValue(reply.RequestId, out link) ||
                        link.Request.Id != reply.RequestId || link.Request.Operation != Protected || !replies.Add(reply.RequestId) ||
                        !PinnedSyntheticInput.IsPin(reply.RequestSha256) ||
                        (reply.Kind == "execution" ? !ValidExecution(reply.Execution, quotes, historicalIds) :
                            reply.Kind is not ("error" or "noExecutionObserved") || reply.Execution is not null))
                        throw Refuse();
                    break;
                case { Kind: "inbound", Request: null, Reply: null, Inbound: { } inbound }:
                    if (!ValidExecution(inbound, quotes, historicalIds)) throw Refuse();
                    break;
                default: throw Refuse();
            }
            captured[i] = new(r, ordinal, link);
        }
        return captured;
    }

    private static bool ValidRequest(Request r) => r.Operation switch
    {
        Ordinary => r.TargetOrderId is null && r.DeadlineTick is null,
        Protected => r.TargetOrderId == Order && r.DeadlineTick is long deadline &&
            deadline > r.OriginalTick && deadline <= MaxTick,
        _ => false
    };

    private static bool ValidExecution(Execution? execution, Anchored[] quotes, HashSet<string> historicalIds) =>
        execution is { Units: >= 1 and <= 8 } e && IsId(e.Id) && IsId(e.OrderId) &&
        e.QuoteLine >= 1 && e.QuoteLine <= quotes.Length && PinnedSyntheticInput.IsPin(e.RawQuoteSha256) &&
        !e.Id.StartsWith(NativeExecutionPrefix, StringComparison.OrdinalIgnoreCase) &&
        !historicalIds.Contains(e.Id) && !historicalIds.Contains(NativeExecutionId(e.Id));

    private static string NativeExecutionId(string executionId) => NativeExecutionPrefix + executionId;

    private static bool IsId(string id) => id.Length is >= 1 and <= 40 &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c == '-');

    private static string RequestHash(Request request, string openingNativeLedgerSha256) =>
        PinnedSyntheticInput.Hash(JsonSerializer.SerializeToUtf8Bytes(new
        {
            domain = Domain + "/request", openingNativeLedgerSha256, request
        }, Json));

    private static Arm Run(int reserve, Plan plan, CheckedRow[] rows, Anchored[] quotes, CapturedOpening opening,
        Action<int, string, string>? entering)
    {
        var ledger = new FillLedger();
        var native = new PaperOrderProcessor(ledger);
        int nativeIndex = 0;
        foreach (var action in opening.Actions)
            if (native.Apply(action, ++nativeIndex, quotes[checked((int)action.Line - 1)].Audit).Outcome != "accepted")
                throw Refuse();

        var starts = new Dictionary<string, Started>(StringComparer.Ordinal);
        var unresolved = new HashSet<string>(StringComparer.Ordinal);
        var applied = new Dictionary<string, Execution>(StringComparer.OrdinalIgnoreCase);
        var trace = new Evidence[rows.Length];
        long window = -1;
        var counts = new Counts(0, 0);
        int allStarts = 0;
        for (int i = 0; i < rows.Length; ++i)
        {
            var row = rows[i];
            var r = row.Row;
            long bucket = r.ObserverTick / plan.WindowTicks * plan.WindowTicks;
            if (bucket != window)
            {
                window = bucket;
                counts = new(0, 0);
            }
            var before = counts;
            Position beforePaper = Read(native);
            bool called = false;
            string identity, disposition;
            PaperFill? fill = null;
            if (r.Request is { } request)
            {
                identity = request.Id;
                bool ordinary = request.Operation == Ordinary;
                if (row.First!.Ordinal != row.Ordinal) disposition = "duplicateOperation";
                else if (!ordinary && !ActiveSell(beforePaper)) disposition = "protectedTargetNotWorking";
                else if (counts.TotalStarts == plan.SharedStarts) disposition = "sharedBudgetExhausted";
                else if (ordinary && counts.OrdinaryStarts == plan.SharedStarts - reserve)
                    disposition = "ordinaryShareExhausted";
                else
                {
                    // Reserve before calling. A later unavailable reply or no
                    // execution never refunds the spent dispatch.
                    counts = new(counts.TotalStarts + 1, counts.OrdinaryStarts + (ordinary ? 1 : 0));
                    var admitted = StartFixture(reserve, row.First, beforePaper, entering);
                    if (!ordinary)
                    {
                        starts.Add(identity, admitted);
                        unresolved.Add(identity);
                    }
                    ++allStarts;
                    called = true;
                    disposition = "fixtureCallbackStarted";
                }
            }
            else if (r.Reply is { } reply)
            {
                identity = reply.RequestId;
                if (!starts.Remove(identity, out var accepted)) disposition = "noStartedFixtureLookup";
                else if (reply.RequestSha256 != accepted.First.RequestSha256) disposition = "unboundFixtureReply";
                else if (r.ObserverTick <= accepted.First.Request.OriginalTick || r.ObserverTick > accepted.First.Request.DeadlineTick)
                    disposition = "outsideLookupWindow";
                else if (reply.Execution is not { } execution)
                    disposition = reply.Kind == "error" ? "fixtureLookupError" : "fixtureNoExecutionObserved";
                else
                    (disposition, fill) = AcquireFill(execution, accepted.First.Request.OriginalTick,
                        r.ObserverTick, quotes, native, ledger, applied, ref nativeIndex, accepted.PaperAtStart);
                if (disposition is "acceptedNativeFixtureExecution" or "duplicateExecutionEvidence")
                    unresolved.Remove(identity);
            }
            else
            {
                var inbound = r.Inbound!;
                identity = inbound.Id;
                (disposition, fill) = AcquireFill(inbound, opening.LastReceiptTick, r.ObserverTick,
                    quotes, native, ledger, applied, ref nativeIndex);
            }
            trace[i] = new(row.Ordinal, r.ObserverTick, window, window + plan.WindowTicks,
                r.Kind, identity, row.First?.RequestSha256, disposition, before, counts, called,
                beforePaper, Read(native), fill);
        }
        return new(reserve, trace, allStarts, starts.Keys.Order(StringComparer.Ordinal).ToArray(),
            unresolved.Order(StringComparer.Ordinal).ToArray(), Read(native));
    }

    private sealed record Started(First First, Position PaperAtStart);

    private static Started StartFixture(int reserve, First first, Position paper,
        Action<int, string, string>? entering)
    {
        // The only transport implementation: a closed local callback reports a
        // start token. Later separately authored rows carry any evidence.
        entering?.Invoke(reserve, first.Request.Id, first.Request.Operation);
        return new(first, paper);
    }

    private static (string Disposition, PaperFill? Fill) AcquireFill(Execution execution, long notBefore, long observer,
        Anchored[] quotes, PaperOrderProcessor native, FillLedger ledger,
        Dictionary<string, Execution> applied, ref int index, Position? expectedAtStart = null)
    {
        var q = quotes[execution.QuoteLine - 1];
        if (execution.OrderId != Order || execution.RawQuoteSha256 != q.RawSha256 || q.ReceiptTick != observer)
            return ("unboundExecutionEvidence", null);
        if (!q.Audit.EntryDataReady) return ("nativeQuoteNotReady", null);
        if (q.SourceTick <= notBefore)
            return ("executionSourceNotStrictlyAfterPriorEvent", null);
        // A receipt previously valid for another lookup cannot supply this
        // lookup's causal proof. Only separately eligible evidence may
        // corroborate an already applied execution without applying it again.
        if (applied.TryGetValue(execution.Id, out var original))
            return (execution == original ? "duplicateExecutionEvidence" : "conflictingExecutionEvidence", null);
        var current = Read(native);
        if (!ActiveSell(current)) return ("protectedTargetNotWorking", null);
        if (expectedAtStart is not null && current != expectedAtStart)
            return ("nativeStateChangedSinceLookup", null);
        if (execution.Units > current.WorkingSell!.Outstanding || execution.Units > current.HeldUnits)
            return ("executionQuantityExceedsKnownLeaves", null);

        ledger.LastFill = null;
        var step = native.Apply(new(q.Audit.Line, "fill", NativeExecutionId(execution.Id), Order, null, execution.Units),
            ++index, q.Audit);
        if (!step.Filled || step.Outcome != "accepted" || ledger.LastFill is not { } f ||
            f.Units != execution.Units || f.OrderId != Order || f.Side != "sell" || f.Price != q.Audit.Quote.Bid)
            throw Refuse();
        applied.Add(execution.Id, execution);
        return ("acceptedNativeFixtureExecution", f);
    }

    private static bool ActiveSell(Position state) => state.WorkingSell is
        { OrderId: Order, Side: "sell", Original: 2, CancelPending: false, Outstanding: > 0 } order &&
        order.Outstanding <= state.HeldUnits;

    private static Position Read(PaperOrderProcessor native)
    {
        var state = native.ReadControlState();
        if (state.WorkingOrder is not null and not { OrderId: Order, Side: "sell" }) throw Refuse();
        return new(state.HeldUnits, state.WorkingOrder);
    }

    private sealed class FillLedger() : PaperLedger(TextWriter.Null)
    {
        internal PaperFill? LastFill { get; set; }
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position) => LastFill = fill;
    }

    private static InvalidDataException Refuse() => new("Invalid or unavailable synthetic shared-budget evidence.");
}
