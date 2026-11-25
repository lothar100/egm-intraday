using System.Globalization;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record ArchivedPaperWindowPlan(int SchemaVersion, string Kind, string Status, string RecapSha256,
    bool ReadOnly, bool ControlsAvailable, bool LiveAvailable, NativeWindow[] InitialWindows);

internal static class ArchivedPaperWindows
{
    private const int RowLimit = 6;
    private const string Heading = "Saved paper session. Replay ended; this is not current state.";

    internal static ArchivedPaperWindowPlan Build(PaperRecap run, string digest)
    {
        string gates = string.Join("\n", run.QuoteGateCounts.Select(g => FormattableString.Invariant($"{g.Reason}: {g.Count}")));
        string explorer = Heading + string.Create(CultureInfo.InvariantCulture,
            $"\n\nMatched the expected archive digest. This view does not rerun the ledger or authenticate its sender.\n" +
            $"Recap SHA-256: {digest}\nLedger SHA-256: {run.LedgerSha256}\nQuote SHA-256: {run.QuoteSha256}\n" +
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
