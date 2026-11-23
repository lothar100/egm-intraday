namespace Egm.Replay;

internal sealed class QuoteGate(TimeSpan maxQuoteAge)
{
    private QuoteEvent? latest;
    private DateTimeOffset? latestReadyEventTime;
    private bool snapshotRequired = true;

    // This gate consumes a single source and instrument in recorded receive order.
    public QuoteResult Observe(QuoteEvent quote)
    {
        var previous = latest;
        if (previous is not null && quote.Sequence <= previous.Sequence)
        {
            if (quote.Sequence < previous.Sequence)
                return QuoteResult.OutOfOrder;

            // A retransmission can have a different local receive time.
            if (quote == previous with { ReceivedAtUtc = quote.ReceivedAtUtc })
                return QuoteResult.Duplicate;

            snapshotRequired = true;
            return QuoteResult.SequenceConflict;
        }

        latest = quote;
        if (quote.Kind == QuoteKind.Update)
        {
            if (previous is not null && quote.Sequence > previous.Sequence + 1)
            {
                snapshotRequired = true;
                return QuoteResult.SequenceGap;
            }

            if (snapshotRequired)
                return QuoteResult.SnapshotRequired;
        }

        var result = AssessQuote(quote);
        if (quote.Kind == QuoteKind.Snapshot)
            snapshotRequired = result != QuoteResult.Ready;

        if (result == QuoteResult.Ready)
            latestReadyEventTime = quote.EventAtUtc;

        return result;
    }

    private QuoteResult AssessQuote(QuoteEvent quote)
    {
        if (quote.MarketStatus != MarketStatus.Open)
        {
            return quote.MarketStatus switch
            {
                MarketStatus.Halted => QuoteResult.MarketHalted,
                MarketStatus.Closed => QuoteResult.MarketClosed,
                _ => QuoteResult.MarketStatusUnknown
            };
        }

        if (quote.Bid <= 0 || quote.Ask < quote.Bid)
            return QuoteResult.InvalidPrices;
        if (quote.EventAtUtc > quote.ReceivedAtUtc)
            return QuoteResult.FutureQuote;
        if (quote.ReceivedAtUtc - quote.EventAtUtc > maxQuoteAge)
            return QuoteResult.StaleQuote;
        if (latestReadyEventTime is { } accepted && quote.EventAtUtc < accepted)
            return QuoteResult.SourceTimeRegression;

        return QuoteResult.Ready;
    }
}
