using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal sealed class SyntheticBenchmarkRefusal(string message) : IOException(message);

// Observer-clock comparison of two synthetic bid endpoints, not an
// eligibility check. Each tape is interpreted by its existing native gate.
internal static class SyntheticBenchmarkContext
{
    private const string Clock = "authoredSharedUtc100ns";
    private const int PlanLimit = 16 << 10;
    private const int TapeLimit = 256 << 10;
    private const int LineLimit = 2 << 10;
    private const int RowLimit = 512;
    private const int PriceScale = 12;
    private const int MaxPriceDigits = 24;
    private const long AgeLimitTicks = 600_000_000;
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);
    private static readonly JsonDocumentOptions StrictJson = new() { AllowDuplicateProperties = false, MaxDepth = 4 };

    private sealed record Scope(string Source, string Instrument);
    private sealed record TapeBinding(Scope Scope, string Sha256);
    private sealed record Anchor(long PhysicalLine, long Sequence, DateTimeOffset SourceAtUtc, DateTimeOffset ReceiptAtUtc);
    private sealed record BenchmarkAge(long MaxSourceAgeTicks, long MaxReceiptAgeTicks);
    private sealed record Plan(TapeBinding Target, TapeBinding Benchmark, int NativeMaxQuoteAgeMs,
        BenchmarkAge BenchmarkAge, Anchor Reference, Anchor Decision);
    private sealed record RawRow(string Text, DateTimeOffset Source, DateTimeOffset Receipt, ExactPrice Bid, ExactPrice Ask);
    private readonly record struct ExactPrice(decimal Native, BigInteger Units);
    private sealed record Observation(QuoteAudit Audit, Anchor Anchor, ExactPrice Bid, ExactPrice Ask);
    private enum EndpointStatus { Ready, NoStrictPriorObservation, NativeQuoteNotReady, SourceTooOld, ReceiptTooOld, BothClocksTooOld }
    private sealed record Endpoint(EndpointStatus Status, Anchor? VisibleAnchor, QuoteResult? NativeVerdict,
        long? SourceAgeTicks, long? ReceiptAgeTicks, decimal? Bid, decimal? Ask);
    private sealed record Sample(Endpoint Description, BigInteger? BidUnits);
    private enum MovementStatus { Computed, EndpointUnavailable, SameBenchmarkObservation }
    private sealed record Fraction(string Numerator, string Denominator);
    private sealed record Movement(MovementStatus Status, Fraction? SimpleReturn);

    internal static void Write(string planPath, string planPin, string targetPath, string targetPin,
        string benchmarkPath, string benchmarkPin, Stream output)
    {
        if (!PinnedSyntheticInput.IsPin(planPin) || !PinnedSyntheticInput.IsPin(targetPin) ||
            !PinnedSyntheticInput.IsPin(benchmarkPin) || targetPin == benchmarkPin)
            throw new SyntheticBenchmarkRefusal("expected separate retained lowercase SHA-256 pins");
        var rawPlan = PinnedSyntheticInput.Read(planPath, PlanLimit, planPin, "benchmark plan");
        var plan = ReadPlan(rawPlan);
        if (targetPin != plan.Target.Sha256 || benchmarkPin != plan.Benchmark.Sha256)
            throw new SyntheticBenchmarkRefusal("target and benchmark pins must match their exact planned roles");
        var rawTarget = PinnedSyntheticInput.Read(targetPath, TapeLimit, targetPin, "target quote tape");
        var rawBenchmark = PinnedSyntheticInput.Read(benchmarkPath, TapeLimit, benchmarkPin, "benchmark quote tape");

        // Fully revalidate both immutable captures, including any suffix.
        // Invalid-input refusal is not an online prefix/noninterference claim.
        var target = ReadTape(rawTarget, plan.Target.Scope, plan.NativeMaxQuoteAgeMs);
        var benchmark = ReadTape(rawBenchmark, plan.Benchmark.Scope, plan.NativeMaxQuoteAgeMs);
        var reference = FindTarget(target, plan.Reference);
        var decision = FindTarget(target, plan.Decision);
        var benchmarkReference = FindBenchmark(benchmark, plan.Reference.ReceiptAtUtc, plan.BenchmarkAge);
        var benchmarkDecision = FindBenchmark(benchmark, plan.Decision.ReceiptAtUtc, plan.BenchmarkAge);
        var targetMove = Measure(reference, decision, requireDistinct: false);
        var benchmarkMove = Measure(benchmarkReference, benchmarkDecision, requireDistinct: true);
        Fraction? difference = null;
        if (targetMove.Status == MovementStatus.Computed && benchmarkMove.Status == MovementStatus.Computed)
        {
            BigInteger a = reference.BidUnits!.Value, b = decision.BidUnits!.Value;
            BigInteger c = benchmarkReference.BidUnits!.Value, d = benchmarkDecision.BidUnits!.Value;
            difference = Ratio((b - a) * c - (d - c) * a, a * c);
        }

        var report = new
        {
            schemaVersion = 1, kind = "syntheticStrictPriorBenchmarkContext",
            clock = Clock, nanosecondsPerTick = 100, benchmarkReceiptRule = "strictlyBeforeEachTargetReceipt",
            priceBasis = "nativeReadyBidAtTwoEndpoints",
            plan.NativeMaxQuoteAgeMs, plan.BenchmarkAge,
            target = new { plan.Target.Scope, reference = reference.Description, decision = decision.Description, movement = targetMove },
            benchmark = new { plan.Benchmark.Scope, reference = benchmarkReference.Description,
                decision = benchmarkDecision.Description, movement = benchmarkMove },
            targetMinusBenchmarkSimpleReturn = difference,
            syntheticOnly = true, descriptiveOnly = true, continuousCoverageVerified = false,
            realClockSynchronizationVerified = false, entryEligibilityDecided = false, strategyExecuted = false
        };
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static Plan ReadPlan(byte[] raw)
    {
        using var doc = JsonDocument.Parse(raw, StrictJson);
        var root = doc.RootElement;
        RequireFields(root, "schemaVersion", "kind", "clock", "target", "benchmark", "nativeMaxQuoteAgeMs",
            "benchmarkAge", "reference", "decision");
        if (Integer(root, "schemaVersion", 1, 1) != 1 || String(root, "kind") != "syntheticBenchmarkPlan" ||
            String(root, "clock") != Clock)
            throw new SyntheticBenchmarkRefusal("expected the authored synthetic benchmark plan and clock");
        var target = ReadBinding(root.GetProperty("target"));
        var benchmark = ReadBinding(root.GetProperty("benchmark"));
        string[] roles = [target.Scope.Source, target.Scope.Instrument, benchmark.Scope.Source, benchmark.Scope.Instrument];
        if (roles.Distinct(StringComparer.OrdinalIgnoreCase).Count() != roles.Length ||
            target.Sha256 == benchmark.Sha256)
            throw new SyntheticBenchmarkRefusal("fixture scope labels for the two roles must be distinct");
        var age = root.GetProperty("benchmarkAge");
        RequireFields(age, "maxSourceAgeTicks", "maxReceiptAgeTicks");
        var reference = ReadAnchor(root.GetProperty("reference"));
        var decision = ReadAnchor(root.GetProperty("decision"));
        if (decision.PhysicalLine <= reference.PhysicalLine || decision.Sequence <= reference.Sequence ||
            decision.ReceiptAtUtc <= reference.ReceiptAtUtc)
            throw new SyntheticBenchmarkRefusal("target anchors must advance in physical line, sequence and local receipt");
        return new(target, benchmark, (int)Integer(root, "nativeMaxQuoteAgeMs", 1, 60_000),
            new(Integer(age, "maxSourceAgeTicks", 0, AgeLimitTicks), Integer(age, "maxReceiptAgeTicks", 0, AgeLimitTicks)),
            reference, decision);
    }

    private static TapeBinding ReadBinding(JsonElement element)
    {
        RequireFields(element, "source", "instrument", "sha256");
        var source = String(element, "source");
        var instrument = String(element, "instrument");
        var sha = String(element, "sha256");
        if (source.Length is < 1 or > 48 || source[0] is < 'a' or > 'z' ||
            source.Any(c => c is not (>= 'a' and <= 'z' or >= '0' and <= '9' or '-')) ||
            instrument.Length is < 1 or > 24 || instrument[0] is < 'A' or > 'Z' ||
            instrument.Any(c => c is not (>= 'A' and <= 'Z' or >= '0' and <= '9' or '-')) ||
            !PinnedSyntheticInput.IsPin(sha))
            throw new SyntheticBenchmarkRefusal("invalid exact synthetic quote scope or tape binding");
        return new(new(source, instrument), sha);
    }

    private static Anchor ReadAnchor(JsonElement element)
    {
        RequireFields(element, "physicalLine", "sequence", "sourceAtUtc", "receiptAtUtc");
        return new(Integer(element, "physicalLine", 1, RowLimit), Integer(element, "sequence", 1, long.MaxValue),
            ReadClock(element.GetProperty("sourceAtUtc")), ReadClock(element.GetProperty("receiptAtUtc")));
    }

    private static void RequireFields(JsonElement element, params string[] names)
    {
        if (element.ValueKind != JsonValueKind.Object || element.EnumerateObject().Count() != names.Length ||
            names.Any(name => !element.TryGetProperty(name, out _)))
            throw new SyntheticBenchmarkRefusal("unexpected exact fields in benchmark plan or quote row");
    }

    private static string String(JsonElement element, string property) =>
        element.GetProperty(property).ValueKind == JsonValueKind.String && element.GetProperty(property).GetString() is { } value
            ? value : throw new SyntheticBenchmarkRefusal("expected a fixture string");

    private static long Integer(JsonElement element, string property, long minimum, long maximum)
    {
        var token = element.GetProperty(property);
        if (token.ValueKind != JsonValueKind.Number || !token.TryGetInt64(out var value) ||
            value < minimum || value > maximum || token.GetRawText() != value.ToString(CultureInfo.InvariantCulture))
            throw new SyntheticBenchmarkRefusal("expected a canonical bounded whole integer");
        return value;
    }

    private static DateTimeOffset ReadClock(JsonElement element)
    {
        if (element.ValueKind == JsonValueKind.String && element.GetString() is { } text &&
            (text.EndsWith('Z') || text.EndsWith("+00:00", StringComparison.Ordinal)))
        {
            // Disallow JSON escape spellings of the clock, in addition to
            // preventing truncation of precision by the native parser.
            if (!element.GetRawText().AsSpan()[1..^1].SequenceEqual(text))
                throw new SyntheticBenchmarkRefusal("expected an exact UTC clock without JSON escapes");
            int body = text.Length - (text.EndsWith('Z') ? 1 : 6);
            if (body >= 19 && text[10] == 'T' && (body == 19 ||
                body is >= 21 and <= 27 && text[19] == '.' && AllDigits(text.AsSpan(20, body - 20))) &&
                element.TryGetDateTimeOffset(out var exact))
                return exact;
        }
        throw new SyntheticBenchmarkRefusal("expected an exact UTC clock with at most seven fractional digits");
    }

    private static bool AllDigits(ReadOnlySpan<char> chars) => !chars.ContainsAnyExceptInRange('0', '9');

    private static ExactPrice ReadPrice(JsonElement element)
    {
        if (element.ValueKind != JsonValueKind.Number)
            throw new SyntheticBenchmarkRefusal("expected an exact bounded native decimal quote price");
        var text = element.GetRawText();
        ReadOnlySpan<char> unsigned = text[0] == '-' ? text.AsSpan(1) : text;
        int point = unsigned.IndexOf('.');
        ReadOnlySpan<char> integral = point < 0 ? unsigned : unsigned[..point];
        ReadOnlySpan<char> fractional = point < 0 ? [] : unsigned[(point + 1)..];
        if (integral.Length == 0 || integral.Length + fractional.Length > MaxPriceDigits ||
            fractional.Length > PriceScale || !AllDigits(integral) || !AllDigits(fractional) ||
            !element.TryGetDecimal(out var native))
            throw new SyntheticBenchmarkRefusal("expected an exact bounded native decimal quote price");
        BigInteger coefficient = BigInteger.Parse(string.Concat(integral, fractional), CultureInfo.InvariantCulture);
        if (text[0] == '-')
            coefficient = -coefficient;
        // Check against the native decimal bits, not a second decimal rounding step.
        int[] bits = decimal.GetBits(native);
        var nativeCoefficient = ((BigInteger)(uint)bits[2] << 64) | ((BigInteger)(uint)bits[1] << 32) | (uint)bits[0];
        if (bits[3] < 0)
            nativeCoefficient = -nativeCoefficient;
        int nativeScale = (bits[3] >> 16) & 0xff;
        var normalized = coefficient * BigInteger.Pow(10, PriceScale - fractional.Length);
        if (normalized * BigInteger.Pow(10, nativeScale) != nativeCoefficient * BigInteger.Pow(10, PriceScale))
            throw new SyntheticBenchmarkRefusal("native decimal quote price did not round-trip exactly");
        return new(native, normalized);
    }

    private static Observation[] ReadTape(byte[] raw, Scope scope, int nativeMaxQuoteAgeMs)
    {
        string text = StrictUtf8.GetString(raw);
        if (!text.EndsWith('\n') || text.Contains('\r'))
            throw new SyntheticBenchmarkRefusal("quote tapes require LF-terminated NDJSON records");
        var lines = text.Split('\n');
        if (lines.Length is < 2 or > RowLimit + 1)
            throw new SyntheticBenchmarkRefusal("quote tape exceeded its physical row budget");
        var rows = new RawRow[lines.Length - 1];
        for (int i = 0; i < rows.Length; i++)
        {
            var line = lines[i];
            if (line.Length == 0 || StrictUtf8.GetByteCount(line) > LineLimit)
                throw new SyntheticBenchmarkRefusal("quote row is empty or exceeds its byte budget");
            using var doc = JsonDocument.Parse(line, StrictJson);
            var root = doc.RootElement;
            RequireFields(root, "schemaVersion", "source", "instrument", "sequence", "kind", "eventAtUtc",
                "receivedAtUtc", "bid", "ask", "marketStatus");
            if (String(root, "source") != scope.Source || String(root, "instrument") != scope.Instrument)
                throw new SyntheticBenchmarkRefusal("quote row disagrees with its exact planned instrument and source");
            rows[i] = new(line, ReadClock(root.GetProperty("eventAtUtc")), ReadClock(root.GetProperty("receivedAtUtc")),
                ReadPrice(root.GetProperty("bid")), ReadPrice(root.GetProperty("ask")));
        }

        var result = new Observation[rows.Length];
        foreach (var audit in new QuoteReplayReader(nativeMaxQuoteAgeMs).Read(rows.Select(row => row.Text)))
        {
            var q = audit.Quote;
            var exact = rows[(int)audit.Line - 1];
            if (q.Bid != exact.Bid.Native || q.Ask != exact.Ask.Native ||
                q.EventAtUtc != exact.Source || q.ReceivedAtUtc != exact.Receipt)
                throw new SyntheticBenchmarkRefusal("native replay changed exact quote values or clocks");
            result[(int)audit.Line - 1] = new(audit, new(audit.Line, q.Sequence, q.EventAtUtc, q.ReceivedAtUtc),
                exact.Bid, exact.Ask);
        }
        return result;
    }

    private static Sample FindTarget(Observation[] tape, Anchor expected)
    {
        if (expected.PhysicalLine > tape.Length || tape[(int)expected.PhysicalLine - 1].Anchor != expected)
            throw new SyntheticBenchmarkRefusal("target anchor did not match the exact physical line, sequence and clocks");
        return Describe(tape[(int)expected.PhysicalLine - 1], expected.ReceiptAtUtc, null);
    }

    private static Sample FindBenchmark(Observation[] tape, DateTimeOffset cut, BenchmarkAge policy)
    {
        Observation? effective = null;
        foreach (var row in tape)
        {
            // A tie in separate tapes does not establish cross-source order.
            if (row.Anchor.ReceiptAtUtc >= cut)
                break;
            if (row.Audit.Result is not (QuoteResult.Duplicate or QuoteResult.OutOfOrder))
                effective = row;
        }
        return effective is null ? new(new(EndpointStatus.NoStrictPriorObservation, null, null, null, null, null, null), null)
            : Describe(effective, cut, policy);
    }

    private static Sample Describe(Observation row, DateTimeOffset cut, BenchmarkAge? age)
    {
        long sourceAge = (cut - row.Anchor.SourceAtUtc).Ticks;
        long receiptAge = (cut - row.Anchor.ReceiptAtUtc).Ticks;
        var status = EndpointStatus.Ready;
        if (!row.Audit.EntryDataReady)
            status = EndpointStatus.NativeQuoteNotReady;
        else if (age is not null)
            status = (sourceAge > age.MaxSourceAgeTicks, receiptAge > age.MaxReceiptAgeTicks) switch
            {
                (true, true) => EndpointStatus.BothClocksTooOld,
                (true, false) => EndpointStatus.SourceTooOld,
                (false, true) => EndpointStatus.ReceiptTooOld,
                _ => EndpointStatus.Ready
            };
        bool ready = status == EndpointStatus.Ready;
        return new(new(status, row.Anchor, row.Audit.Result, sourceAge, receiptAge,
            ready ? row.Bid.Native : null, ready ? row.Ask.Native : null), ready ? row.Bid.Units : null);
    }

    private static Movement Measure(Sample start, Sample end, bool requireDistinct)
    {
        if (start.BidUnits is not { } prior || end.BidUnits is not { } next)
            return new(MovementStatus.EndpointUnavailable, null);
        if (requireDistinct && start.Description.VisibleAnchor == end.Description.VisibleAnchor)
            return new(MovementStatus.SameBenchmarkObservation, null);
        return new(MovementStatus.Computed, Ratio(next - prior, prior));
    }

    private static Fraction Ratio(BigInteger numerator, BigInteger denominator)
    {
        var gcd = BigInteger.GreatestCommonDivisor(numerator, denominator);
        return new((numerator / gcd).ToString(CultureInfo.InvariantCulture),
            (denominator / gcd).ToString(CultureInfo.InvariantCulture));
    }
}
