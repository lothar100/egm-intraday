using System.Text.Json;

namespace Egm.Replay;

// Read-only fixture evidence: authority belongs to neither this report nor the quote gate.
internal static class SyntheticTradingStatusReview
{
    private const int ByteLimit = 128 << 10;
    private const long MaxTick = 1_000_000_000;
    private static readonly DateTimeOffset Origin = new(2026, 1, 5, 14, 30, 0, TimeSpan.Zero);

    private sealed record Input(int SchemaVersion, FixturePolicy FixturePolicy, Case[] Cases);
    private sealed record FixturePolicy(int MaxStatusAgeTicks, int MaxQuoteAgeTicks);
    private sealed record Case(string Id, string Instrument, string Venue, string AuthorityScope,
        string StatusClockBasis, string QuoteClockBasis, Query[] Queries, Observation[] Observations);
    private sealed record Query(string Id, long AsOfTick);
    private sealed record Observation(string ReceiptId, int PhysicalOrdinal, long ObserverReceivedTick,
        Status? Status, AuthoredQuote? Quote);
    private sealed record Status(string Source, string Instrument, string? Venue, string Scope, string Kind,
        int SourceEpoch, int SourceSequence, long SourceTick, string Phase);
    private sealed record AuthoredQuote(string Source, string Instrument, string Venue, long SourceSequence,
        long SourceTick, QuoteKind Kind, decimal Bid, decimal Ask, MarketStatus MarketStatus);
    private sealed record StatusFault(string Reason, string ReceiptId, long ObserverReceivedTick);
    private sealed record QuoteEvidence(Observation Observation, QuoteResult? GateResult, string? BarrierRejection);
    private sealed record Decision(string QueryId, long AsOfTick, string ContextStatus, string EntryEffect,
        Observation? HistoricalLastAcceptedStatus, StatusFault? StatusFault, int QuoteEpoch, long? QuoteBarrierTick,
        QuoteEvidence? LastDescriptiveQuote, QuoteEvidence? LastEpochQuote,
        bool AuditReviewSuppressed, bool ReducingEvidenceReviewSuppressed, bool EntriesAuthorized);
    private sealed record CaseResult(string Id, string Instrument, string Venue, string AuthorityScope,
        string StatusClockBasis, string QuoteClockBasis, Decision[] Decisions);

    internal static void Write(string path, Stream output)
    {
        var bytes = PaperScenario.ReadBounded(path, "tradingStatusFixtureByteLimit", ByteLimit);
        var input = JsonSerializer.Deserialize<Input>(bytes, QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 16, FixturePolicy:
            { MaxStatusAgeTicks: >= 1 and <= 10000, MaxQuoteAgeTicks: >= 1 and <= 10000 } })
            throw new InvalidDataException("Expected bounded authored trading-status fixture and fixture-only ages.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var cases = input.Cases.Select(c =>
        {
            if (c is null || !Tag(c.Id) || !ids.Add(c.Id) || !Tag(c.Instrument) || !Tag(c.Venue) ||
                c.AuthorityScope is not ("venue" or "security") ||
                !Clock(c.StatusClockBasis) || !Clock(c.QuoteClockBasis) ||
                c.Queries.Length is < 1 or > 40 || c.Observations.Length > 160)
                throw new InvalidDataException("Invalid or duplicate trading-status case.");
            ValidateTape(c.Observations); // All structural input is checked; evidence remains prefix-only.
            var queries = new HashSet<string>(StringComparer.Ordinal);
            var decisions = c.Queries.Select(q =>
            {
                if (q is null || !Tag(q.Id) || !queries.Add(q.Id) || !Tick(q.AsOfTick))
                    throw new InvalidDataException("Invalid or duplicate trading-status cutoff.");
                var replay = new HistoricalReplay(c, input.FixturePolicy);
                foreach (var e in c.Observations)
                {
                    if (e.ObserverReceivedTick > q.AsOfTick) break;
                    replay.Observe(e);
                }
                return replay.Evaluate(q);
            }).ToArray();
            return new CaseResult(c.Id, c.Instrument, c.Venue, c.AuthorityScope, c.StatusClockBasis, c.QuoteClockBasis, decisions);
        }).ToArray();

        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticTradingStatusReview", syntheticOnly = true,
            timeUnit = "fixture100nsTick", historicalCutoff = "inclusiveObserverReceipt", thresholdScope = "authoredFixtureOnly",
            fixtureStatusSource = "fixture-status", fixtureQuoteSource = "fixture-quote",
            actualVenueStatusVerified = false, providerCallsMade = 0, executionActionsGenerated = false, tradingAuthority = false,
            input.FixturePolicy, cases
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static void ValidateTape(Observation[] tape)
    {
        var receipts = new Dictionary<string, Observation>(StringComparer.Ordinal);
        long lastReceipt = 0;
        for (int i = 0; i < tape.Length; i++)
        {
            var e = tape[i];
            if (e is null || !Tag(e.ReceiptId) || e.PhysicalOrdinal != i + 1 ||
                !Tick(e.ObserverReceivedTick) || e.ObserverReceivedTick < lastReceipt ||
                (e.Status is null) == (e.Quote is null))
                throw new InvalidDataException("Invalid physical trading-status tape or observer receipt order.");
            lastReceipt = e.ObserverReceivedTick;
            if (e.Status is { } s && (!Tag(s.Source) || !Tag(s.Instrument) ||
                (s.Scope != "venue" || !Tag(s.Venue)) && (s.Scope != "security" || s.Venue is not null) ||
                s.Kind is not ("snapshot" or "delta") || s.SourceEpoch is < 1 or > 10000 ||
                s.SourceSequence is < 1 or > 100000 || !Tick(s.SourceTick) ||
                s.Phase is not ("halted" or "paused" or "displayOnly" or "tradingResumed" or "unknown" or "closed")))
                throw new InvalidDataException("Invalid synthetic status observation or scope.");
            if (e.Quote is { } q && (!Tag(q.Source) || !Tag(q.Instrument) || !Tag(q.Venue) ||
                q.SourceSequence is < 1 or > 100000 || !Tick(q.SourceTick) ||
                q.Bid is < -1_000_000m or > 1_000_000m || q.Ask is < -1_000_000m or > 1_000_000m))
                throw new InvalidDataException("Invalid synthetic quote observation.");
            if (receipts.TryGetValue(e.ReceiptId, out var first) &&
                (e.Status != first.Status || e.Quote != first.Quote))
                throw new InvalidDataException("Changed reuse of a captured trading-status receipt ID.");
            receipts.TryAdd(e.ReceiptId, e);
        }
    }

    private sealed class HistoricalReplay(Case scenario, FixturePolicy policy)
    {
        private readonly HashSet<string> receipts = new(StringComparer.Ordinal);
        private readonly HashSet<(int Epoch, int Sequence)> statusCursors = [];
        private readonly HashSet<Status> statusFacts = [];
        private readonly HashSet<long> quoteCursors = [];
        private readonly HashSet<AuthoredQuote> quoteFacts = [];
        private long quoteHighWater;
        private readonly QuoteGate descriptiveGate = new(TimeSpan.FromTicks(policy.MaxQuoteAgeTicks));
        private QuoteGate? epochGate;
        private (int Epoch, int Sequence) highWater;
        private Observation? lastStatus;
        private StatusFault? fault;
        private int quoteEpoch;
        private long? quoteBarrier;
        private QuoteEvidence? lastDescriptiveQuote;
        private QuoteEvidence? lastEpochQuote;
        private long? lastEpochReadySourceTick;
        private bool StatusComparable => scenario.StatusClockBasis == "observerAlignedFixtureTicks";
        private bool QuoteComparable => scenario.QuoteClockBasis == "observerAlignedFixtureTicks";

        internal void Observe(Observation e)
        {
            if (!receipts.Add(e.ReceiptId)) return; // Original arrival is immutable, even for late retries.
            if (e.Status is { } status)
            {
                if (status.Source == "fixture-status" && status.Instrument == scenario.Instrument &&
                    status.Scope == scenario.AuthorityScope &&
                    (status.Scope == "security" || status.Venue == scenario.Venue) && StatusComparable)
                    ObserveStatus(e, status);
            }
            else if (e.Quote is { } quote && quote.Source == "fixture-quote" &&
                quote.Instrument == scenario.Instrument && quote.Venue == scenario.Venue && QuoteComparable)
            {
                ObserveQuote(e, quote);
            }
        }

        private void ObserveStatus(Observation e, Status status)
        {
            (int Epoch, int Sequence) cursor = (status.SourceEpoch, status.SourceSequence);
            if (!statusFacts.Add(status)) return; // A repeated fact never gains a new first-observation time.
            if (!statusCursors.Add(cursor))
            {
                Lock(e, "statusSequenceConflict");
                return;
            }
            bool advances = cursor.CompareTo(highWater) > 0;
            if (advances) highWater = cursor;
            if (!advances)
            {
                Lock(e, "statusCursorRegression");
                return;
            }

            if (status.SourceTick > e.ObserverReceivedTick)
            {
                Lock(e, "statusSourceAfterReceipt");
                return;
            }
            if (e.ObserverReceivedTick - status.SourceTick > policy.MaxStatusAgeTicks)
            {
                Lock(e, "staleStatusOnReceipt");
                return;
            }

            var previous = lastStatus?.Status;
            if (previous is not null && status.SourceTick <= previous.SourceTick)
            {
                Lock(e, "statusSourceNotIncreasing");
                return;
            }

            if (status.Kind == "delta")
            {
                if (fault is not null) return; // Never apply buffered deltas to heal or precede a snapshot.
                if (previous is null)
                {
                    Lock(e, "statusSnapshotRequired");
                    return;
                }
                if (status.SourceEpoch != previous.SourceEpoch || status.SourceSequence != previous.SourceSequence + 1)
                {
                    Lock(e, "statusSequenceGap");
                    return;
                }
                if (e.ObserverReceivedTick - previous.SourceTick > policy.MaxStatusAgeTicks)
                {
                    Lock(e, "statusExpiredBeforeDelta");
                    return;
                }
            }

            fault = null;
            lastStatus = e;
            if (status.Phase != "tradingResumed") ForgetEpoch();
            else if (status.Kind == "snapshot" || previous?.Phase != "tradingResumed")
            {
                quoteEpoch++;
                quoteBarrier = e.ObserverReceivedTick;
                epochGate = new(TimeSpan.FromTicks(policy.MaxQuoteAgeTicks));
                lastEpochQuote = null;
                lastEpochReadySourceTick = null;
            }
        }

        private void Lock(Observation e, string reason)
        {
            fault ??= new(reason, e.ReceiptId, e.ObserverReceivedTick);
            ForgetEpoch();
        }

        private void ForgetEpoch()
        {
            quoteBarrier = null;
            epochGate = null;
            lastEpochQuote = null;
            lastEpochReadySourceTick = null;
        }

        private void ObserveQuote(Observation e, AuthoredQuote q)
        {
            if (!quoteFacts.Add(q)) return; // Cursor aliases are inert even after quote epoch changes.
            bool known = !quoteCursors.Add(q.SourceSequence);
            bool regression = q.SourceSequence < quoteHighWater;
            quoteHighWater = Math.Max(quoteHighWater, q.SourceSequence);
            var typed = new QuoteEvent(1, q.Source, q.Instrument, q.SourceSequence, q.Kind,
                Origin.AddTicks(q.SourceTick), Origin.AddTicks(e.ObserverReceivedTick), q.Bid, q.Ask, q.MarketStatus);
            lastDescriptiveQuote = new(e, descriptiveGate.Observe(typed), null);
            if (epochGate is null || quoteBarrier is not { } barrier) return;
            string? rejection = known ? "quoteCursorConflict" : regression ? "quoteCursorRegression" :
                e.ObserverReceivedTick <= barrier || q.SourceTick <= barrier ? "notStrictlyAfterStatusBarrier" :
                lastEpochReadySourceTick is { } prior && q.SourceTick <= prior ? "epochQuoteSourceNotIncreasing" : null;
            if (rejection is not null)
            {
                lastEpochQuote = new(e, null, rejection);
                // Do not bridge a non-eligible observation with cached proof from this epoch.
                epochGate = new(TimeSpan.FromTicks(policy.MaxQuoteAgeTicks));
                return;
            }
            QuoteResult result = epochGate.Observe(typed);
            if (result == QuoteResult.Duplicate) return; // No new evidence or freshness for an epoch duplicate.
            lastEpochQuote = new(e, result, null);
            if (result == QuoteResult.Ready) lastEpochReadySourceTick = q.SourceTick;
            else epochGate = new(TimeSpan.FromTicks(policy.MaxQuoteAgeTicks)); // Require a fresh snapshot after loss.
        }

        internal Decision Evaluate(Query query)
        {
            var status = lastStatus?.Status;
            string context;
            if (!StatusComparable) context = "statusClockComparisonUnproven";
            else if (fault is not null) context = fault.Reason;
            else if (status is null) context = "statusNotObserved";
            else if (query.AsOfTick - status.SourceTick > policy.MaxStatusAgeTicks) context = "staleStatus";
            else if (status.Phase != "tradingResumed") context = status.Phase;
            else if (!QuoteComparable) context = "quoteClockComparisonUnproven";
            else if (lastEpochQuote is not { } latest) context = "postResumptionQuoteNotObserved";
            else if (latest.BarrierRejection is not null) context = latest.BarrierRejection;
            else if (latest.GateResult != QuoteResult.Ready) context = "postResumptionQuoteNotReady";
            else if (query.AsOfTick - latest.Observation.Quote!.SourceTick > policy.MaxQuoteAgeTicks) context = "stalePostResumptionQuote";
            else context = "resumedWithFreshQuoteInFixture";
            return new(query.Id, query.AsOfTick, context,
                context == "resumedWithFreshQuoteInFixture" ? "noVetoFromThisContextOnly" : "vetoNewRiskFromThisContext",
                lastStatus, fault, quoteEpoch, quoteBarrier, lastDescriptiveQuote, lastEpochQuote, false, false, false);
        }
    }

    private static bool Clock(string? value) => value is "observerAlignedFixtureTicks" or "comparisonUnproven";
    private static bool Tick(long value) => value is >= 0 and <= MaxTick;
    private static bool Tag(string? value) => value is { Length: >= 1 and <= 40 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
}
