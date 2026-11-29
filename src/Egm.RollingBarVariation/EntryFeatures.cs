using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

namespace Egm.RollingBarVariation;

internal static class EntryFeatures
{
    private const string QuoteSource = "synthetic-feature-quote";
    private const string SharedClock = "independentAuthoredReceiptLogsWithSharedSyntheticUtcOrigin100ns";
    private const string OriginFormat = "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'";
    private const int SizeLimit = 128;
    private const long MaxRelativeTick = 1_000_000_000_000;
    private static readonly UTF8Encoding Utf8 = new(false, true);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private sealed record Plan(int SchemaVersion, string Kind, string Instrument, string BarSource, string QuoteSource, string Clock,
        string FixtureOriginUtc, int MaxQuoteAgeMs, int MaxPotentialUnits, int BarReturnCount,
        Variation.Ratio MaxRelativeSpread, Variation.Ratio MaxBarVariation, Candidate Candidate,
        string BarTapeSha256, string QuoteTapeSha256, string ScenarioSha256);
    private sealed record Candidate(int ActionIndex, int PhysicalQuoteLine, long Sequence,
        long EventTick, long StrictlyPriorBarReceiptCutTick, string Id, string OrderId, int Units);
    private sealed record Book(int HeldUnits, int ContingentBuyUnits, PaperOrder? WorkingOrder);
    private sealed record Native(int ApplyOrdinal, string Id, string OrderId, long QuoteLine, string Type, string? Side,
        int? Units, string Outcome, string? Reason, PaperUnitCapEvaluation? UnitCap, PaperFill? Fill, Book After);

    internal static int Run(string[] args)
    {
        if (args is not ["rehearse-entry", _, _, _, _, _, _, _, _] ||
            new[] { args[2], args[4], args[6], args[8] }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
        {
            Console.Error.WriteLine("Usage: Egm.RollingBarVariation rehearse-entry <plan> <plan-sha256> <bars> <bars-sha256> <quotes> <quotes-sha256> <scenario> <scenario-sha256>");
            return 2;
        }
        try
        {
            Write(args, Console.OpenStandardOutput(), null);
            return 0;
        }
        catch (Exception e) when (e is IOException or JsonException or InvalidDataException or ArgumentException or
            UnauthorizedAccessException or InvalidOperationException or ArithmeticException or DllNotFoundException or EntryPointNotFoundException)
        {
            Console.Error.WriteLine("Synthetic quote and bar entry assay refused: invalid or unavailable fixture evidence.");
            return 1;
        }
    }

    // Same capture and actual native call boundary for CLI and test observation.
    internal static void Write(string[] args, Stream output, Action<string>? enteringNative)
    {
        var pins = new[] { args[2], args[4], args[6], args[8] };
        Require(pins.Distinct(StringComparer.Ordinal).Count() == 4 && pins.All(PinnedSyntheticInput.IsPin));
        var rawPlan = PinnedSyntheticInput.Read(args[1], 4096, pins[0], "entry feature plan");
        var plan = JsonSerializer.Deserialize<Plan>(rawPlan, Json);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticQuoteBarEntryPlan", Instrument: SyntheticBarAvailability.Instrument,
                BarSource: SyntheticBarAvailability.Source, QuoteSource: QuoteSource, Clock: SharedClock,
                MaxQuoteAgeMs: >= 1 and <= 60_000, MaxPotentialUnits: > 0, BarReturnCount: >= 2 and <= 8,
                Candidate: { ActionIndex: >= 1 and <= SizeLimit, PhysicalQuoteLine: >= 1 and <= SizeLimit, Units: > 0 } } ||
            !DateTimeOffset.TryParseExact(plan.FixtureOriginUtc, OriginFormat, CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var origin) ||
            origin.ToString(OriginFormat, CultureInfo.InvariantCulture) != plan.FixtureOriginUtc)
            throw Refuse();
        Require(plan.BarTapeSha256 == pins[1] && plan.QuoteTapeSha256 == pins[2] && plan.ScenarioSha256 == pins[3]);
        var spreadLimit = ParseRatio(plan.MaxRelativeSpread);
        var variationLimit = ParseRatio(plan.MaxBarVariation);
        long Tick(DateTimeOffset t) => t.UtcTicks - origin.UtcTicks;

        var quotes = PinnedSyntheticInput.Read(args[5], 128 << 10, pins[2], "entry feature quotes");
        var scenarioBytes = PinnedSyntheticInput.Read(args[7], 64 << 10, pins[3], "entry feature scenario");
        Require(!quotes.AsSpan().StartsWith("\uFEFF"u8));
        _ = Utf8.GetCharCount(quotes);
        var scenario = PaperScenario.DecodeCaptured(quotes, scenarioBytes);
        Require(scenario.Quotes.Length is >= 1 and <= SizeLimit && scenario.Actions.Length <= SizeLimit &&
            scenario.Quotes.All(q => q.Length is > 0 and <= 4096));
        var tape = new QuoteReplayReader(plan.MaxQuoteAgeMs).Read(scenario.Quotes).ToArray();
        Require(tape.All(a => a.Quote.Source == QuoteSource && a.Quote.Instrument == SyntheticBarAvailability.Instrument &&
            Tick(a.Quote.EventAtUtc) is >= 0 and <= MaxRelativeTick && Tick(a.Quote.ReceivedAtUtc) is >= 0 and <= MaxRelativeTick));

        var sealedCandidate = plan.Candidate;
        Require(sealedCandidate.ActionIndex <= scenario.Actions.Length && sealedCandidate.PhysicalQuoteLine <= tape.Length);
        var candidate = scenario.Actions[sealedCandidate.ActionIndex - 1];
        var candidateQuote = tape[sealedCandidate.PhysicalQuoteLine - 1];
        Require(candidate is { Type: "submit", Side: "buy" } && candidate.Id == sealedCandidate.Id &&
            candidate.OrderId == sealedCandidate.OrderId && candidate.Units == sealedCandidate.Units &&
            candidate.Line == candidateQuote.Line && sealedCandidate.Sequence == candidateQuote.Quote.Sequence &&
            sealedCandidate.EventTick == Tick(candidateQuote.Quote.EventAtUtc) &&
            sealedCandidate.StrictlyPriorBarReceiptCutTick == Tick(candidateQuote.Quote.ReceivedAtUtc));

        var boundVersions = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        var boundActions = new Dictionary<string, PaperAction>(StringComparer.OrdinalIgnoreCase);
        for (int i = 0; i < scenario.Actions.Length; i++)
        {
            var a = scenario.Actions[i];
            Require(a.Line <= tape.Length);
            if (i + 1 == sealedCandidate.ActionIndex) continue;
            Require(!a.OrderId.Equals(candidate.OrderId, StringComparison.OrdinalIgnoreCase) &&
                !a.Id.Equals(candidate.Id, StringComparison.OrdinalIgnoreCase) && a.Line != candidate.Line);
            if (boundActions.TryGetValue(a.Id, out var previous))
            {
                Require(previous.Id == a.Id && previous.SamePayload(a));
            }
            else
            {
                boundActions.Add(a.Id, a);
                if (a.Type == "submit")
                    Require(boundVersions.TryAdd(a.OrderId, a.OrderId) && (a.Line < candidate.Line ? a.Side == "buy" : a.Side == "sell"));
            }
            Require(boundVersions.TryGetValue(a.OrderId, out var version) && version == a.OrderId);
        }

        // Both roles use an explicit authored clock origin, not a transferable
        // observation ordinal. All bar receipts *tied* with the quote wait.
        var feature = SyntheticBarAvailability.LatestEndedWindow(args[3], pins[1],
            sealedCandidate.StrictlyPriorBarReceiptCutTick.ToString(CultureInfo.InvariantCulture), "0", plan.BarReturnCount + 1);
        var calculated = Variation.Compute(feature.Slots, plan.BarReturnCount);

        var q = candidateQuote.Quote;
        string quoteLineSha256 = PinnedSyntheticInput.Hash(Utf8.GetBytes(scenario.Quotes[sealedCandidate.PhysicalQuoteLine - 1]));
        Variation.Magnitude? spread = candidateQuote.EntryDataReady
            ? new(PaperMoney.Scaled(q.Ask) - PaperMoney.Scaled(q.Bid), PaperMoney.Scaled(q.Bid)) : null;
        string? preApplyVeto = spread is null ? "nativeQuoteNotReady" :
            spread.Exceeds(spreadLimit) ? "spreadAboveFixtureLimit" :
            calculated.SquaredReturns is null ? "barWindowUnavailable" :
            calculated.SquaredReturns.Exceeds(variationLimit) ? "variationAboveFixtureLimit" : null;
        var quoteProof = new
        {
            physicalLine = candidateQuote.Line, q.Sequence, q.Source, q.Instrument, quoteLineSha256,
            eventTick = Tick(q.EventAtUtc), receiptTick = Tick(q.ReceivedAtUtc), nativeResult = candidateQuote.Result,
            bid = spread is null ? null : PaperMoney.Format(PaperMoney.Scaled(q.Bid)),
            ask = spread is null ? null : PaperMoney.Format(PaperMoney.Scaled(q.Ask)),
            relativeSpread = spread is not null ? Reduced(spread.Numerator, spread.Denominator).Wire() : null
        };
        var cutBarProof = new
        {
            plan.BarReturnCount, source = SyntheticBarAvailability.Source, feature.SessionId, feature.PriceDenominator,
            strictBeforeReceiptTick = feature.LocalReceiptTick, barThroughPhysicalOrdinalAtTick = 0,
            method = Variation.Method, calculated.State, scheduledCloses = Variation.VisibleCloses(feature.Slots),
            exactSumSquaredSimpleReturns = calculated.SquaredReturns?.Wire()
        };
        var assertions = new
        {
            plan.Clock, plan.FixtureOriginUtc, plan.MaxQuoteAgeMs, plan.MaxPotentialUnits,
            plan.MaxRelativeSpread, plan.MaxBarVariation, quote = quoteProof, bars = cutBarProof,
            action = new { sealedCandidate.ActionIndex, candidate.Id, candidate.OrderId, candidate.Type, candidate.Side, candidate.Units }
        };

        var ledger = new ObservedLedger();
        var paper = new PaperOrderProcessor(ledger, plan.MaxPotentialUnits);
        var management = new List<Native>();
        Book? candidateBefore = null;
        Book? candidateAfter = null;
        Native? decision = null;
        int ordinal = 0;

        Book ReadBook()
        {
            var b = paper.ReadControlState();
            return new(b.HeldUnits, b.WorkingOrder is { Side: "buy" } w ? w.Outstanding : 0, b.WorkingOrder);
        }

        Native Apply(PaperAction a, QuoteAudit audit)
        {
            int index = ++ordinal;
            enteringNative?.Invoke(a.Id);
            var applied = paper.Apply(a, index, audit);
            var fill = ledger.Take(index);
            var after = ReadBook();
            Require(applied.Filled == (fill is not null) && applied.HeldAfter == after.HeldUnits &&
                applied.ReservedBuyAfter == after.ContingentBuyUnits);
            return new(index, a.Id, a.OrderId, a.Line, a.Type, a.Side, a.Units, applied.Outcome,
                applied.Reason, applied.UnitCap, fill, after);
        }

        for (int i = 0; i < scenario.Actions.Length; i++)
        {
            var a = scenario.Actions[i];
            if (i + 1 == sealedCandidate.ActionIndex)
            {
                candidateBefore = ReadBook();
                if (preApplyVeto is null)
                    decision = Apply(a, candidateQuote);
                Require(decision?.Fill is null);
                candidateAfter = ReadBook();
            }
            else management.Add(Apply(a, tape[a.Line - 1]));
        }
        Require(candidateBefore is not null && candidateAfter is not null);
        enteringNative?.Invoke(":complete");
        paper.Complete(scenario, plan.MaxQuoteAgeMs, ordinal);
        var evidence = new { assertions, before = candidateBefore, after = candidateAfter, preApplyVeto, native = decision };
        var report = new
        {
            schemaVersion = 1, kind = "syntheticQuoteBarOrderedFeatureEntry", syntheticOnly = true,
            inputPins = new { planSha256 = pins[0], barTapeSha256 = pins[1], quoteTapeSha256 = pins[2], scenarioSha256 = pins[3] },
            candidate = evidence,
            // The assessment digest covers only candidate-local facts, not
            // full input pins or past the candidate's cut.
            candidateEvidenceSha256 = PinnedSyntheticInput.Hash(JsonSerializer.SerializeToUtf8Bytes(evidence, Json)),
            nativeCapPercent = decision?.UnitCap is { } cap ? cap.Passed ? (int?)100 : 0 : null,
            nativeApplyCount = ordinal, otherNativeActions = management, endingBook = ReadBook(),
            actualClockAlignmentVerified = false, modelCalled = false, actualAccountVerified = false,
            brokerOrderSent = false, tradingAuthority = false
        };
        var encoded = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        Require(encoded.Length < 1 << 20);
        output.Write(encoded);
        output.WriteByte((byte)'\n');
    }

    private sealed class ObservedLedger() : PaperLedger(TextWriter.Null)
    {
        private int index;
        private PaperFill? latest;
        public override void Action(int i, PaperAction a, QuoteAudit q, string outcome, string? reason, int? originalIndex,
            PaperFill? fill, PaperOrder? order, PaperOrder? working, int position) => (index, latest) = (i, fill);

        internal PaperFill? Take(int expected)
        {
            Require(index == expected);
            var fill = latest;
            (index, latest) = (0, null);
            return fill;
        }
    }

    private static Variation.Magnitude ParseRatio(Variation.Ratio ratio)
    {
        static BigInteger Whole(string token)
        {
            Require(token.Length is >= 1 and <= 30 && token.All(char.IsAsciiDigit) &&
                (token.Length == 1 || token[0] != '0'));
            return BigInteger.Parse(token, NumberStyles.None, CultureInfo.InvariantCulture);
        }
        var n = Whole(ratio.Numerator);
        var d = Whole(ratio.Denominator);
        Require(d.Sign > 0 && BigInteger.GreatestCommonDivisor(n, d).IsOne);
        return new(n,d);
    }

    private static Variation.Magnitude Reduced(BigInteger n, BigInteger d)
    {
        Require(n.Sign >= 0 && d.Sign > 0);
        var factor = BigInteger.GreatestCommonDivisor(n, d);
        return new(n / factor, d / factor);
    }

    private static void Require([DoesNotReturnIf(false)] bool ok)
    {
        if (!ok) throw Refuse();
    }

    private static InvalidDataException Refuse() => new("Expected fully bound synthetic quote and bar feature inputs.");
}
