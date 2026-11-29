using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal static class OrderedAdvisoryPresentation
{
    private const int ReportBytes = 95903;
    private const string ReportPin = "b28aa86ce313e8ec109e66d1a46e6251b7d1d4ef7efa751674c6a61b10c5e881";

    private sealed record QuoteAtCut(long Line, long Sequence, string Status, string RawSha256,
        long EventTick, long ReceiptTick, long RequestTick, long DeadlineTick, long ApplicationTick,
        long SourceAgeAtApplicationTicks, int MaxQuoteAgeMs);
    private sealed record Book(int Revision, string EntryControl, int HeldUnits, int ReservedBuyUnits,
        string? WorkingId, string? WorkingSide, int? WorkingLeaves, bool? CancelPending);
    private sealed record Stage(string Status, string? EvidenceReason, string Explanation);
    private sealed record Utility(string Numerator, string Denominator, string Value, int Hurdle, bool Passed);
    private sealed record ManagementStep(int QuoteLine, string ActionId, string Type, string Outcome, string? Reason,
        string? FillSide, int? FilledUnits, decimal? FillPrice);
    private sealed record Arm(string Kind, Stage Request, Stage Receipt, Stage Application, Stage Payoff, Stage Native,
        long? ReceiptObservedTick, Book BeforeRequest, Book BeforeCandidate, Book AfterCandidate, Book Terminal,
        Utility? Utility, bool CandidateCalledNative, bool CandidateFilled, RecordedNativeRule NativeCap,
        ManagementStep[] LaterManagement, RecordedForecastData? Forecast);
    private sealed record ViewPlan(int SchemaVersion, string Kind, bool SyntheticOnly, bool ControlsAvailable,
        bool ModelCalled, bool RealCalibrationChecked, string ReportSha256, string CaseId, string InputSha256,
        string CandidateId, string CandidateOrderId, int RequestedUnits, QuoteAtCut Quote,
        Arm AdvisoryRequired, Arm RulesOnly, NativeWindow[] InitialWindows);

    internal static bool IsMode(string? mode) => mode is "--native-ordered-advisory-plan" or "--gtk-ordered-advisory";

    internal static int Run(string[] args)
    {
        if (args is not [_, _, _])
        {
            Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-ordered-advisory-plan|--gtk-ordered-advisory <exact-report.json> <case-id>");
            return 2;
        }
        try
        {
            var plan = Read(args[1], args[2]);
            if (args[0] == "--gtk-ordered-advisory")
                return GtkDesktop.Run(plan.InitialWindows);
            global::Preview.Emit(plan, Console.OpenStandardOutput());
            return 0;
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException or JsonException
            or ArgumentException or InvalidOperationException or KeyNotFoundException or FormatException or ArithmeticException
            or EntryPointNotFoundException or DllNotFoundException)
        {
            Console.Error.WriteLine("The exact synthetic ordered-advisory case could not be verified or presented.");
            return 1;
        }
    }

    private static ViewPlan Read(string report, string chosen)
    {
        Require(SnapshotCodec.IsId(chosen));
        var bytes = new byte[ReportBytes + 1];
        using (var f = PinnedAdvisoryFile.Open(report, ReportBytes))
            Require(f.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false) == ReportBytes &&
                SnapshotCodec.Hash(bytes.AsSpan(0, ReportBytes)) == ReportPin);
        using var doc = JsonDocument.Parse(bytes.AsMemory(0, ReportBytes),
            new JsonDocumentOptions { AllowDuplicateProperties = false, MaxDepth = 13 });
        var root = doc.RootElement;
        Require(root.GetProperty("schemaVersion").GetInt32() == 1 && Text(root, "kind") == "syntheticOrderedPaperAdvisory" &&
            Text(root, "domain") == "synthetic-ordered-paper-advisory-v1" && Text(root, "instrument") == "DEMO" &&
            Text(root, "clockBasis") == "fixtureUtc100nsAbsolute" &&
            Text(root, "strategyVersion") == "sealed-ordered-candidate-v1" &&
            root.GetProperty("syntheticOnly").GetBoolean() && !root.GetProperty("modelCalled").GetBoolean() &&
            !root.GetProperty("realCalibrationChecked").GetBoolean() && !root.GetProperty("tradingAuthority").GetBoolean());
        var cases = root.GetProperty("cases");
        Require(cases.GetArrayLength() == 16);
        var matches = cases.EnumerateArray().Where(c => Text(c, "id") == chosen).ToArray();
        Require(matches.Length == 1);
        var a = matches[0].GetProperty("advisoryRequired");
        var b = matches[0].GetProperty("rulesOnly");
        var ctx = a.GetProperty("context");
        var evidenceDigest = Text(a, "inputSha256");
        Require(SnapshotCodec.IsDigest(evidenceDigest) &&
            SnapshotCodec.Hash(Encoding.UTF8.GetBytes(ctx.GetRawText())) == evidenceDigest &&
            b.GetProperty("context").GetRawText() == ctx.GetRawText() && Text(b, "inputSha256") == evidenceDigest &&
            a.GetProperty("beforeCandidate").GetRawText() == b.GetProperty("beforeCandidate").GetRawText() &&
            Text(a, "armKind") == "advisoryRequired" && Text(b, "armKind") == "rulesOnly" &&
            Text(ctx, "caseId") == chosen && Text(ctx, "domain") == Text(root, "domain") &&
            Text(ctx, "strategyVersion") == Text(root, "strategyVersion") && Text(ctx, "clockBasis") == Text(root, "clockBasis"));

        var q = ctx.GetProperty("quote");
        var policy = ctx.GetProperty("frozenPolicy");
        int maxAge = policy.GetProperty("maxQuoteAgeMs").GetInt32();
        int cap = policy.GetProperty("maxPotentialUnits").GetInt32();
        long at = ctx.GetProperty("applicationTick").GetInt64(), source = q.GetProperty("sourceTick").GetInt64();
        var quote = new QuoteAtCut(q.GetProperty("line").GetInt64(), q.GetProperty("sequence").GetInt64(), Text(q, "nativeResult"),
            Text(q, "rawSha256"), source, q.GetProperty("receiptTick").GetInt64(), ctx.GetProperty("requestTick").GetInt64(),
            ctx.GetProperty("deadlineTick").GetInt64(), at, checked(at - source), maxAge);
        Require(quote.Line > 0 && quote.EventTick <= quote.ReceiptTick && quote.ReceiptTick < quote.RequestTick &&
            quote.RequestTick < quote.DeadlineTick && quote.DeadlineTick <= quote.ApplicationTick &&
            Text(q, "source") == "synthetic" && Text(q, "instrument") == "DEMO" &&
            SnapshotCodec.IsDigest(quote.RawSha256) && maxAge > 0 && cap > 0);
        var candidate = ctx.GetProperty("candidate");
        Require(Text(candidate, "type") == "submit" && Text(candidate, "side") == "buy" &&
            candidate.GetProperty("line").GetInt64() == quote.Line);
        string candidateId = Text(candidate, "id"), order = Text(candidate, "orderId");
        int units = candidate.GetProperty("units").GetInt32();
        Require(SnapshotCodec.IsId(candidateId) && SnapshotCodec.IsId(order) && units > 0);
        var beforeRequest = ReadBook(ctx.GetProperty("beforeRequest"));
        var advisory = Project(a, true, beforeRequest, candidate, quote, cap, units);
        var rules = Project(b, false, beforeRequest, candidate, quote, cap, units);

        return new(1, "omarchyOrderedAdvisoryComparisonPlan", true, false, false, false, ReportPin,
            chosen, evidenceDigest, candidateId, order, units, quote, advisory, rules,
            [Window(advisory, "Advisory required", chosen, quote, units), Window(rules, "Rules only", chosen, quote, units)]);
    }

    private static Arm Project(JsonElement data, bool usesAdvice, Book beforeRequest, JsonElement expectedAction,
        QuoteAtCut quote, int cap, int units)
    {
        var before = ReadBook(data.GetProperty("beforeCandidate"));
        string? requestVeto = Optional(data, "requestDataVeto"), applicationVeto = Optional(data, "applicationDataVeto");
        string? reason = Optional(data, "reason");
        var receipt = data.GetProperty("receipt");
        var score = data.GetProperty("score");
        var action = data.GetProperty("candidate");
        var applicable = data.GetProperty("compatibleAtApplication");

        var requestStage = requestVeto is null ? new Stage("passed", null, "Native quote and request age passed")
            : new("blocked", requestVeto, Describe(requestVeto));
        var applicationStage = requestVeto is not null ? new Stage("notEvaluated", null, "Input gate blocked the request")
            : applicationVeto is not null ? new("blocked", applicationVeto, Describe(applicationVeto))
            : usesAdvice && applicable.ValueKind == JsonValueKind.False
                ? new("blocked", "compatibilityExpiredAtApplication", Describe("compatibilityExpiredAtApplication"))
                : new("passed", null, "Native book and quote still valid at this cut");
        Stage receiptStage;
        RecordedForecastData? forecast = null;
        long? observationTick = null;
        if (!usesAdvice)
        {
            Require(receipt.ValueKind == JsonValueKind.Null && score.ValueKind == JsonValueKind.Null &&
                applicable.ValueKind == JsonValueKind.Null);
            receiptStage = new("bypassed", null, "This comparison arm does not use advisory");
        }
        else if (receipt.ValueKind == JsonValueKind.Null)
        {
            Require(requestVeto is not null);
            receiptStage = new("notEvaluated", null, "No advisory requested after the input gate");
        }
        else
        {
            Require(requestVeto is null);
            var seen = receipt.GetProperty("observerReceivedTick");
            observationTick = seen.ValueKind == JsonValueKind.Null ? null : seen.GetInt64();
            Require(observationTick is null || observationTick <= quote.ApplicationTick);
            string receiptStatus = Text(receipt, "evidenceStatus");
            string? receiptReason = Optional(receipt, "abstainReason");
            if (receiptStatus == "eligibleSyntheticEvidence")
            {
                Require(receiptReason is null && observationTick is not null &&
                    observationTick >= quote.RequestTick && observationTick < quote.DeadlineTick);
                bool usable = applicationStage.Status == "passed" && applicable.ValueKind == JsonValueKind.True;
                Require(!usable || score.ValueKind == JsonValueKind.Object);
                // Never construct forecast rows for advice that wasn't usable at
                // application even though the historical packet validated.
                if (usable)
                    forecast = RecordedForecastPresentation.ReadCase(receipt, out _);
                receiptStage = usable ? new("usableAuthoredReceipt", null, "Usable authored probabilities, not model inference")
                    : new("validReceiptNotUsableAtApplication", applicationStage.EvidenceReason,
                        "Authored receipt validated earlier; no usable probabilities at application");
            }
            else
            {
                Require(receiptStatus == "abstain" && receiptReason is not null &&
                    receipt.GetProperty("evidencePpm").ValueKind == JsonValueKind.Null);
                receiptStage = new("abstained", receiptReason, Describe(receiptReason!));
            }
        }

        Utility? utility = null;
        Stage payoff;
        if (score.ValueKind == JsonValueKind.Object)
        {
            Require(forecast is { Rows.Length: 3 } && applicationStage.Status == "passed");
            string numerator = Text(score, "numerator"), denominator = Text(score, "denominator");
            int hurdle = score.GetProperty("minimumUtility").GetInt32();
            Require(denominator == "1000000000000");
            decimal value = decimal.Parse(numerator, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture) / 1_000_000_000_000m;
            bool passed = score.GetProperty("passed").GetBoolean();
            Require(passed == (value >= hurdle));
            string display = value.ToString("0.############", CultureInfo.InvariantCulture);
            utility = new(numerator, denominator, display, hurdle, passed);
            payoff = new(passed ? "passed" : "blocked", passed ? null : "belowFixedUtilityHurdle",
                FormattableString.Invariant($"Fixed sample score {display}; hurdle {hurdle}"));
        }
        else payoff = !usesAdvice ? new("bypassed", null, "Rules-only arm does not use a payoff screen")
            : new("notEvaluated", null, "No usable advisory at the application cut");

        bool didApply = action.ValueKind == JsonValueKind.Object;
        var nativePercent = data.GetProperty("nativeCapPercent");
        int? percent = nativePercent.ValueKind == JsonValueKind.Null ? null : nativePercent.GetInt32();
        Book after = before;
        RecordedNativeRule rule;
        Stage native;
        const string heading = "NATIVE PAPER UNIT CAP · BINARY VERDICT";
        string observed = Text(data, "outcome");
        if (!didApply)
        {
            Require(percent is null && reason is not null && observed is "withheldBeforeNative" or "abstainBeforeNative" or "payoffWithheldBeforeNative");
            native = new("notApplied", reason, "No buy reached the native order processor");
            rule = new(heading, "Not evaluated", "No native buy call", null);
        }
        else
        {
            var evaluated = action.GetProperty("unitCap");
            Require(action.GetProperty("action").GetRawText() == expectedAction.GetRawText() &&
                action.GetProperty("fill").ValueKind == JsonValueKind.Null && requestVeto is null && applicationStage.Status == "passed" &&
                (!usesAdvice || utility is { Passed: true }));
            after = ReadBook(action.GetProperty("after"));
            string outcome = Text(action, "outcome");
            string? nativeReason = Optional(action, "reason");
            Require(nativeReason == reason && after.HeldUnits == before.HeldUnits && after.Revision == before.Revision + 1 &&
                outcome is "accepted" or "rejected" && observed == (outcome == "accepted" ? "workingPaperBuy" : "nativeRejected"));
            if (outcome == "accepted")
                Require(percent == 100 && after.WorkingId == Text(expectedAction, "orderId") &&
                    after.WorkingSide == "buy" && after.ReservedBuyUnits == units && after.WorkingLeaves == units);
            native = outcome == "accepted" ? new("workingPaperBuy", null, "Working paper buy; reserved, not filled")
                : new("rejected", nativeReason, "Native rejected: " + Describe(nativeReason!));
            if (evaluated.ValueKind == JsonValueKind.Null)
            {
                Require(percent is null && outcome == "rejected");
                rule = new(heading, "Not evaluated", "Native refused before reaching the unit cap", null);
            }
            else
            {
                int h = evaluated.GetProperty("heldBefore").GetInt32(), w = evaluated.GetProperty("reservedBuyBefore").GetInt32();
                int limit = evaluated.GetProperty("cap").GetInt32();
                bool passed = evaluated.GetProperty("passed").GetBoolean();
                Require(limit == cap && h == before.HeldUnits && w == before.ReservedBuyUnits &&
                    passed == ((long)h + w + units <= cap) && percent == (passed ? 100 : 0) &&
                    (passed ? outcome == "accepted" : nativeReason == "potentialUnitCap"));
                rule = new(heading, passed ? "Pass" : "Block",
                    FormattableString.Invariant($"Held {h} + reserved {w} + requested {units}; cap {cap}. This is not a probability."), percent);
            }
        }

        var terminal = ReadBook(data.GetProperty("terminal"));
        var later = data.GetProperty("after").EnumerateArray().Select(SummarizeManagement).ToArray();
        return new(Text(data, "armKind"), requestStage, receiptStage, applicationStage, payoff, native, observationTick,
            beforeRequest, before, after, terminal, utility, didApply, false, rule, later, forecast);
    }

    private static NativeWindow Window(Arm arm, string name, string chosen, QuoteAtCut quote, int units)
    {
        var body = new StringBuilder()
            .Append("RECORDED SYNTHETIC PAPER · NOT LIVE JEV\n").Append(name).Append(" · ").Append(chosen).Append('\n')
            .Append(CultureInfo.InvariantCulture, $"Quote line {quote.Line} · sequence {quote.Sequence} · request {units} units\n")
            .Append("Input: ").Append(arm.Request.Explanation).Append('\n')
            .Append("Receipt: ").Append(arm.Receipt.Explanation).Append('\n')
            .Append("Application: ").Append(arm.Application.Explanation).Append('\n')
            .Append("Payoff: ").Append(arm.Payoff.Explanation).Append('\n')
            .Append("Buy: ").Append(arm.Native.Explanation).Append('\n')
            .Append(CultureInfo.InvariantCulture,
                $"After decision: held {arm.AfterCandidate.HeldUnits} · reserved buy {arm.AfterCandidate.ReservedBuyUnits} · working {arm.AfterCandidate.WorkingId ?? "none"}");
        if (arm.LaterManagement.Length != 0)
        {
            body.Append("\nLater management (separate from candidate): ");
            body.Append(string.Join("; ", arm.LaterManagement.Select(step => step.FilledUnits is int n
                ? FormattableString.Invariant($"{step.FillSide} fill {n} @ {step.FillPrice:0.############################}")
                : $"{step.ActionId} {step.Outcome}")));
            body.Append(CultureInfo.InvariantCulture,
                $"\nEnd of fixture: held {arm.Terminal.HeldUnits} · reserved buy {arm.Terminal.ReservedBuyUnits}");
        }
        return new(arm.Kind, $"EGM | {name} | OFFLINE", 630, 450, body.ToString(), MenuLabel: name,
            RecordedForecast: arm.Forecast, RecordedNativeRule: arm.NativeCap);
    }

    private static ManagementStep SummarizeManagement(JsonElement step)
    {
        var action = step.GetProperty("action");
        var fill = step.GetProperty("fill");
        bool filled = fill.ValueKind == JsonValueKind.Object;
        return new(action.GetProperty("line").GetInt32(), Text(action, "id"), Text(action, "type"), Text(step, "outcome"),
            Optional(step, "reason"), filled ? Text(fill, "side") : null,
            filled ? fill.GetProperty("units").GetInt32() : null, filled ? fill.GetProperty("price").GetDecimal() : null);
    }

    private static Book ReadBook(JsonElement value)
    {
        var w = value.GetProperty("workingOrder");
        bool working = w.ValueKind == JsonValueKind.Object;
        return new(value.GetProperty("revision").GetInt32(), Text(value, "entryControl"), value.GetProperty("held").GetInt32(),
            value.GetProperty("reservedBuy").GetInt32(), working ? Text(w, "orderId") : null,
            working ? Text(w, "side") : null, working ? w.GetProperty("outstanding").GetInt32() : null,
            working ? w.GetProperty("cancelPending").GetBoolean() : null);
    }

    private static string Describe(string reason) => reason switch
    {
        "nativeQuoteNotReadyAtRequest" => "Native quote was not Ready",
        "sourceAgeAtRequest" => "Quote was too old at request",
        "sourceAgeAtApplication" => "Quote was too old by the application cut",
        "nativeDecisionStateChanged" => "Native book or action revision changed",
        "lateReceipt" => "Receipt reached its exclusive deadline; no probabilities",
        "missingAtDeadline" => "No authored response by the deadline",
        "invalidPayload" => "The authored response was not valid",
        "identityMismatch" => "Authored response did not match this request",
        "incompatibleCalibrationFixture" => "Authored response did not match the fixture profile",
        "compatibilityExpiredAtApplication" => "Fixture profile expired by application",
        "potentialUnitCap" => "Potential units would exceed the cap",
        "workingOrderExists" => "An existing working order occupied the slot",
        _ => throw Refuse()
    };

    private static string Text(JsonElement obj, string key) => Optional(obj, key) ?? throw Refuse();
    private static string? Optional(JsonElement obj, string key) => obj.GetProperty(key).GetString();
    private static void Require(bool condition) { if (!condition) throw Refuse(); }
    private static InvalidDataException Refuse() => new("Invalid exact synthetic ordered-advisory view.");
}
