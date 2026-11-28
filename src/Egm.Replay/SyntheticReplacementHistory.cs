using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Folds authored observations, not order commands or actual account state.
internal static class SyntheticReplacementHistory
{
    private const string Scope = "PAPER-DEMO";
    private const string Symbol = "DEMO";
    private const int MaxUnits = 1000;
    private const int MaxReceipts = 128;

    private sealed record Input(int SchemaVersion, Case[] Cases);
    private sealed record Case(string Id, int ReferenceHeldUnits, string OldOrderId, int OldRequestedUnits,
        string ReplacementOrderId, int ReplacementRequestedUnits, string ReplaceRequestId, string OldCancelRequestId,
        Observation[] Observations);
    private sealed record Observation(string Id, int Sequence, long ReceiptTick, string Kind, string CaseId,
        string AccountScope, string Instrument, string Side, string EvidenceLane, string? OrderId, string? ReplacesOrderId, string? RequestId,
        string? ExecutionId, int? Quantity, int? CumulativeFilled, int? WorkingLeaves);
    private sealed record VersionState(string OrderId, int RequestedUnits, string Phase, int ObservedFilledUnits,
        int ObservedTerminalUnfilledUnits, int? WorkingLeavesAtRecordedCut, int? UnresolvedPotentialLeavesAtRecordedCut);
    private sealed record State(int DerivedHeldFromObservedEvidence, VersionState Old, VersionState Replacement,
        string ReplaceRequestState, string OldCancelRequestState, bool ReceiptCoverageLost, int? KnownWorkingSubtotalAtRecordedCut,
        int? UnresolvedReplacementPotentialAtRecordedCut, long? TotalPotentialAtRecordedCut,
        long? HistoricalLastKnownPotential, bool FlatVerified);
    private sealed record Row(int PhysicalRow, Observation Observation, string Result, int FirstPhysicalRow, State After);
    private sealed record Result(string Id, int ReferenceHeldUnits, string ReplaceRequestId, string OldCancelRequestId,
        State Opening, Row[] History, State Terminal);

    internal static void Write(string path, Stream output)
    {
        var raw = PaperScenario.ReadBounded(path, "replacementHistoryByteLimit", 64 << 10);
        var input = JsonSerializer.Deserialize<Input>(raw, QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 16 })
            throw new InvalidDataException("Expected a bounded synthetic replacement history.");
        var used = new HashSet<string>(StringComparer.Ordinal);
        var cases = input.Cases.Select(c =>
        {
            if (c is null || !Tag(c.Id) || !used.Add(c.Id) || c.ReferenceHeldUnits is < 0 or > MaxUnits ||
                c.OldRequestedUnits is < 1 or > MaxUnits || c.ReplacementRequestedUnits is < 1 or > MaxUnits ||
                new[] { c.OldOrderId, c.ReplacementOrderId, c.ReplaceRequestId, c.OldCancelRequestId }
                    .Distinct(StringComparer.Ordinal).Count() != 4 ||
                !new[] { c.OldOrderId, c.ReplacementOrderId, c.ReplaceRequestId, c.OldCancelRequestId }.All(Tag) ||
                c.Observations.Length > MaxReceipts)
                throw new InvalidDataException("Invalid authored replacement case or physical row limit.");
            return Fold(c);
        }).ToArray();

        // No partial report when any case has an invalid suffix.
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticReplacementEvidenceHistory", syntheticOnly = true,
            protocol = "two-version-replacement-observations-v1", accountScope = Scope, instrument = Symbol,
            fixtureSha256 = Convert.ToHexStringLower(SHA256.HashData(raw)), actualAccountStateVerified = false,
            ordersGenerated = false, reservationsReleased = false, tradingAuthority = false, cases
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static Result Fold(Case c)
    {
        int oldFilled = 0, newFilled = 0, oldCanceled = 0, newRejected = 0;
        string oldPhase = "referenceWorking", newPhase = "notStaged", replaceState = "notObserved", cancelState = "notObserved";
        var byId = new Dictionary<string, (Observation Receipt, int Physical)>(StringComparer.Ordinal);
        var executions = new HashSet<string>(StringComparer.Ordinal);
        var history = new List<Row>();
        long lastReceipt = 0;
        bool lost = false;
        long? lastPotential = null;

        int OldLeaves() => c.OldRequestedUnits - oldFilled - oldCanceled;
        int NewWorking() => newPhase == "workingConfirmed" ? c.ReplacementRequestedUnits - newFilled : 0;
        int NewPossible() => newPhase == "possibleExposureObserved" ? c.ReplacementRequestedUnits : 0;
        bool OldTerminal() => oldPhase is "terminalCanceled" or "filled";
        State Snapshot()
        {
            int held = checked(c.ReferenceHeldUnits + oldFilled + newFilled);
            int worked = checked(OldLeaves() + NewWorking()); // Reported-working subtotal, not all possible leaves.
            int possible = NewPossible();
            return new(held,
                new(c.OldOrderId, c.OldRequestedUnits, oldPhase, oldFilled, oldCanceled,
                    lost ? null : OldLeaves(), lost ? null : 0),
                new(c.ReplacementOrderId, c.ReplacementRequestedUnits, newPhase, newFilled, newRejected,
                    lost || newPhase == "possibleExposureObserved" ? null : NewWorking(), lost ? null : possible),
                replaceState, cancelState, lost, lost ? null : worked, lost ? null : possible,
                lost ? null : checked((long)held + worked + possible), lastPotential, false);
        }

        var opening = Snapshot();
        foreach (var (e, index) in c.Observations.Select((v, i) => (v, i + 1)))
        {
            if (e is null || !Tag(e.Id) || e.CaseId != c.Id || e.AccountScope != Scope || e.Instrument != Symbol ||
                e.Side != "buy" || e.ReceiptTick < 0 || e.ReceiptTick > 1_000_000_000)
                throw new InvalidDataException("Invalid or foreign authored replacement receipt.");
            string lane = e.Kind is "localReplacementStaged" or "oldCancelRequested" or "replaceRequestTimedOut"
                ? "localAuthoredFacts" : "independentFixtureObservations";
            Require(e.EvidenceLane == lane, "Wrong evidence lane for the authored replacement receipt.");
            if (byId.TryGetValue(e.Id, out var seen))
            {
                if (seen.Receipt != e) throw new InvalidDataException("Conflicting replacement receipt ID reuse.");
                history.Add(new(index, e, "identicalReceiptRetry", seen.Physical, Snapshot()));
                continue;
            }
            if (e.Sequence != byId.Count + 1 || e.ReceiptTick < lastReceipt)
                throw new InvalidDataException("Regressing receipt time or noncontiguous replacement sequence.");
            lastReceipt = e.ReceiptTick;
            switch (e.Kind)
            {
                case "localReplacementStaged":
                    Require(NewIdentity(e) && NoValues(e) && newPhase == "notStaged" && !OldTerminal() && !lost,
                        "Local stage must bind the exact untouched replacement lineage.");
                    newPhase = "localOnlyStaged";
                    replaceState = "localOnly";
                    break;
                case "bothVersionsPotentialObserved":
                    Require(NewIdentity(e) && e.ExecutionId is null && e.Quantity == c.ReplacementRequestedUnits &&
                        e.CumulativeFilled is null && e.WorkingLeaves is null && newPhase == "localOnlyStaged" && !OldTerminal(),
                        "Independent possible-exposure observation must match the staged lineage and quantity.");
                    newPhase = "possibleExposureObserved";
                    replaceState = "possibleExposureIndependentlyObserved";
                    break;
                case "replaceRequestTimedOut":
                    Require(NewIdentity(e) && NoValues(e) && newPhase == "possibleExposureObserved" &&
                        replaceState == "possibleExposureIndependentlyObserved", "Unbound replace request timeout observation.");
                    replaceState = "timeoutUnknown";
                    break;
                case "replaceRequestRejectedWithoutTerminalEvidence":
                    Require(NewIdentity(e) && NoValues(e) && newPhase == "possibleExposureObserved" &&
                        replaceState is "possibleExposureIndependentlyObserved" or "timeoutUnknown",
                        "Request rejection without terminal order evidence must bind the unresolved request.");
                    replaceState = "requestRejectedOnly";
                    break;
                case "replacementWorkingConfirmed":
                    Require(NewIdentity(e) && e.ExecutionId is null && e.Quantity is null && e.CumulativeFilled == 0 &&
                        e.WorkingLeaves == c.ReplacementRequestedUnits && newPhase == "possibleExposureObserved",
                        "Working replacement evidence must reconcile the exact unresolved version.");
                    newPhase = "workingConfirmed";
                    break;
                case "replacementDefinitivelyRejected":
                    Require(NewIdentity(e) && e.ExecutionId is null && e.Quantity == c.ReplacementRequestedUnits &&
                        e.CumulativeFilled == 0 && e.WorkingLeaves == 0 && newPhase == "possibleExposureObserved",
                        "Definitive rejection needs complete terminal evidence for the unresolved replacement only.");
                    newRejected = c.ReplacementRequestedUnits;
                    newPhase = "terminalUnfilledReplacementRejected";
                    break;
                case "oldFillObserved":
                case "replacementFillObserved":
                    bool old = e.Kind == "oldFillObserved";
                    Require((old ? OldIdentity(e, null) && !OldTerminal() : NewIdentity(e) && newPhase == "workingConfirmed")
                        && Tag(e.ExecutionId) && executions.Add(e.ExecutionId!) &&
                        e.Quantity is >= 1 and <= MaxUnits,
                        "Unbound fill, terminal-version fill, or reused execution identity.");
                    int cumulative = checked((old ? oldFilled : newFilled) + e.Quantity!.Value);
                    int leaves = (old ? c.OldRequestedUnits : c.ReplacementRequestedUnits) - cumulative;
                    Require(leaves >= 0 && e.CumulativeFilled == cumulative && e.WorkingLeaves == leaves,
                        "Fill cumulative units or remaining leaves do not reconcile.");
                    if (old)
                    {
                        oldFilled = cumulative;
                        if (leaves == 0) oldPhase = "filled";
                    }
                    else
                    {
                        newFilled = cumulative;
                        if (leaves == 0) newPhase = "filled";
                    }
                    break;
                case "oldCancelRequested":
                    Require(OldIdentity(e, c.OldCancelRequestId) && NoValues(e) && !OldTerminal() &&
                        cancelState == "notObserved" && !lost, "Unexpected cancel request observation for original order.");
                    cancelState = "requested";
                    break;
                case "oldCancelPendingAcknowledged":
                    Require(OldIdentity(e, c.OldCancelRequestId) && NoValues(e) && !OldTerminal() &&
                        cancelState == "requested", "Expected a bound pending-cancel acknowledgment, not a terminal claim.");
                    cancelState = "pendingAcknowledged";
                    break;
                case "oldCancelRequestRejected":
                    Require(OldIdentity(e, c.OldCancelRequestId) && NoValues(e) &&
                        cancelState is "requested" or "pendingAcknowledged", "Cancel rejection must bind a pending request.");
                    cancelState = "requestRejectedOnly";
                    break;
                case "oldTerminalCancelConfirmed":
                    Require(OldIdentity(e, c.OldCancelRequestId) && e.ExecutionId is null && !OldTerminal() &&
                        cancelState is "requested" or "pendingAcknowledged" &&
                        e.Quantity == OldLeaves() && e.CumulativeFilled == oldFilled && e.WorkingLeaves == 0,
                        "Terminal old cancel requires exact remaining canceled and already-filled quantities.");
                    oldCanceled = OldLeaves();
                    oldPhase = "terminalCanceled";
                    cancelState = "terminalCancelEvidenceObserved";
                    break;
                case "receiptVisibilityLost":
                    Require(!lost && e.OrderId is null && e.ReplacesOrderId is null && e.RequestId is null && NoValues(e),
                        "Unexpected repeated or differently scoped visibility loss.");
                    lastPotential = Snapshot().TotalPotentialAtRecordedCut;
                    lost = true;
                    break;
                default:
                    throw new InvalidDataException("Unrecognized authored replacement receipt kind.");
            }
            byId.Add(e.Id, (e, index));
            history.Add(new(index, e, "observed", index, Snapshot()));
        }
        return new(c.Id, c.ReferenceHeldUnits, c.ReplaceRequestId, c.OldCancelRequestId, opening, history.ToArray(), Snapshot());

        bool OldIdentity(Observation e, string? request) => e.OrderId == c.OldOrderId &&
            e.RequestId == request && e.ReplacesOrderId is null;
        bool NewIdentity(Observation e) => e.OrderId == c.ReplacementOrderId && e.ReplacesOrderId == c.OldOrderId &&
            e.RequestId == c.ReplaceRequestId;
    }

    private static bool NoValues(Observation e) => e is { ExecutionId: null, Quantity: null, CumulativeFilled: null, WorkingLeaves: null };
    private static bool Tag(string? value) => value is { Length: >= 1 and <= 64 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
    private static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidDataException(message);
    }
}
