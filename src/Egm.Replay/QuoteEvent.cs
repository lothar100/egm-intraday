namespace Egm.Replay;

internal enum QuoteKind { Snapshot, Update }
internal enum MarketStatus { Unknown, Open, Halted, Closed }

internal sealed record QuoteEvent(
    int SchemaVersion,
    string Source,
    string Instrument,
    long Sequence,
    QuoteKind Kind,
    DateTimeOffset EventAtUtc,
    DateTimeOffset ReceivedAtUtc,
    decimal Bid,
    decimal Ask,
    MarketStatus MarketStatus);

internal enum QuoteResult
{
    Ready,
    SnapshotRequired,
    SequenceGap,
    SequenceConflict,
    Duplicate,
    OutOfOrder,
    InvalidPrices,
    FutureQuote,
    StaleQuote,
    SourceTimeRegression,
    MarketStatusUnknown,
    MarketHalted,
    MarketClosed
}

internal sealed record QuoteAudit(
    int SchemaVersion,
    long Line,
    int MaxQuoteAgeMs,
    QuoteEvent Quote,
    QuoteResult Result)
{
    public bool EntryDataReady => Result == QuoteResult.Ready;
}
