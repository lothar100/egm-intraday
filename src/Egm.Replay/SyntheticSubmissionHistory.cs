using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Classifies authored observations. There is deliberately no sender, adapter or retry operation.
internal static class SyntheticSubmissionHistory
{
    private const string Scope = "PAPER-DEMO";
    private const string Instrument = "DEMO";
    private const string Protocol = "synthetic-submission-observation-v1";
    private const int MaxAge = 10;
    private const int MaxReceipts = 128;
    private sealed record Input(int SchemaVersion, Case[] Cases);
    private sealed record Case(string Id, Intent PreparedIntent, string IntentSha256, Receipt[] Receipts);
    private sealed record Intent(string Id, string CorrelationId, string AttemptId, string Account, string Instrument, string Side, int Units);
    private sealed record Claim(string OrderId, string IntentId, string CorrelationId, string AttemptId, string Account, string Instrument,
        string Side, int Units, string IntentSha256);
    private sealed record Receipt(string Id, int Sequence, int ReceiptTick, int Epoch, string Kind, string IntentSha256,
        int? SourceTick, bool? Complete, Claim[]? Candidates);
    private sealed record State(int AuthoredDispatchesObserved, int Epoch, bool TimeoutObserved,
        string Classification, string? HistoricalExactOrderId, string? FirstConflictReceiptId, bool SubmissionAllowed);
    private sealed record ResultRow(int PhysicalRow, Receipt Receipt, string Result, int? FirstPhysicalRow, State After);
    private sealed record Result(string Id, Intent PreparedIntent, string IntentSha256, List<ResultRow> History, State Terminal);

    internal static void Write(string path, Stream output)
    {
        var bytes = PaperScenario.ReadBounded(path, "submissionHistoryByteLimit", 128 << 10);
        var input = JsonSerializer.Deserialize<Input>(bytes, QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 32 })
            throw new InvalidDataException("Expected bounded synthetic submission history.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var cases = new List<Result>(input.Cases.Length);
        foreach (var c in input.Cases)
        {
            if (c is null || !Tag(c.Id) || !ids.Add(c.Id) || c.Receipts.Length > MaxReceipts)
                throw new InvalidDataException("Invalid synthetic submission case.");
            cases.Add(Fold(c));
        }
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticSubmissionEvidenceHistory", syntheticOnly = true, protocol = Protocol,
            maxEvidenceAgeTicks = MaxAge, fixtureSha256 = Hash(bytes), marketCallsMade = 0, ordersGenerated = false,
            authorityVerified = false, retryAllowed = false, submissionAllowed = false, actualAccountStateVerified = false, cases
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static Result Fold(Case c)
    {
        var intent = c.PreparedIntent;
        if (intent is null || !Tag(intent.Id) || !Tag(intent.CorrelationId) || !Tag(intent.AttemptId) ||
            intent.Account != Scope || intent.Instrument != Instrument || intent.Side != "buy" ||
            intent.Units is < 1 or > 1000 || c.IntentSha256 != Fingerprint(intent))
            throw new InvalidDataException("Invalid sealed synthetic intent identity.");

        int lastReceipt = 0, epoch = 0;
        int? dispatchTick = null, latestRestart = null;
        bool timedOut = false, recordedNegative = false;
        string? found = null, disputed = null;
        var seen = new Dictionary<string,(string Sha,int First)>(StringComparer.Ordinal);
        var credibleOrderIds = new HashSet<string>(StringComparer.Ordinal);
        var rows = new List<ResultRow>(c.Receipts.Length);
        State Current()
        {
            string label = disputed is not null ? "conflictingEvidenceHold" : found is not null ? "recordedPresent"
                : recordedNegative ? "recordedNegativeFixtureEvidence" : dispatchTick.HasValue ? "unknownHold" : "preparedOnly";
            return new(dispatchTick.HasValue ? 1 : 0,epoch,timedOut,label,found,disputed,false);
        }
        string Conflict(Receipt e, string reason)
        {
            disputed ??= e.Id;
            return reason;
        }

        foreach (var (e,index) in c.Receipts.Select((e,i) => (e,i+1)))
        {
            Validate(e);
            var sha = Fingerprint(e);
            if (seen.TryGetValue(e.Id,out var old))
            {
                var outcome = old.Sha == sha ? "identicalReceiptRetry" : Conflict(e,"conflictingReceiptReuse");
                rows.Add(new(index,e,outcome,old.First,Current()));
                continue;
            }
            if (e.Sequence != seen.Count+1 || e.ReceiptTick < lastReceipt ||
                e.Epoch != (e.Kind == "restartObserved" ? epoch+1 : epoch))
                throw new InvalidDataException("Invalid authored receipt sequence, tick or epoch.");
            lastReceipt = e.ReceiptTick;
            string result;
            if (e.Kind is "dispatchObserved" or "timeoutObserved" or "restartObserved")
            {
                if (e.IntentSha256 != c.IntentSha256)
                    throw new InvalidDataException("An authored lifecycle observation must bind the sealed intent.");
                if (e.Kind == "dispatchObserved")
                {
                    if (dispatchTick is not null)
                        throw new InvalidDataException("This classifier accepts only one original authored dispatch.");
                    dispatchTick = e.ReceiptTick;
                    result = "originalAuthoredDispatchRecorded";
                }
                else
                {
                    if (dispatchTick is null)
                        throw new InvalidDataException("An authored timeout or restart requires an already observed dispatch.");
                    if (e.Kind == "restartObserved")
                    {
                        epoch = e.Epoch;
                        latestRestart = e.ReceiptTick;
                        result = "restartBoundaryObserved";
                    }
                    else
                    {
                        timedOut = true;
                        result = "timeoutDoesNotDetermineAcceptance";
                    }
                }
            }
            else
            {
                if (dispatchTick is null || e.IntentSha256 != c.IntentSha256)
                    result = "unboundObservation";
                else if (e.SourceTick < dispatchTick || e.ReceiptTick - e.SourceTick > MaxAge)
                    result = "staleOrPreDispatchObservation";
                else if (e.Kind == "lookupObserved" && (latestRestart is null || e.SourceTick <= latestRestart))
                    result = "unprovenPostRestartLookup";
                else if (e.Kind == "negativeAcknowledgmentObserved")
                {
                    if (credibleOrderIds.Count != 0) result = Conflict(e,"negativeConflictsWithObservedCandidate");
                    else { recordedNegative = true; result = "authoredNegativeDoesNotAuthorizeRetry"; }
                }
                else
                {
                    var candidates = e.Candidates!.Distinct().ToArray();
                    foreach (var exact in candidates.Where(x => Matches(x,intent,c.IntentSha256)))
                        credibleOrderIds.Add(exact.OrderId);
                    if (candidates.Any(x => !Matches(x,intent,c.IntentSha256)) || credibleOrderIds.Count > 1)
                        result = Conflict(e,"contradictoryOrAmbiguousCandidates");
                    else if (recordedNegative && candidates.Length != 0)
                        result = Conflict(e,"candidateConflictsWithRecordedNegative");
                    else if (e.Complete != true) result = "incompleteLookupDoesNotDetermineAcceptance";
                    else if (candidates.Length == 0) result = "notFoundDoesNotDetermineAcceptance";
                    else if (disputed is not null) result = "laterMatchCannotRemoveConflict";
                    else
                    {
                        found = candidates[0].OrderId;
                        result = "exactOrderPresenceRecorded";
                    }
                }
            }
            seen.Add(e.Id,(sha,index));
            rows.Add(new(index,e,result,index,Current()));
        }
        return new(c.Id,intent,c.IntentSha256,rows,Current());
    }

    private static void Validate(Receipt e)
    {
        if (e is null || !Tag(e.Id) || !Pin(e.IntentSha256) || e.Sequence < 1 || e.ReceiptTick is < 0 or > 1_000_000 ||
            e.Epoch is < 0 or > MaxReceipts)
            throw new InvalidDataException("Invalid authored receipt envelope.");
        bool shape = e.Kind switch
        {
            "dispatchObserved" or "timeoutObserved" or "restartObserved" => e.SourceTick is null && e.Complete is null && e.Candidates is null,
            "negativeAcknowledgmentObserved" => e.SourceTick is >=0 && e.SourceTick <= e.ReceiptTick && e.Complete == true && e.Candidates is null,
            "directAcknowledgmentObserved" => e.SourceTick is >=0 && e.SourceTick <= e.ReceiptTick && e.Complete == true && e.Candidates is { Length: 1 },
            "lookupObserved" => e.SourceTick is >=0 && e.SourceTick <= e.ReceiptTick && e.Complete.HasValue && e.Candidates is { Length: <= 16 },
            _ => false
        };
        if (!shape || e.Candidates?.Any(x => x is null || !Tag(x.OrderId) || !Tag(x.IntentId) ||
            !Tag(x.CorrelationId) || !Tag(x.AttemptId) || !Tag(x.Account) || !Tag(x.Instrument) ||
            x.Side is not ("buy" or "sell") || x.Units is <1 or >1000 || !Pin(x.IntentSha256)) == true)
            throw new InvalidDataException("Invalid typed authored observation.");
    }

    private static bool Matches(Claim x, Intent i, string sha) => x.IntentId == i.Id &&
        x.CorrelationId == i.CorrelationId && x.AttemptId == i.AttemptId && x.Account == i.Account &&
        x.Instrument == i.Instrument && x.Side == i.Side && x.Units == i.Units && x.IntentSha256 == sha;
    private static string Fingerprint<T>(T data) => Hash(JsonSerializer.SerializeToUtf8Bytes(data,QuoteReplayReader.Json));
    private static string Hash(byte[] data) => Convert.ToHexStringLower(SHA256.HashData(data));
    private static bool Pin(string s) => s.Length == 64 && s.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f');
    private static bool Tag(string s) => s.Length is >=1 and <=32 && char.IsAsciiLetter(s[0])
        && s.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
}
