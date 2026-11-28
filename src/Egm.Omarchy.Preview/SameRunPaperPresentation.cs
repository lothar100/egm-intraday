using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record SameRunPaperPlan(int SchemaVersion, string Kind, bool SyntheticOnly, bool ControlsAvailable,
    string ReportSha256, string ActionId, string RunId, string Epoch, int PriorRevision, string PriorSnapshotSha256,
    string ForecastInputSha256, NativeWindow[] InitialWindows);

internal static class SameRunPaperPresentation
{
    // Exact finite authored fixture report; there is no caller-supplied digest or default candidate.
    private const int ReportBytes = 11441;
    private const string ReportSha = "31251cfbc37b20ac2bd8b380b16427a8f5fc246eec4169540d4065e18a7a8619";

    internal static SameRunPaperPlan Read(string path, string actionId)
    {
        if (!SnapshotCodec.IsId(actionId))
            throw new InvalidDataException("Select one exact same-run candidate ID.");
        using var file = File.OpenRead(path);
        var bytes = new byte[ReportBytes + 1];
        int count = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (count != ReportBytes || SnapshotCodec.Hash(bytes.AsSpan(0, count)) != ReportSha)
            throw new InvalidDataException("Expected the exact canonical same-run synthetic paper report.");
        using var doc = JsonDocument.Parse(bytes.AsMemory(0, count), new JsonDocumentOptions { AllowDuplicateProperties = false });
        var root = doc.RootElement;
        if (root.GetProperty("schemaVersion").GetInt32() != 1 || Text(root, "kind") != "syntheticSameRunPaperEvidence" ||
            !root.GetProperty("syntheticOnly").GetBoolean() || !root.GetProperty("paperOnly").GetBoolean() ||
            root.GetProperty("controlsAvailable").GetBoolean() || root.GetProperty("forecastInfluencedPaper").GetBoolean())
            throw new InvalidDataException("Expected historical same-run evidence without controls.");

        // Parse the very same bounded capture, and verify the selected row's native cursor and candidate association.
        var matches = root.GetProperty("candidates").EnumerateArray()
            .Where(row => Text(row.GetProperty("paperRule"), "actionId") == actionId).ToArray();
        if (matches.Length != 1) throw new InvalidDataException("Select one exact same-run candidate ID.");
        var row = matches[0];
        var input = row.GetProperty("input");
        var inputSha = Text(row, "inputSha256");
        var quote = input.GetProperty("quote");
        var action = input.GetProperty("action");
        var before = DecodeFrame(row.GetProperty("prior"));
        var after = DecodeFrame(row.GetProperty("after"));
        var rule = row.GetProperty("paperRule").Deserialize<PaperUnitCapRow>(SnapshotCodec.Json)
            ?? throw new InvalidDataException("Missing recorded paper hard-rule result.");
        var forecast = row.GetProperty("forecast");
        var view = RecordedForecastPresentation.ReadCase(forecast, out string verdict);
        long inputCut = input.GetProperty("inputCutoffTick").GetInt64();
        string run = Text(root, "runId"), epoch = Text(root, "epoch");
        if (before.Snapshot.RunId != run || after.Snapshot.RunId != run || before.Snapshot.Epoch != epoch ||
            after.Snapshot.Epoch != epoch || before.Snapshot.State.Complete || after.Snapshot.State.Complete ||
            before.Snapshot.Revision + 1 != rule.Index || after.Snapshot.Revision != rule.Index ||
            input.GetProperty("actionIndex").GetInt32() != rule.Index || Text(action, "id") != actionId ||
            Text(action, "orderId") != rule.OrderId || action.GetProperty("units").GetInt32() != rule.RequestedUnits ||
            Text(input, "priorSnapshotSha256") != before.SnapshotSha256 ||
            SnapshotCodec.Hash(Encoding.UTF8.GetBytes(input.GetRawText())) != inputSha ||
            after.Snapshot.State.LastAction is not { } applied || applied.Id != actionId ||
            applied.Outcome != rule.Outcome || applied.Reason != rule.Reason || rule.Filled ||
            rule.QuoteLine != quote.GetProperty("line").GetInt64() || rule.QuoteSequence != quote.GetProperty("sequence").GetInt64() ||
            view.SourceAvailableTick != quote.GetProperty("receivedTick").GetInt64() ||
            view.RequestTick != input.GetProperty("requestTick").GetInt64() ||
            view.DeadlineTick != input.GetProperty("deadlineTick").GetInt64() ||
            view.AsOfTick != input.GetProperty("applicationCutTick").GetInt64() ||
            Text(input, "requestId") != Text(forecast, "requestId"))
            throw new InvalidDataException("Forecast and native hard-rule rows do not name the same candidate and prior frame.");

        const string heading = "Separate native paper rule: potential unit cap";
        var gate = rule.Evaluation is { } evaluated
            ? new RecordedNativeRule(heading, evaluated.Passed ? "Pass" : "Block",
                FormattableString.Invariant($"Recorded predicate: held {evaluated.HeldBefore} + reserved {evaluated.ReservedBuyBefore} + requested {rule.RequestedUnits}; cap {evaluated.Cap}. No fill on this action."),
                evaluated.Passed ? 100 : 0)
            : new RecordedNativeRule(heading, "Not evaluated",
                "Earlier native disposition: " + rule.Reason + ". No cap percentage.", null);
        string clock = FormattableString.Invariant(
            $"Authored cut {inputCut}; request {view.RequestTick}; exclusive deadline {view.DeadlineTick}; application {view.AsOfTick} (fixture UTC ticks).");
        string observed = view.ObserverReceivedTick is { } tick
            ? "Authored observer received: " + tick.ToString(CultureInfo.InvariantCulture)
            : "No forecast receipt visible at the application cut.";
        string body = "HISTORICAL SAME-RUN SYNTHETIC PAPER EVIDENCE\n" +
            "No provider/model call, market odds, live state or controls. The forecast did not affect paper execution.\n\n" +
            FormattableString.Invariant($"Candidate: {actionId}; quote line {rule.QuoteLine}, sequence {rule.QuoteSequence}; prior native revision {before.Snapshot.Revision}.\n") +
            $"Native action: {rule.Outcome}; order {rule.OrderId}; no fill.\n\n" +
            $"Separate authored forecast: {verdict}\n{clock}\n{observed}";
        var window = new NativeWindow("sameRunPaper", "Same-Run Paper Evidence (synthetic)", 810, 600, body,
            MenuLabel: "Same-run paper evidence", RecordedForecast: view, RecordedNativeRule: gate);
        return new(1, "omarchySameRunSyntheticPaperPlan", true, false, ReportSha, actionId, run, epoch,
            before.Snapshot.Revision, before.SnapshotSha256, inputSha, [window]);
    }

    private static SnapshotFrame DecodeFrame(JsonElement value) => SnapshotCodec.Decode(
        Encoding.UTF8.GetBytes(value.GetRawText()));

    private static string Text(JsonElement value, string field) => value.GetProperty(field).GetString() ??
        throw new InvalidDataException("Missing pinned same-run text.");
}
