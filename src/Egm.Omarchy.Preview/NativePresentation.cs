using System.Globalization;
using System.Text.Json.Serialization;
using Egm.Snapshot;
using Egm.Omarchy.Preview;

internal sealed record PresentedCursor(string Status, string? RunId, string? Epoch, int? Revision, string? SnapshotSha256);
internal sealed record DesktopProjection(string SelectedRunId, PresentedCursor Cursor, PaperProjection? State);
internal sealed record NativeWindow(string Role, string Title, int Width, int Height, string Body,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)] bool Scrollable = false,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] string? MenuLabel = null,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] JevWindowData? Jev = null,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] RecordedQuotePlot? RecordedQuotes = null,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] RecordedForecastData? RecordedForecast = null,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] RecordedNativeRule? RecordedNativeRule = null)
{
    [JsonIgnore] internal CurrentStreamDetail? StreamDetail { get; init; }
    [JsonIgnore] internal PaperHourMode.FillInspectionRequest? FillInspection { get; init; }
}
internal sealed record RecordedNativeRule(string Heading, string Disposition, string Explanation, int? Percent);
internal sealed record NativeWindowPlan(int SchemaVersion, string Kind, string SelectedRunId, PresentedCursor Cursor,
    bool ControlsAvailable, NativeWindow[] InitialWindows);

internal static class NativePresentation
{
    internal static NativeWindowPlan Build(DesktopProjection model, string? streamEnd = null)
    {
        var cursor = model.Cursor;
        var state = model.State;
        const string fixture = "Offline paper fixture. No live connection or trading controls.";
        string status = cursor.Status switch
        {
            "validatedSnapshot" => "Validated recorded snapshot",
            "staleLastKnown" => "Stale last-known snapshot",
            "selectedHistoricalFixture" => "Selected historical fixture observation; not the latest or current state",
            _ => "No validated snapshot"
        };
        string displayed = cursor.RunId ?? "none";
        string identity = $"Selected run: {model.SelectedRunId}\nDisplayed run: {displayed}\n" +
            $"Epoch: {cursor.Epoch ?? "none"}\nRevision: {cursor.Revision?.ToString(CultureInfo.InvariantCulture) ?? "none"}";
        string stream = streamEnd is null ? "" : $"\nLocal input ended: {streamEnd}";
        string prefix = $"{fixture}\n{status}{stream}\n\n";
        string explorer = prefix + identity + (state is null ? "" :
            $"\nQuote SHA-256: {state.QuoteSha256}\nScenario SHA-256: {state.ScenarioSha256}");
        string paper = prefix + identity + (state is null ? "" : FormattableString.Invariant(
            $"\n\nHeld units: {state.HeldUnits}\nReserved buy units: {state.ContingentBuyUnits}\nPotential units: {state.PotentialUnits} / cap {state.MaxPotentialUnits}\nWorking order: {state.WorkingOrderId ?? "none"}\nReplay input completed: {(state.Complete ? "yes" : "no")}"));
        string action = state?.LastAction is { } a ? FormattableString.Invariant(
            $"Action {a.Index} on quote {a.Line}\nID: {a.Id}\nType: {a.Type}\nOutcome: {a.Outcome}\nReason: {a.Reason ?? "none"}") :
            "No validated action";
        return new(1, "omarchyNativeWindowPlan", model.SelectedRunId, cursor, false,
        [
            new("explorer", "EGM | Explorer | OFFLINE", 720, 390, explorer),
            new("paper", "EGM | Paper | OFFLINE", 720, 390, paper),
            new("detail", "EGM | Detail | OFFLINE", 720, 390, $"{prefix}{identity}\n\n{action}"),
            new("liveDisabled", "EGM | Live unavailable | OFFLINE", 480, 220,
                $"{fixture}\n\nLive view unavailable. No orders or market data.")
        ]);
    }
}
