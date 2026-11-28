namespace Egm.Replay;

// This is the entire policy interface. No session identity, source timestamp, scorer, or mutable state.
internal sealed record SelectorObservation(long ReceiptOffsetTicks, bool Ready, int? BidCents);

internal static class StrategySelector
{
    internal const long CutoffExclusiveTicks = 2 * TimeSpan.TicksPerSecond;
    internal const string Policy = "two-ready-bids-v1";
    // Exact policy contract, hashed as UTF-8 with no trailing newline (distinct from the execution protocol).
    internal const string Contract = "two-ready-bids-v1|receiptOffsetTicks<20000000|physical-order|"
        + "last-2-consecutive-ready-bidCents:rising=trailingBid,flat=fixedEntry,otherwise=noTrade";

    internal static string Choose(ReadOnlySpan<SelectorObservation> prefix)
    {
        if (prefix.Length < 2 || !prefix[^2].Ready || !prefix[^1].Ready) return "noTrade";
        int delta = prefix[^1].BidCents!.Value - prefix[^2].BidCents!.Value;
        return delta > 0 ? "trailingBid" : delta == 0 ? "fixedEntry" : "noTrade";
    }
}
