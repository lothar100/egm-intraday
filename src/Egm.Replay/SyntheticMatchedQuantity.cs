using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Paired fixture receipt quantities from a real local paper processor, not a liquidity model.
internal static class SyntheticMatchedQuantity
{
    private const string ManifestSha256 = "e45214da8c98e1cbdf477bcde5471dec3a83af744aeefe1c5b8fdb2aafd9582e";
    private const int Limit = 128 << 10;
    private const int QuoteAgeMs = 250;
    private static readonly string[] Branches = ["reference", "stress"];
    private sealed record Manifest(int SchemaVersion, string StrategyId, Scenario[] Scenarios);
    private sealed record Scenario(string Id, Session[] Sessions);
    private sealed record Session(string Id, Intent Intent, JsonElement[] Quotes);
    private sealed record Intent(string Id, string OrderId, int QuoteLine, int RequestedUnits);
    private sealed record Tape(int SchemaVersion, string ManifestSha256, StreamCase[] Streams);
    private sealed record StreamCase(string ScenarioId, string SessionId, string IntentId, string Branch,
        string Coverage, int? CapturedThroughQuoteLine, Receipt[] Receipts);
    private sealed record Receipt(string Id, string ScenarioId, string SessionId, string IntentId, string Branch,
        string OrderId, int QuoteLine, string Kind, int? Units);
    private sealed record NativeStep(string? ReceiptId, string Type, long QuoteLine, QuoteResult QuoteResult,
        int NativeFilledUnits, int NativeCanceledUnits, int NativeWorkingUnits, bool NativeCancelPending,
        int NativeHeldUnits, int? NativeFillUnits);
    private sealed record BranchProof(string Branch, string Coverage, int? CapturedThroughQuoteLine, string TerminalStatus,
        int RequestedUnits, int ObservedFilledUnits, int ConfirmedCanceledUnits, int NativeWorkingUnits,
        bool NativeCancelPending, int? FinalFilledUnits, int IgnoredIdenticalReceiptRetries, NativeStep[] NativeProof);
    private sealed record MatchedIntent(string SessionId, string IntentId, string OrderId, string QuoteTapeSha256,
        int IntentQuoteLine, int RequestedUnits, BranchProof Reference, BranchProof Stress, int? FinalFilledDelta);
    private sealed record BranchTotals(int IntentCount, int RequestedUnits, int ObservedFilledUnits, int ConfirmedCanceledUnits,
        int NativeWorkingUnits, int FinalizedIntentCount, int? CompleteFinalFilledUnits);
    private sealed record UnresolvedKey(string SessionId, string IntentId);
    private sealed record ScenarioResult(string Id, MatchedIntent[] Pairs, int MatchedIntentCount, int BothFinalizedCount,
        BranchTotals Reference, BranchTotals Stress, int? CompleteFinalFilledDelta, UnresolvedKey[] UnresolvedKeys);

    internal static void Write(string manifestPath, string receiptPath, Stream output)
    {
        byte[] bytes = PaperScenario.ReadBounded(manifestPath, "syntheticMatchedQuantityManifestLimit", Limit);
        if (Digest(bytes) != ManifestSha256)
            throw new InvalidDataException("Expected the exact shared authored intent and quote manifest.");
        byte[] captured = PaperScenario.ReadBounded(receiptPath, "syntheticMatchedQuantityReceiptLimit", Limit);
        var manifest = JsonSerializer.Deserialize<Manifest>(bytes, QuoteReplayReader.Json);
        var tape = JsonSerializer.Deserialize<Tape>(captured, QuoteReplayReader.Json);
        if (manifest is not { SchemaVersion: 1, StrategyId: "fixed-authored-buy-intents-v1", Scenarios.Length: >= 1 and <= 8 } ||
            tape is not { SchemaVersion: 1, ManifestSha256: ManifestSha256, Streams.Length: >= 2 and <= 64 })
            throw new InvalidDataException("Invalid paired fixture manifests or wrong common input pin.");
        var streams = new Dictionary<(string Scenario, string Session, string Intent, string Branch), StreamCase>();
        foreach (var row in tape.Streams)
        {
            if (row is null || !Tag(row.ScenarioId) || !Tag(row.SessionId) || !Tag(row.IntentId) ||
                !Branches.Contains(row.Branch, StringComparer.Ordinal) || row.Receipts.Length > 30 ||
                row.Coverage is not ("completeAuthoredReceiptWindow" or "receiptCoverageUnavailable") ||
                !streams.TryAdd((row.ScenarioId, row.SessionId, row.IntentId, row.Branch), row))
                throw new InvalidDataException("Invalid or duplicate scoped stream.");
        }

        var caseIds = new HashSet<string>(StringComparer.Ordinal);
        var globalReceipts = new Dictionary<string, Receipt>(StringComparer.Ordinal);
        var results = manifest.Scenarios.Select(s =>
        {
            if (s is null || !Tag(s.Id) || !caseIds.Add(s.Id) || s.Sessions.Length is < 1 or > 16)
                throw new InvalidDataException("Invalid shared scenario.");
            var sessionIds = new HashSet<string>(StringComparer.Ordinal);
            var pairs = s.Sessions.Select(session =>
            {
                if (session is null || !Tag(session.Id) || !sessionIds.Add(session.Id) ||
                    session.Intent is not { QuoteLine: >= 1, RequestedUnits: >= 1 and <= 20 } i ||
                    !Tag(i.Id) || !Tag(i.OrderId) || session.Quotes.Length is < 2 or > 32)
                    throw new InvalidDataException("Invalid shared session or frozen intent.");
                var quoteLines = session.Quotes.Select(q => q.GetRawText()).ToArray();
                var audits = new QuoteReplayReader(QuoteAgeMs).Read(quoteLines).ToArray();
                if (i.QuoteLine >= audits.Length)
                    throw new InvalidDataException("Intent must bind a quote before the common receipt window ends.");
                var evaluated = Branches.Select(b =>
                {
                    var key = (s.Id, session.Id, i.Id, b);
                    if (!streams.Remove(key, out var stream))
                        throw new InvalidDataException("Both arms must explicitly preserve every common session and intent.");
                    return Fold(s.Id, session, audits, stream, globalReceipts);
                }).ToArray();
                return new MatchedIntent(session.Id, i.Id, i.OrderId, Digest(JsonSerializer.SerializeToUtf8Bytes(audits.Select(a => a.Quote),
                    QuoteReplayReader.Json)), i.QuoteLine, i.RequestedUnits, evaluated[0], evaluated[1],
                    evaluated[1].FinalFilledUnits - evaluated[0].FinalFilledUnits);
            }).ToArray();
            var l = Summarize(pairs.Select(p => p.Reference));
            var r = Summarize(pairs.Select(p => p.Stress));
            var unresolved = pairs.Where(p => p.FinalFilledDelta is null).Select(p => new UnresolvedKey(p.SessionId, p.IntentId)).ToArray();
            return new ScenarioResult(s.Id, pairs, pairs.Length, pairs.Length - unresolved.Length, l, r,
                r.CompleteFinalFilledUnits - l.CompleteFinalFilledUnits, unresolved);
        }).ToArray();
        if (streams.Count != 0) throw new InvalidDataException("Receipt tape includes an orphan stream outside the common cohort.");

        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticMatchedQuantity", syntheticOnly = true,
            manifest.StrategyId, sharedManifestSha256 = ManifestSha256, suppliedReceiptTapeSha256 = Digest(captured),
            pairingKey = "scenario/session/intent", executionBasis = "existingNativePaperApply",
            allocationOrCapacityAuthorized = false, liquidityEstimated = false, profitLossComputed = false,
            liveExecutionObserved = false, externalCallsMade = 0, scenarios = results
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static BranchProof Fold(string scenario, Session session, QuoteAudit[] audits, StreamCase stream,
        Dictionary<string, Receipt> global)
    {
        var i = session.Intent;
        bool complete = stream.Coverage == "completeAuthoredReceiptWindow";
        if (complete ? stream.CapturedThroughQuoteLine != audits.Length : stream.CapturedThroughQuoteLine is not null)
            throw new InvalidDataException("Complete coverage must bind the common terminal quote; unavailable may not assert a cut.");
        var ledger = new TraceLedger();
        var native = new PaperOrderProcessor(ledger);
        var results = new List<NativeStep>
        {
            Apply(native, ledger, 1, new(i.QuoteLine, "submit", "fixture-common-submit", i.OrderId, "buy", i.RequestedUnits),
                audits[i.QuoteLine - 1], null)
        };
        int priorLine = i.QuoteLine;
        int retries = 0;
        foreach (var r in stream.Receipts)
        {
            if (r is null || !Tag(r.Id) || r.ScenarioId != scenario || r.SessionId != session.Id || r.IntentId != i.Id ||
                r.Branch != stream.Branch || r.OrderId != i.OrderId || r.Id == "fixture-common-submit" ||
                r.QuoteLine <= i.QuoteLine || r.QuoteLine > audits.Length ||
                !(r.Kind switch { "fill" or "confirmCancel" => r.Units is > 0, "requestCancel" => r.Units is null, _ => false }))
                throw new InvalidDataException("Invalid or foreign authored lifecycle receipt.");
            if (global.TryGetValue(r.Id, out var original))
            {
                if (r != original) throw new InvalidDataException("Changed reuse of a scoped receipt.");
                retries++;
                continue;
            }
            global.Add(r.Id, r);
            if (r.QuoteLine <= priorLine)
                throw new InvalidDataException("Distinct lifecycle receipts must use strictly later native tape anchors.");
            priorLine = r.QuoteLine;
            if (r.Kind == "confirmCancel" &&
                (ledger.Order is not { CancelPending: true } previous || previous.Outstanding != r.Units))
                throw new InvalidDataException("Confirmed cancel requires a pending original and exactly the known remaining units.");
            var action = new PaperAction(r.QuoteLine, r.Kind, r.Id, i.OrderId, null, r.Kind == "fill" ? r.Units : null);
            results.Add(Apply(native, ledger, results.Count + 1, action, audits[r.QuoteLine - 1], r.Id));
        }
        var end = ledger.Order ?? throw new InvalidDataException("Missing native terminal accounting.");
        int? final = complete && end.Outstanding == 0 ? end.Filled : null;
        string terminal = !complete ? "receiptCoverageUnavailable" : end.Outstanding > 0
            ? end.CancelPending ? "cancelPendingNotTerminal" : "terminalReceiptNotObserved"
            : end.Filled == i.RequestedUnits ? "fullyFilled" : end.Filled > 0 ? "confirmedCancelRemainder" : "confirmedCancelZeroFill";
        return new(stream.Branch, stream.Coverage, stream.CapturedThroughQuoteLine, terminal, i.RequestedUnits, end.Filled,
            end.Canceled, end.Outstanding, end.CancelPending, final, retries, results.ToArray());
    }

    private static NativeStep Apply(PaperOrderProcessor paper, TraceLedger ledger, int index, PaperAction action,
        QuoteAudit audit, string? receipt)
    {
        ledger.Reset();
        var actual = paper.Apply(action, index, audit);
        if (actual.Outcome != "accepted" || ledger.Order is not { } o || ledger.Index != index ||
            o.OrderId != action.OrderId || actual.Filled != (ledger.Fill is not null) ||
            actual.HeldAfter != o.Filled || actual.ReservedBuyAfter != o.Outstanding ||
            (long)o.Filled + o.Canceled + o.Outstanding != o.Original)
            throw new InvalidDataException($"Native paper evidence contradicts an authored action: {actual.Reason ?? "callbackMismatch"}.");
        return new(receipt, action.Type, audit.Line, audit.Result, o.Filled, o.Canceled, o.Outstanding,
            o.CancelPending, actual.HeldAfter, ledger.Fill?.Units);
    }

    private sealed class TraceLedger() : PaperLedger(TextWriter.Null)
    {
        internal int? Index { get; private set; }
        internal PaperOrder? Order { get; private set; }
        internal PaperFill? Fill { get; private set; }
        internal void Reset() { Index = null; Order = null; Fill = null; }

        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            if (Index is not null) throw new InvalidDataException("Unexpected duplicate native callback.");
            Index = index;
            Order = order;
            Fill = fill;
        }
    }

    private static BranchTotals Summarize(IEnumerable<BranchProof> values)
    {
        var a = values.ToArray();
        int terminal = a.Count(r => r.FinalFilledUnits.HasValue);
        return new(a.Length, a.Sum(r => r.RequestedUnits), a.Sum(r => r.ObservedFilledUnits),
            a.Sum(r => r.ConfirmedCanceledUnits), a.Sum(r => r.NativeWorkingUnits), terminal,
            terminal == a.Length ? a.Sum(r => r.FinalFilledUnits!.Value) : null);
    }

    private static bool Tag(string? value) => value is { Length: >= 1 and <= 48 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');
    private static string Digest(byte[] raw) => Convert.ToHexStringLower(SHA256.HashData(raw));
}
