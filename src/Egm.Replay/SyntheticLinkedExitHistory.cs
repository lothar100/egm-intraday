using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Explicit scope is one authored sell group, not an adapter or an order engine.
internal static class SyntheticLinkedExitHistory
{
    private const string Scope = "PAPER-DEMO";
    private const string Symbol = "DEMO";
    private const int MaxUnits = 1000;
    private const int MaxReceipts = 128;

    private sealed record Input(int SchemaVersion, Case[] Cases);
    private sealed record Case(string Id, string GroupId, int ReferenceHeldUnits, string StopOrderId, int StopRequestedUnits,
        string TargetOrderId, int TargetRequestedUnits, Receipt[] Receipts);
    private sealed record Receipt(string Id, int Sequence, long ReceiptTick, string Kind, string CaseId, string GroupId,
        string AccountScope, string Instrument, string Side, string? Leg, string? OrderId, string? ExecutionId,
        int? Quantity, int? CumulativeFilled, int? ReportedLeaves);
    private sealed record LegState(string OrderId, int RequestedUnits, string ObservedPhase, int ObservedFilledUnits,
        int ObservedCanceledUnits, int? LastReceiptReportedLeaves, int? WorkingLeavesAtRecordedCut);
    private sealed record WorkingHistory(int? StopLeaves, int? TargetLeaves, int? GrossLeaves);
    private sealed record State(LegState Stop, LegState Target, int ObservedSellUnits, int SignedDerivedResidualUnits,
        int ObservedExcessExitUnits, bool ReceiptVisibilityLost, int? GrossWorkingLeavesAtRecordedCut,
        WorkingHistory? HistoricalWorkingLeavesAtLoss, bool FlatVerified);
    private sealed record Row(int PhysicalRow, Receipt Receipt, string Result, int FirstPhysicalRow, State After);
    private sealed record Result(string Id, string GroupId, int ReferenceHeldUnits, State Opening, Row[] History, State Terminal);

    private sealed class Leg(string id, int requested)
    {
        internal string Id { get; } = id;
        internal int Requested { get; } = requested;
        internal string Phase { get; set; } = "noWorkingAcknowledgmentObserved";
        internal int Filled { get; set; }
        internal int Canceled { get; set; }
        internal int? ReportedLeaves { get; set; }
        internal bool Working => Phase is "workingAcknowledged" or "cancelPendingObserved";
        internal LegState Snapshot(bool visibilityLost) => new(Id, Requested, Phase, Filled, Canceled, ReportedLeaves,
            visibilityLost ? null : ReportedLeaves);
    }

    internal static void Write(string path, Stream output)
    {
        var raw = PaperScenario.ReadBounded(path, "linkedExitHistoryByteLimit", 64 << 10);
        var input = JsonSerializer.Deserialize<Input>(raw, QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 16 })
            throw new InvalidDataException("Expected a bounded synthetic linked-exit history.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var cases = input.Cases.Select(c =>
        {
            if (c is null || !Tag(c.Id) || !ids.Add(c.Id) || !Tag(c.GroupId) || !Tag(c.StopOrderId) ||
                !Tag(c.TargetOrderId) || c.StopOrderId == c.TargetOrderId || c.ReferenceHeldUnits is < 1 or > MaxUnits ||
                c.StopRequestedUnits < 1 || c.StopRequestedUnits > c.ReferenceHeldUnits ||
                c.TargetRequestedUnits < 1 || c.TargetRequestedUnits > c.ReferenceHeldUnits || c.Receipts.Length > MaxReceipts)
                throw new InvalidDataException("Invalid linked-exit group identity, version sizes, or receipt row limit.");
            return Fold(c);
        }).ToArray();

        // Build all state before writing anything; a malformed suffix cannot publish a prefix.
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticLinkedExitEvidenceHistory", syntheticOnly = true,
            protocol = "linked-sell-leg-observations-v1", accountScope = Scope, instrument = Symbol,
            fixtureSha256 = Convert.ToHexStringLower(SHA256.HashData(raw)), ordersGenerated = false,
            actualAccountStateVerified = false, realShortVerified = false, protectionGuaranteed = false,
            serviceShutdownSafe = false, tradingAuthority = false, cases
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static Result Fold(Case c)
    {
        var stop = new Leg(c.StopOrderId, c.StopRequestedUnits);
        var target = new Leg(c.TargetOrderId, c.TargetRequestedUnits);
        var observed = new Dictionary<string, (Receipt Receipt, int Row)>(StringComparer.Ordinal);
        var executions = new HashSet<string>(StringComparer.Ordinal);
        var history = new List<Row>();
        bool lost = false;
        long lastTick = 0;
        WorkingHistory? beforeLoss = null;

        int? GrossLeaves() => stop.ReportedLeaves + target.ReportedLeaves;
        State Snapshot()
        {
            int fills = checked(stop.Filled + target.Filled);
            int residual = checked(c.ReferenceHeldUnits - fills);
            return new(stop.Snapshot(lost), target.Snapshot(lost), fills, residual, Math.Max(0, -residual), lost,
                lost ? null : GrossLeaves(), beforeLoss, false);
        }

        var opening = Snapshot();
        foreach (var (e, physical) in c.Receipts.Select((receipt, index) => (receipt, index + 1)))
        {
            if (e is null || !Tag(e.Id) || e.CaseId != c.Id || e.GroupId != c.GroupId || e.AccountScope != Scope ||
                e.Instrument != Symbol || e.Side != "sell" || e.ReceiptTick < 0 || e.ReceiptTick > 1_000_000_000)
                throw new InvalidDataException("Invalid or foreign linked-exit receipt.");
            if (observed.TryGetValue(e.Id, out var previous))
            {
                Require(e == previous.Receipt, "Conflicting linked-exit receipt ID reuse.");
                history.Add(new(physical, e, "identicalReceiptRetry", previous.Row, Snapshot()));
                continue;
            }
            Require(e.Sequence == observed.Count + 1 && e.ReceiptTick >= lastTick,
                "Noncontiguous linked-exit sequence or regressing receipt tick.");
            lastTick = e.ReceiptTick;
            if (e.Kind == "receiptVisibilityLost")
            {
                Require(!lost && e.OrderId is null && e.Leg is null && NoEvidenceValues(e),
                    "Visibility loss must be a first, group-wide observation with no leg payload.");
                beforeLoss = new(stop.ReportedLeaves, target.ReportedLeaves, GrossLeaves());
                lost = true;
            }
            else
            {
                Leg leg = e.Leg switch
                {
                    "stop" when e.OrderId == stop.Id => stop,
                    "target" when e.OrderId == target.Id => target,
                    _ => throw new InvalidDataException("Receipt does not bind the exact linked leg and order identity.")
                };
                switch (e.Kind)
                {
                    case "workingAcknowledged":
                        Require(leg.Phase == "noWorkingAcknowledgmentObserved" && e.ExecutionId is null &&
                            e.Quantity == leg.Requested && e.CumulativeFilled == 0 && e.ReportedLeaves == leg.Requested,
                            "Working acknowledgment must match the predeclared leg size and empty cumulative count.");
                        leg.Phase = "workingAcknowledged";
                        leg.ReportedLeaves = leg.Requested;
                        break;
                    case "fillObserved":
                        Require(leg.Working && Tag(e.ExecutionId) && executions.Add(e.ExecutionId!) &&
                            e.Quantity is >= 1 and <= MaxUnits, "Unbound/terminal fill or reused linked execution identity.");
                        int filled = checked(leg.Filled + e.Quantity!.Value);
                        int remaining = leg.Requested - filled;
                        Require(remaining >= 0 && e.CumulativeFilled == filled && e.ReportedLeaves == remaining,
                            "Linked execution quantities or remaining leaves do not reconcile.");
                        leg.Filled = filled;
                        leg.ReportedLeaves = remaining;
                        if (remaining == 0) leg.Phase = "terminalFilled";
                        break;
                    case "cancelPendingObserved":
                        Require(leg.Phase == "workingAcknowledged" && NoEvidenceValues(e),
                            "Pending cancel must be observed on the still-working leg, with no terminal evidence.");
                        leg.Phase = "cancelPendingObserved";
                        break;
                    case "terminalCancelConfirmed":
                        Require(leg.Working && e.ExecutionId is null && e.Quantity == leg.ReportedLeaves &&
                            e.CumulativeFilled == leg.Filled && e.ReportedLeaves == 0,
                            "Confirmed terminal cancel must identify the exact remaining canceled and cumulative filled amounts.");
                        leg.Canceled = e.Quantity!.Value;
                        leg.ReportedLeaves = 0;
                        leg.Phase = "terminalCanceled";
                        break;
                    default:
                        throw new InvalidDataException("Unrecognized linked-exit receipt kind.");
                }
            }
            observed.Add(e.Id, (e, physical));
            history.Add(new(physical, e, "observed", physical, Snapshot()));
        }
        return new(c.Id, c.GroupId, c.ReferenceHeldUnits, opening, history.ToArray(), Snapshot());
    }

    private static bool Tag(string? value) => value is { Length: >= 1 and <= 64 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
    private static bool NoEvidenceValues(Receipt e) => e is { ExecutionId: null, Quantity: null, CumulativeFilled: null, ReportedLeaves: null };
    private static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidDataException(message);
    }
}
