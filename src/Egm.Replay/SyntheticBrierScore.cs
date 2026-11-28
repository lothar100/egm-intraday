using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Score only an explicitly matched teaching fixture, never provider forecasts or trading outcomes.
internal static class SyntheticBrierScore
{
    private const string Protocol = "synthetic-executable-barriers-v1";
    private const string FixtureId = "synthetic-barrier-authored-forecast-v1";
    private const string ReportSha = "e48105261d292acfeb744ebb326713b185777fdc181ef910747944886b02f34c";
    private const string StudySha = "6e789a5af1164e8ac32842225356f690099a4eccf6519e20ddba4ebceb0c33a5";
    private const string PlanSha = "b0b29dbd8a20f37677a14677cad7436ee4800425ded9950fb028580fb21364fc";
    private const int Count = 16;
    private const int Ppm = 1_000_000;
    private const long Scale = (long)Ppm * Ppm;
    private static readonly Vector Reference = new(250_000, 250_000, 500_000);
    private static readonly string[] Classes = ["TARGET_FIRST", "STOP_FIRST", "TIMEOUT"];

    private sealed record Forecasts(int SchemaVersion, string Fixture, string BarrierProtocol, string StudySha256,
        string PlanSha256, string BarrierReportSha256, Forecast[] ForecastRows);
    private sealed record Forecast(string Id, long ObserverResponseOffsetTicks, JsonElement DistributionPpm);
    private sealed record Vector(int TargetFirst, int StopFirst, int Timeout);
    private sealed record Result(string Id, string Split, long ObserverResponseOffsetTicks, string? Label, string LabelReason,
        Vector? ForecastPpm, string Coverage, long? ForecastBrierNumerator, long? ReferenceBrierNumerator);

    internal static void Write(string forecastPath, string labelPath, Stream output)
    {
        var forecastsRaw = PaperScenario.ReadBounded(forecastPath, "brierForecastByteLimit", 32 << 10);
        var forecasts = JsonSerializer.Deserialize<Forecasts>(forecastsRaw, QuoteReplayReader.Json);
        if (forecasts is not { SchemaVersion: 1 } || forecasts.Fixture != FixtureId || forecasts.BarrierProtocol != Protocol
            || forecasts.StudySha256 != StudySha || forecasts.PlanSha256 != PlanSha
            || forecasts.BarrierReportSha256 != ReportSha || forecasts.ForecastRows.Length != Count)
            throw new InvalidDataException("Expected the exact synthetic barrier evidence pins and a complete forecast cohort.");

        var reportsRaw = PaperScenario.ReadBounded(labelPath, "brierLabelByteLimit", 16 << 10);
        if (Hash(reportsRaw) != ReportSha)
            throw new InvalidDataException("Barrier report differs from the exact original fixed evidence.");
        using var document = JsonDocument.Parse(reportsRaw, new JsonDocumentOptions { AllowDuplicateProperties = false });
        var labels = document.RootElement;
        if (labels.GetProperty("kind").GetString() != "syntheticExecutableBarrierLabels" ||
            labels.GetProperty("protocol").GetString() != Protocol ||
            labels.GetProperty("planSha256").GetString() != PlanSha || labels.GetProperty("studySha256").GetString() != StudySha ||
            !labels.GetProperty("syntheticOnly").GetBoolean() || !labels.GetProperty("scorerOnly").GetBoolean() ||
            labels.GetProperty("labels").GetArrayLength() != Count)
            throw new InvalidDataException("Unexpected barrier report provenance.");

        var byId = new Dictionary<string, Forecast>(StringComparer.Ordinal);
        foreach (var f in forecasts.ForecastRows)
            if (f is null || f.Id.Length is < 1 or > 32 || !byId.TryAdd(f.Id, f))
                throw new InvalidDataException("Missing or duplicate authored forecast identity.");

        var rows = new List<Result>(Count);
        foreach (var label in labels.GetProperty("labels").EnumerateArray())
        {
            var id = label.GetProperty("id").GetString()!;
            var split = label.GetProperty("split").GetString()!;
            var tick = label.GetProperty("observerResponseOffsetTicks").GetInt64();
            var outcome = label.GetProperty("label").GetString();
            int classIndex = outcome is null ? -1 : Array.IndexOf(Classes, outcome);
            if (!byId.Remove(id, out var f) || f.ObserverResponseOffsetTicks != tick || (outcome is not null && classIndex < 0))
                throw new InvalidDataException("Forecast identity or response tick does not match pinned case.");
            var vector = f.DistributionPpm.ValueKind == JsonValueKind.Null ? null : Decode(f.DistributionPpm);
            bool resolved = classIndex >= 0;
            bool eligible = vector is not null;
            string coverage = (resolved, eligible) switch
            {
                (true, true) => "scored",
                (true, false) => "resolvedAbstained",
                (false, true) => "unresolvedEligible",
                _ => "unresolvedAbstained"
            };
            rows.Add(new(id, split, tick, outcome, label.GetProperty("reason").GetString()!, vector, coverage,
                resolved && eligible ? Numerator(vector!, classIndex) : null,
                resolved && eligible ? Numerator(Reference, classIndex) : null));
        }
        if (byId.Count > 0) throw new InvalidDataException("Unexpected forecast case identity.");

        var report = new
        {
            schemaVersion = 1, kind = "syntheticMatchedBrierAssay", syntheticOnly = true,
            rankingsComputed = false, calibrationMeasured = false, modelExecuted = false,
            metric = "sum-of-three-squared-errors-mean-over-matched-sessions", scalePerScoredSession = Scale,
            fixture = FixtureId, forecastSha256 = Hash(forecastsRaw), barrierProtocol = Protocol,
            barrierReportSha256 = ReportSha, studySha256 = StudySha, planSha256 = PlanSha,
            classes = Classes, referenceKind = "predeclared-fixed-vector-not-fitted", referencePpm = Reference,
            sessions = rows, overall = Summarize("all", rows),
            splits = new[] { "dev", "eval" }.Select(split => Summarize(split, rows.Where(r => r.Split == split).ToArray())).ToArray()
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static Vector Decode(JsonElement token)
    {
        if (token.ValueKind != JsonValueKind.Object || token.EnumerateObject().Count() != 3)
            throw new InvalidDataException("Expected an exact three-class forecast vector or explicit null.");
        int Read(string field)
        {
            if (!token.TryGetProperty(field, out var v) || v.ValueKind != JsonValueKind.Number ||
                !v.TryGetInt32(out int n) || n is < 0 or > Ppm || v.GetRawText() != n.ToString(CultureInfo.InvariantCulture))
                throw new InvalidDataException("Expected canonical integer millionths.");
            return n;
        }
        int target = Read("targetFirst"), stop = Read("stopFirst"), timeout = Read("timeout");
        if (target + stop + timeout != Ppm) throw new InvalidDataException("The exact forecast distribution must sum to one million.");
        return new(target, stop, timeout);
    }

    private static long Numerator(Vector v, int observed)
    {
        static long Sq(long x) => x * x;
        return Sq(v.TargetFirst - (observed == 0 ? Ppm : 0)) +
               Sq(v.StopFirst - (observed == 1 ? Ppm : 0)) + Sq(v.Timeout - (observed == 2 ? Ppm : 0));
    }

    private static object Summarize(string split, IReadOnlyCollection<Result> rows)
    {
        var scored = rows.Where(r => r.Coverage == "scored").ToArray();
        long denominator = scored.Length * Scale;
        return new
        {
            split, sessionCount = rows.Count, scored = scored.Length,
            resolvedAbstained = rows.Count(r => r.Coverage == "resolvedAbstained"),
            unresolvedEligible = rows.Count(r => r.Coverage == "unresolvedEligible"),
            unresolvedAbstained = rows.Count(r => r.Coverage == "unresolvedAbstained"),
            resolvedClassCounts = Classes.Select(label => new { label, count = rows.Count(r => r.Label == label) }).ToArray(),
            scoredClassCounts = Classes.Select(label => new { label, count = scored.Count(r => r.Label == label) }).ToArray(),
            matchedDenominator = denominator,
            forecastMean = denominator == 0 ? null : new { numerator = scored.Sum(r => r.ForecastBrierNumerator!.Value), denominator },
            referenceMean = denominator == 0 ? null : new { numerator = scored.Sum(r => r.ReferenceBrierNumerator!.Value), denominator }
        };
    }

    private static string Hash(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
}
