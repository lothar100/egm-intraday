using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Omarchy.Preview;

internal sealed record RecordedForecastRow(string Id, string Label, int ProbabilityPpm, decimal Percent,
    string BarText, double BarFraction);
internal sealed record RecordedForecastData(string EvidenceStatus, string DistributionState, string? AbstainReason,
    long SourceAvailableTick, long RequestTick, long DeadlineTick, long AsOfTick, long? ObserverReceivedTick,
    long? LatencyTicks, long? SourceAgeTicks, RecordedForecastRow[] Rows);
internal sealed record RecordedForecastPlan(int SchemaVersion, string Kind, bool SyntheticOnly, bool ControlsAvailable,
    string ReportSha256, string SnapshotSha256, string CaseId, string Task, string Basis, string Origin, int HorizonTicks,
    NativeWindow[] InitialWindows);

internal static class RecordedForecastPresentation
{
    private const int ReportBytes = 6636;
    private const string ReportSha256 = "1960947e816e2ad8fe3db731d7da72405de44a74eb0c43f4e576c75b27df52fc";
    private static readonly (string Id, string Label)[] Labels =
        [("targetFirst", "Target first"), ("stopFirst", "Stop first"), ("timeout", "Timeout")];

    internal static RecordedForecastPlan Read(string path, string caseId)
    {
        // Validate and interpret the same bounded capture. The caller can't supply or replace the pin.
        var bytes = new byte[ReportBytes + 1];
        using var file = File.OpenRead(path);
        int read = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (read != ReportBytes || Convert.ToHexStringLower(SHA256.HashData(bytes.AsSpan(0, read))) != ReportSha256)
            throw new InvalidDataException("Expected the exact canonical synthetic probability receipt report.");

        using var document = JsonDocument.Parse(bytes.AsMemory(0, read));
        var root = document.RootElement;
        if (root.GetProperty("schemaVersion").GetInt32() != 1 ||
            String(root, "kind") != "syntheticProbabilityReceiptRehearsal" ||
            !root.GetProperty("syntheticOnly").GetBoolean() || root.GetProperty("tradingAuthority").GetBoolean() ||
            root.GetProperty("calibrationMeasured").GetBoolean())
            throw new InvalidDataException("Unexpected synthetic probability receipt contract.");
        var matches = root.GetProperty("cases").EnumerateArray()
            .Where(x => string.Equals(String(x, "requestId"), caseId, StringComparison.Ordinal))
            .ToArray();
        if (matches.Length != 1) throw new InvalidDataException("Select one exact forecast case ID from the report.");
        var item = matches[0];
        var data = ReadCase(item, out string verdict);
        var (source, request, deadline, cut, observed, latency, age) =
            (data.SourceAvailableTick, data.RequestTick, data.DeadlineTick, data.AsOfTick, data.ObserverReceivedTick,
                data.LatencyTicks, data.SourceAgeTicks);
        string basis = String(root, "basis");
        string origin = String(root, "origin");
        int horizon = root.GetProperty("horizonTicks").GetInt32();
        string observedText = observed is { } observedTick
            ? FormattableString.Invariant($"Observer received tick: {observedTick}")
            : "No receipt observed at the selected as-of tick.";
        if (latency is { } latencyTicks)
            observedText += FormattableString.Invariant($"; latency: {latencyTicks} ticks");
        if (age is { } ageTicks)
            observedText += FormattableString.Invariant($"; source age: {ageTicks} ticks");
        string body = "HISTORICAL SYNTHETIC FORECAST EVIDENCE\n" +
            "Authored fixture, not a model call, market odds or measured calibration. No decision or trading control.\n\n" +
            $"Case: {caseId}\n{verdict}\n\n" +
            FormattableString.Invariant($"Source available: {source}; request: {request}; deadline: {deadline}; as of: {cut} (fixture ticks)\n") +
            observedText + "\n" + FormattableString.Invariant($"Horizon: {horizon} fixture ticks from observer receipt.");
        var window = new NativeWindow("recordedForecast", "Recorded Forecast (synthetic)", 670, 470, body,
            MenuLabel: "Recorded forecast", RecordedForecast: data);
        return new(1, "omarchyRecordedSyntheticForecastPlan", true, false, ReportSha256,
            String(root, "snapshotSha256"), caseId, String(root, "task"), basis, origin, horizon, [window]);
    }

    internal static RecordedForecastData ReadCase(JsonElement item, out string verdict)
    {
        string status = String(item, "evidenceStatus");
        string distribution = String(item, "distributionState");
        string? reason = item.GetProperty("abstainReason").GetString();
        long source = item.GetProperty("sourceAvailableTick").GetInt64();
        long request = item.GetProperty("requestTick").GetInt64();
        long deadline = item.GetProperty("deadlineTick").GetInt64();
        long cut = item.GetProperty("asOfTick").GetInt64();
        long? observed = OptionalTick(item, "observerReceivedTick");
        long? latency = OptionalTick(item, "latencyTicks");
        long? age = OptionalTick(item, "sourceAgeTicks");
        if (distribution is not ("valid" or "invalid" or "not-observed") ||
            (distribution == "not-observed") != (observed is null) || observed > cut ||
            (observed is null && (latency is not null || age is not null)))
            throw new InvalidDataException("Unexpected observation state in the pinned forecast case.");

        var ppm = item.GetProperty("evidencePpm");
        RecordedForecastRow[] rows;
        if (status == "eligibleSyntheticEvidence" && distribution == "valid" && reason is null &&
            observed is not null && observed >= request && observed < deadline &&
            latency == observed - request && age == observed - source)
        {
            rows = Labels.Select(label =>
            {
                int value = ppm.GetProperty(label.Id).GetInt32();
                if (value is < 0 or > 1_000_000) throw new InvalidDataException("Forecast parts per million out of range.");
                decimal percent = value / 10_000m;
                return new RecordedForecastRow(label.Id, label.Label, value, percent,
                    percent.ToString("0.####", CultureInfo.InvariantCulture) + "%", value / 1_000_000.0);
            }).ToArray();
            if (ppm.EnumerateObject().Count() != Labels.Length || rows.Sum(row => row.ProbabilityPpm) != 1_000_000)
                throw new InvalidDataException("Forecast must be a complete three-outcome distribution.");
            verdict = "Eligible synthetic evidence: recorded outcome distribution";
        }
        else if (status == "abstain" && reason is not null && ppm.ValueKind == JsonValueKind.Null)
        {
            rows = [];
            verdict = "Abstained: " + ReasonLabel(reason) + ". No outcome distribution shown.";
        }
        else throw new InvalidDataException("Unexpected forecast eligibility state.");

        return new(status, distribution, reason, source, request, deadline, cut, observed, latency, age, rows);
    }

    private static string String(JsonElement parent, string property) => parent.GetProperty(property).GetString()
        ?? throw new InvalidDataException("Missing pinned forecast text.");

    private static long? OptionalTick(JsonElement parent, string key)
    {
        var element = parent.GetProperty(key);
        return element.ValueKind == JsonValueKind.Null ? null : element.GetInt64();
    }

    private static string ReasonLabel(string meaning) => meaning switch
    {
        "lateReceipt" => "receipt at or after the deadline",
        "notObservedAtAsOf" => "no receipt observed as of this tick",
        "missingAtDeadline" => "no receipt observed by the deadline",
        "receiptBeforeRequest" => "receipt preceded the request",
        "staleSource" => "source data was too old at receipt",
        "incompatibleCalibrationFixture" => "fixture compatibility check failed",
        "identityMismatch" => "receipt identity did not match the request",
        "invalidPayload" => "invalid recorded response",
        "invalidDistribution" => "invalid outcome distribution",
        _ => throw new InvalidDataException("Unknown pinned forecast abstention reason.")
    };
}
