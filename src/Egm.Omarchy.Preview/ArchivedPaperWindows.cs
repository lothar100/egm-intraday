using System.Globalization;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record ArchivedPaperWindowPlan(int SchemaVersion, string Kind, string Status, string RecapSha256,
    bool ReadOnly, bool ControlsAvailable, bool LiveAvailable, NativeWindow[] InitialWindows);

internal sealed record ArchivedPaperLifecycleWindowPlan(int SchemaVersion, string Kind, string Status,
    string ArchiveManifestSha256, string FixtureCase, bool ReadOnly, bool ControlsAvailable, bool LiveAvailable,
    NativeWindow[] InitialWindows);

internal sealed record ArchivedPaperComparisonWindowPlan(int SchemaVersion, string Kind, string Status,
    string BaselineManifestSha256, string CandidateManifestSha256, bool ReadOnly, bool ControlsAvailable,
    bool LiveAvailable, bool PerformanceComparisonAvailable, NativeWindow[] InitialWindows);

internal static class ArchivedPaperWindows
{
    private const int RowLimit = 6;
    private const string Heading = "Saved paper session. Replay ended; this is not current state.";

    internal static ArchivedPaperLifecycleWindowPlan Build(VerifiedPaperArchive archive)
    {
        var specs = Build(archive.Recap, archive.RecapSha256, archive.ManifestSha256).InitialWindows;
        var timeline = archive.Timeline;
        string entries = timeline.Length == 0 ? "None recorded." : string.Join("\n\n", timeline.Select(Row));
        var detail = specs[2] with
        {
            Title = "EGM | Saved Paper | Order Lifecycle",
            Body = Heading + FormattableString.Invariant($"\n\nOrdered scripted actions ({timeline.Length}):\n\n{entries}"),
            Scrollable = true
        };
        return new(1, "omarchyArchivedPaperLifecycleWindowPlan", "endedNotCurrent", archive.ManifestSha256,
            archive.FixtureCase, true, false, false, [specs[0], specs[1], detail, specs[3]]);
    }

    internal static ArchivedPaperComparisonWindowPlan Build(VerifiedPaperComparison pair)
    {
        const string heading = "Saved synthetic paper comparison. Both replays ended; this is not current state.";
        var (baseline, candidate, sharedAnchors, combinedAnchors, common, leftNext, rightNext) = pair;
        var input = baseline.Recap;
        string provenance = heading + string.Create(CultureInfo.InvariantCulture,
            $"\n\nBaseline manifest SHA-256: {baseline.ManifestSha256}\nCandidate manifest SHA-256: {candidate.ManifestSha256}\n" +
            $"Shared quote SHA-256: {input.QuoteSha256}\nRecorded quotes: {input.QuoteCount}; max age {input.MaxQuoteAgeMs} ms.\n" +
            $"Quote lines with recorded action evidence: {sharedAnchors} in both, {combinedAnchors} across either.\n\n" +
            $"Saved artifacts and recorded gate evidence were checked. This does not rerun quote decisions, attest a build or authenticate the sender.");
        string cash = heading + "\n\n" + Side("Baseline", baseline) + "\n\n" + Side("Candidate", candidate) +
            "\n\nBooked cash movement is not profit or loss. No valuation or ranking is available.";
        string detail = heading + FormattableString.Invariant($"\n\nMatching recorded action prefix: {common}.\n\n") +
            (leftNext is null && rightNext is null ? "No different recorded action." :
                FormattableString.Invariant($"First different recorded action: {common + 1}.\n\n") +
                "Baseline:\n" + (leftNext is null ? "No action recorded at this ordinal." : Row(leftNext)) +
                "\n\nCandidate:\n" + (rightNext is null ? "No action recorded at this ordinal." : Row(rightNext)));
        return new(1, "omarchyArchivedPaperComparisonWindowPlan", "endedNotCurrent", baseline.ManifestSha256,
            candidate.ManifestSha256, true, false, false, false,
        [
            new("explorer", "EGM | Paper Comparison | Provenance", 820, 570, provenance, Scrollable: true),
            new("paper", "EGM | Paper Comparison | Cash and Exposure", 740, 530, cash, Scrollable: true),
            new("detail", "EGM | Paper Comparison | First Difference", 840, 600, detail,
                Scrollable: true, MenuLabel: "First difference"),
            new("liveDisabled", "EGM | Live unavailable | OFFLINE", 480, 220,
                heading + "\n\nLive view unavailable. No orders or market data.")
        ]);
    }

    private static string Side(string label, VerifiedPaperArchive archive)
    {
        var run = archive.Recap;
        string state = run.PositionUnits == 0 && run.WorkingOrder is null
            ? "Flat in the recorded replay." : "Unresolved exposure at replay end.";
        string working = run.WorkingOrder is { } w
            ? FormattableString.Invariant(
                $"Working {w.Side} {w.OrderId}: {w.OutstandingUnits} outstanding, cancellation {(w.CancelPending ? "pending" : "not pending")}.")
            : "No working order at replay end.";
        return FormattableString.Invariant(
            $"{label} ({archive.FixtureCase} fixture): {state}\nHeld units: {run.PositionUnits}\n{working}\nBooked simulated cash movement: {run.BookedCash.NetCashMovement}");
    }

    private static string Row(ArchivedOrderAction row)
    {
        string action = row.ActionType switch
        {
            "submit" => "Submit", "fill" => "Fill",
            "requestCancel" => "Request cancellation", "confirmCancel" => "Confirm cancellation",
            _ => throw new InvalidOperationException("Unexpected archived action type.")
        };
        string input = row.RequestedUnits is int units
            ? FormattableString.Invariant($"; requested {units} units{(row.RequestedSide is { } side ? $" ({side})" : "")}") : "";
        string reason = row.Reason is { } code ? $" ({code})" : "";
        string original = row.OriginalActionIndex is int i ? FormattableString.Invariant($"; repeats action {i}") : "";
        string fill = row.SimulatedFill is { } f
            ? FormattableString.Invariant($"Simulated fill: {f.Side} {f.Units} at {f.Price}; fill {f.Id}.")
            : "No simulated fill.";
        string order = row.OrderAfter is { } o ? string.Create(CultureInfo.InvariantCulture,
            $"Target order after action: {o.Side} {o.OrderId}, {o.Lifecycle}; {o.Outstanding} outstanding, " +
            $"{o.Filled} filled, {o.Canceled} canceled; cancellation {(o.CancelPending ? "pending" : "not pending")}.")
            : "No recorded state for the target order after this action.";
        return string.Create(CultureInfo.InvariantCulture,
            $"Action {row.ActionIndex}, quote {row.QuoteLine}: {action}; target order {row.OrderId}; action ID {row.Id}{input}\n" +
            $"Action outcome: {row.Outcome}{reason}{original}. Quote gate: {row.QuoteGate}.\n{fill}\n{order}\n" +
            $"Held units after action: {row.HeldUnitsAfter}.");
    }

    internal static ArchivedPaperWindowPlan Build(PaperRecap run, string digest, string? manifestSha256 = null)
    {
        string gates = string.Join("\n", run.QuoteGateCounts.Select(g => FormattableString.Invariant($"{g.Reason}: {g.Count}")));
        string check = manifestSha256 is null ? "Matched the expected archive digest." :
            "Matched the expected manifest digest and all three member digests.";
        string manifest = manifestSha256 is null ? "" : $"Manifest SHA-256: {manifestSha256}\n";
        string explorer = Heading + string.Create(CultureInfo.InvariantCulture,
            $"\n\n{check} This view does not rerun the ledger or authenticate its sender.\n" +
            $"{manifest}Recap SHA-256: {digest}\nLedger SHA-256: {run.LedgerSha256}\nQuote SHA-256: {run.QuoteSha256}\n" +
            $"Reproduction scenario SHA-256: {run.ReproductionScenarioSha256}\n" +
            $"\nQuote gate verdicts ({run.QuoteCount} recorded quotes; max age {run.MaxQuoteAgeMs} ms):\n{gates}");
        string exposure = run.PositionUnits == 0 && run.WorkingOrder is null
            ? "Flat in the recorded replay."
            : "Unresolved exposure at replay end.";
        string working = run.WorkingOrder is { } w
            ? FormattableString.Invariant(
                $"Working {w.Side} {w.OrderId}: {w.OutstandingUnits} outstanding, cancellation {(w.CancelPending ? "pending" : "not pending")}.")
            : "No working order at replay end.";
        string paper = Heading + string.Create(CultureInfo.InvariantCulture,
            $"\n\n{exposure}\nHeld units at replay end: {run.PositionUnits}\n{working}\n\n" +
            $"Booked simulated cash movement: {run.BookedCash.NetCashMovement}\n" +
            $"Gross buy cost: {run.BookedCash.GrossBuyCost}\nGross sell proceeds: {run.BookedCash.GrossSellProceeds}\n" +
            $"\nCash movement is not profit or loss. No mark, starting balance or P&L is supplied.");

        string fills = Rows(run.Fills, f =>
            FormattableString.Invariant($"Action {f.ActionIndex}, quote {f.QuoteLine}: {f.Side} {f.Units} at {f.Price}, order {f.OrderId}, fill {f.Id}"));
        string rejects = Rows(run.Rejections, r =>
            FormattableString.Invariant($"Action {r.ActionIndex}, quote {r.QuoteLine}: {r.ActionType}; {r.Reason}; quote {r.QuoteResult}"));
        string detail = Heading + FormattableString.Invariant(
            $"\n\nSimulated fills ({run.Fills.Length}):\n{fills}\n\nRejected scripted actions ({run.Rejections.Length}):\n{rejects}");
        return new(1, "omarchyArchivedPaperWindowPlan", "endedNotCurrent", digest, true, false, false,
        [
            new("explorer", "EGM | Saved Paper | Provenance", 820, 650, explorer),
            new("paper", "EGM | Saved Paper | Cash and Exposure", 720, 450, paper),
            new("detail", "EGM | Saved Paper | Details", 820, 600, detail),
            new("liveDisabled", "EGM | Live unavailable | OFFLINE", 480, 220,
                Heading + "\n\nLive view unavailable. No orders or market data.")
        ]);
    }

    private static string Rows<T>(T[] rows, Func<T, string> format)
    {
        if (rows.Length == 0) return "None recorded.";
        string result = string.Join("\n", rows.Take(RowLimit).Select(format));
        return rows.Length <= RowLimit ? result : result + string.Create(CultureInfo.InvariantCulture,
            $"\nShowing the first {RowLimit} rows; {rows.Length - RowLimit} more in the full headless recap.");
    }
}
