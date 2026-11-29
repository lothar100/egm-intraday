using System.Globalization;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

// A finite authored allowance assay. No quantities are inferred from quote prices,
// and every accepted fill goes through the existing single-order paper processor.
internal static class SyntheticPaperMatch
{
    private const string Domain = "egm-synthetic-paper-match-v1";
    private const string Source = "synthetic-paper-match", Instrument = "DEMO";
    private const int Age = 250, MaxQuotes = 64, MaxUnits = 8, MaxAllowance = 16;
    private const string OrderId = "allowance-order", OpeningOrderId = "opening-buy";
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 8 };
    private static readonly JsonDocumentOptions RawJson = new() { AllowDuplicateProperties = false, MaxDepth = 8 };
    private static readonly UTF8Encoding Utf8 = new(false, true);

    private sealed record AllowanceFile(int SchemaVersion, string Domain, string QuoteSha256, Allowance[] Rows);
    private sealed record Allowance(int Line, string RawQuoteSha256, int? BuyUnits, int? SellUnits);
    private sealed record OpeningFile(int SchemaVersion, string Domain, string QuoteSha256,
        JsonElement NativeScenario, string NativeLedgerSha256);
    private sealed record PlanFile(int SchemaVersion, string Domain, string QuoteSha256, string AllowancesSha256,
        string OpeningSha256, Arm[] Arms);
    private sealed record Arm(string Id, string Side, int Units, int LimitCents, int SubmitLine, JsonElement DeadlineAtUtc,
        int? CancelRequestLine, int? CancelConfirmLine);
    private sealed record PreparedArm(Arm Input, DateTimeOffset Deadline);
    private sealed record Opening(PaperAction[] Actions, int LastLine, int Held, string LedgerSha256);
    private sealed record RowEvidence(int Line, string RawQuoteSha256, long Sequence, DateTimeOffset SourceAtUtc,
        DateTimeOffset ReceivedAtUtc, QuoteResult NativeQuoteResult, int? AuthoredAllowanceUnits,
        decimal? FixtureSidePrice, string Decision, int FilledUnits, State EndingState);
    private sealed record State(int HeldUnits, int ReservedBuyUnits, PaperOrder? WorkingOrder);
    private sealed record NativeAction(int Index, long QuoteLine, string Action, string Id, string OrderId, int? Units,
        string Outcome, string? Reason, PaperFill? ActualFixtureFill, PaperOrder? Order, int HeldUnits);
    private sealed record ArmEvidence(string Id, string Side, int OrderUnits, int LimitCents, int SubmitLine,
        DateTimeOffset IntentAvailableAtUtc, DateTimeOffset DeadlineAtUtc,
        int? CancelRequestLine, int? CancelConfirmLine, int OpeningHeldUnits, string? OpeningNativeLedgerSha256,
        RowEvidence[] Rows, NativeAction[] NativeActions, State Terminal, int TotalSimulatedMatchedUnits,
        bool DeadlinePassedByFinalReceipt, string TerminalDisposition);

    internal static void Write(string[] args, Stream output)
    {
        byte[] quoteBytes = PinnedSyntheticInput.Read(args[0], 64 << 10, args[1], "synthetic match quotes");
        byte[] allowanceBytes = PinnedSyntheticInput.Read(args[2], 32 << 10, args[3], "synthetic match allowances");
        byte[] openingBytes = PinnedSyntheticInput.Read(args[4], 8 << 10, args[5], "synthetic match opening");
        byte[] planBytes = PinnedSyntheticInput.Read(args[6], 16 << 10, args[7], "synthetic match plan");

        var plan = JsonSerializer.Deserialize<PlanFile>(planBytes, Json);
        var allowances = JsonSerializer.Deserialize<AllowanceFile>(allowanceBytes, Json);
        var opening = JsonSerializer.Deserialize<OpeningFile>(openingBytes, Json);
        if (plan is not { SchemaVersion: 1, Domain: Domain + "/plan", Arms.Length: >= 1 and <= 12 } ||
            allowances is not { SchemaVersion: 1, Domain: Domain + "/allowances" } ||
            opening is not { SchemaVersion: 1, Domain: Domain + "/opening" } ||
            plan.QuoteSha256 != args[1] || allowances.QuoteSha256 != args[1] || opening.QuoteSha256 != args[1] ||
            plan.AllowancesSha256 != args[3] || plan.OpeningSha256 != args[5] ||
            !PinnedSyntheticInput.IsPin(opening.NativeLedgerSha256))
            throw Refuse();

        // Full physical inventory/role validation on copied input before any arm.
        var lines = ReadLines(quoteBytes);
        if (allowances.Rows.Length != lines.Length) throw Refuse();
        using var rawAllowances = JsonDocument.Parse(allowanceBytes, RawJson);
        var rawRows = rawAllowances.RootElement.GetProperty("rows");
        var quotePins = new string[lines.Length];
        for (int i = 0; i < lines.Length; ++i)
        {
            using var doc = JsonDocument.Parse(lines[i], RawJson);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object ||
                root.GetProperty("source").GetString() != Source || root.GetProperty("instrument").GetString() != Instrument)
                throw Refuse();
            _ = Clock(root.GetProperty("eventAtUtc"));
            _ = Clock(root.GetProperty("receivedAtUtc"));
            RequireWholeCents(root.GetProperty("bid"));
            RequireWholeCents(root.GetProperty("ask"));
            quotePins[i] = PinnedSyntheticInput.Hash(Utf8.GetBytes(lines[i]));
            var a = allowances.Rows[i];
            if (a is null || a.Line != i + 1 || a.RawQuoteSha256 != quotePins[i] ||
                !AllowedUnits(a.BuyUnits, rawRows[i].GetProperty("buyUnits")) ||
                !AllowedUnits(a.SellUnits, rawRows[i].GetProperty("sellUnits"))) throw Refuse();
        }
        var audits = new QuoteReplayReader(Age).Read(lines).ToArray();
        var nativeOpening = VerifyOpening(quoteBytes, opening, audits);
        var prepared = Prepare(plan.Arms, audits, nativeOpening);

        var result = prepared.Select(arm => Run(arm, audits, allowances.Rows, nativeOpening)).ToArray();
        byte[] serialized = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticPaperAllowanceMatching", domain = Domain,
            syntheticOnly = true, modeledAuthoredAllowances = true, inferredLiquidity = false,
            venueCalibrated = false, tradingAuthority = false, actualExternalOrders = false, pnlComputed = false,
            quoteSha256 = args[1], allowancesSha256 = args[3], openingSha256 = args[5], planSha256 = args[7],
            maxQuoteAgeMs = Age, maxFixturePotentialUnits = MaxUnits, arms = result
        }, Json);
        if (serialized.Length > 1_048_576) throw Refuse();
        output.Write(serialized);
        output.WriteByte((byte)'\n');
    }

    private static string[] ReadLines(byte[] quoteBytes)
    {
        string text = Utf8.GetString(quoteBytes);
        if (!text.EndsWith('\n') || text[0] == '\uFEFF' || text.Contains('\r')) throw Refuse();
        var lines = text[..^1].Split('\n');
        if (lines.Length is < 3 or > MaxQuotes || lines.Any(line => line.Length is < 1 or > 1024))
            throw Refuse();
        return lines;
    }

    private static DateTimeOffset Clock(JsonElement token)
    {
        // Accept only an explicit Z clock with no truncation of fractional ticks.
        string? s = token.GetString();
        if (s is null || s.Length is < 20 or > 28 || s[^1] != 'Z' || s[10] != 'T' ||
            (s.Length != 20 && (s.Length < 22 || s[19] != '.' || s[20..^1].Any(c => !char.IsAsciiDigit(c)))) ||
            !token.TryGetDateTimeOffset(out var instant) || instant.Offset != TimeSpan.Zero)
            throw Refuse();
        return instant;
    }

    private static void RequireWholeCents(JsonElement token)
    {
        string s = token.GetRawText();
        int i = s.StartsWith('-') ? 1 : 0;
        int first = i;
        while (i < s.Length && char.IsAsciiDigit(s[i])) ++i;
        if (i == first || i - first > 5 ||
            (i != s.Length && (s[i] != '.' || s.Length - i is < 2 or > 3 ||
                s[(i + 1)..].Any(c => !char.IsAsciiDigit(c)))) || !token.TryGetDecimal(out var d) ||
            Math.Abs(d) > 10_000m)
            throw Refuse();
    }

    private static bool AllowedUnits(int? units, JsonElement raw) =>
        units is null ? raw.ValueKind == JsonValueKind.Null :
        units is >= 0 and <= MaxAllowance && raw.ValueKind == JsonValueKind.Number &&
        raw.GetRawText() == units.Value.ToString(CultureInfo.InvariantCulture);

    private static Opening VerifyOpening(byte[] quoteBytes, OpeningFile file, QuoteAudit[] audits)
    {
        var opening = PaperScenario.DecodeCaptured(quoteBytes, Utf8.GetBytes(file.NativeScenario.GetRawText()));
        if (opening.Actions is not
            [{ Type: "submit", OrderId: OpeningOrderId, Side: "buy", Units: >= 1 and <= MaxUnits } submit,
             { Type: "fill", OrderId: OpeningOrderId } fill] ||
            fill.Line <= submit.Line || fill.Line > audits.Length || fill.Units != submit.Units)
            throw Refuse();
        // The checked ledger is the original native paper report, not a supplied balance.
        // The independently retained digest comes from the unmodified paper CLI.
        using var nativeWire = new StringWriter(CultureInfo.InvariantCulture);
        var opened = new PaperOrderProcessor(new PaperLedger(nativeWire));
        opened.Run(opening, new QuoteReplayReader(Age), Age);
        if (PinnedSyntheticInput.Hash(Utf8.GetBytes(nativeWire.ToString())) != file.NativeLedgerSha256 ||
            opened.ReadControlState() is not { WorkingOrder: null } state || state.HeldUnits != submit.Units)
            throw Refuse();
        return new(opening.Actions, checked((int)fill.Line), state.HeldUnits, file.NativeLedgerSha256);
    }

    private static PreparedArm[] Prepare(Arm[] arms, QuoteAudit[] audits, Opening opening)
    {
        var result = new PreparedArm[arms.Length];
        var ids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        for (int i = 0; i < arms.Length; ++i)
        {
            var a = arms[i];
            if (a is null || a.Id.Length is < 1 or > 32 || !a.Id.All(c => char.IsAsciiLetterOrDigit(c) || c == '-') ||
                !ids.Add(a.Id) || a.Side is not ("buy" or "sell") || a.Units is < 1 or > MaxUnits ||
                a.LimitCents is < 1 or > 1_000_000 || a.SubmitLine < 1 || a.SubmitLine > audits.Length ||
                (a.Side == "sell" && (a.SubmitLine <= opening.LastLine || a.Units > opening.Held)) ||
                (a.CancelRequestLine is int req && (req <= a.SubmitLine || req > audits.Length)) ||
                (a.CancelConfirmLine is int ack && (a.CancelRequestLine is not int request || ack <= request || ack > audits.Length)))
                throw Refuse();
            var deadline = Clock(a.DeadlineAtUtc);
            var submitReceipt = audits[a.SubmitLine - 1].Quote.ReceivedAtUtc;
            if (deadline < submitReceipt || deadline - submitReceipt > TimeSpan.FromSeconds(5)) throw Refuse();
            result[i] = new(a, deadline);
        }
        return result;
    }

    private static ArmEvidence Run(PreparedArm prepared, QuoteAudit[] audits, Allowance[] allowances, Opening opening)
    {
        var arm = prepared.Input;
        bool buy = arm.Side == "buy";
        var ledger = new TraceLedger();
        var native = new PaperOrderProcessor(ledger, MaxUnits);
        if (!buy)
        {
            foreach (var action in opening.Actions)
            {
                var step = native.Apply(action, ledger.Actions.Count + 1, audits[checked((int)action.Line - 1)]);
                if (step.Outcome != "accepted") throw Refuse();
            }
            if (Read(native) != new State(opening.Held, 0, null)) throw Refuse();
            ledger.Actions.Clear(); // Historical prelude is separately verified, not a test fill.
        }

        int nativeIndex = buy ? 0 : opening.Actions.Length;
        int matchedUnits = 0;
        var rows = new List<RowEvidence>(audits.Length - arm.SubmitLine + 1);
        DateTimeOffset available = audits[arm.SubmitLine - 1].Quote.ReceivedAtUtc;
        for (int i = arm.SubmitLine - 1; i < audits.Length; ++i)
        {
            int line = i + 1;
            var audit = audits[i];
            var quote = audit.Quote;
            var allowance = buy ? allowances[i].BuyUnits : allowances[i].SellUnits;
            decimal? sidePrice = audit.EntryDataReady ? (buy ? quote.Ask : quote.Bid) : null;
            string decision;
            int filled = 0;
            if (line == arm.SubmitLine)
            {
                var submit = native.Apply(new(line, "submit", "model-submit", OrderId, arm.Side, arm.Units),
                    ++nativeIndex, audit);
                decision = submit.Outcome == "accepted" ? "submissionAnchorNoMatch" : "submissionRejected";
            }
            else if (Read(native).WorkingOrder is not { OrderId: OrderId } working) decision = "notWorking";
            else if (!audit.EntryDataReady) decision = "nativeQuoteNotReady";
            else if (quote.EventAtUtc <= available) decision = "sourceNotStrictlyAfterIntent";
            else if (quote.ReceivedAtUtc > prepared.Deadline) decision = "receivedAfterDeadline";
            else if (buy ? sidePrice > arm.LimitCents / 100m : sidePrice < arm.LimitCents / 100m) decision = "limitNotMarketable";
            else if (allowance is null) decision = "allowanceUnavailable";
            else if (allowance == 0) decision = "knownZeroAllowance";
            else
            {
                filled = Math.Min(allowance.Value, working.Outstanding);
                if (filled <= 0) throw Refuse();
                var step = native.Apply(new(line, "fill", $"allowance-{line}", OrderId, null, filled),
                    ++nativeIndex, audit);
                if (!step.Filled || step.Outcome != "accepted" || ledger.Actions[^1].ActualFixtureFill is not { } execution ||
                    execution.Units != filled || execution.Side != arm.Side || execution.Price != sidePrice)
                    throw Refuse();
                matchedUnits += filled;
                decision = "nativeFixtureFill";
            }
            // The physical observation is matched at most once. Scripted cancel
            // lifecycle events at the same row follow it and are never fills.
            if (line == arm.CancelRequestLine)
                native.Apply(new(line, "requestCancel", "fixture-cancel-request", OrderId, null, null), ++nativeIndex, audit);
            if (line == arm.CancelConfirmLine)
                native.Apply(new(line, "confirmCancel", "fixture-cancel-confirm", OrderId, null, null), ++nativeIndex, audit);
            rows.Add(new(line, allowances[i].RawQuoteSha256, quote.Sequence, quote.EventAtUtc, quote.ReceivedAtUtc,
                audit.Result, allowance, sidePrice, decision, filled, Read(native)));
        }
        var terminal = Read(native);
        bool deadlinePassed = audits[^1].Quote.ReceivedAtUtc > prepared.Deadline;
        return new(arm.Id, arm.Side, arm.Units, arm.LimitCents, arm.SubmitLine, available,
            prepared.Deadline, arm.CancelRequestLine, arm.CancelConfirmLine, buy ? 0 : opening.Held,
            buy ? null : opening.LedgerSha256, rows.ToArray(), ledger.Actions.ToArray(), terminal, matchedUnits,
            deadlinePassed, terminal.WorkingOrder is not null
                ? deadlinePassed ? "workingLeavesAfterDeadline" : "workingLeavesAtEndOfTape"
                : terminal.HeldUnits > 0 ? "heldWithoutWorkingOrder" : "noHeldOrWorkingUnitsInFixture");
    }

    private static State Read(PaperOrderProcessor native)
    {
        var state = native.ReadControlState();
        int reserve = state.WorkingOrder is { Side: "buy" } buy ? buy.Outstanding : 0;
        return new(state.HeldUnits, reserve, state.WorkingOrder);
    }

    private sealed class TraceLedger() : PaperLedger(TextWriter.Null)
    {
        internal List<NativeAction> Actions { get; } = new();
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            Actions.Add(new(index, audit.Line, action.Type, action.Id, action.OrderId, action.Units, outcome,
                reason, fill, order, position));
        }
    }

    private static InvalidDataException Refuse() => new("Invalid or unavailable synthetic paper matching evidence.");
}
