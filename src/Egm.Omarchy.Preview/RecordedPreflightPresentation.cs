using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record PreflightWorkingOrder(string Id, string Side, int Leaves);
internal sealed record PreflightObservation(int Cursor, long SourceTick, long OriginalReceivedTick, int HeldUnits,
    PreflightWorkingOrder[] WorkingOrders);
internal sealed record PreflightContinuity(long EvaluationCutTick, int StreamHighWater, bool RecoveryLock,
    PreflightObservation? KnownAtRecordedCut, PreflightObservation? HistoricalLastKnown);
internal sealed record PreflightExposure(long HeldUnits, long BuyLeavesUnits, long SellLeavesUnits,
    long NewReservedBuyUnits, long ProjectedLongUnits, long GrossLeavesUnits);
internal sealed record PreflightCohort(long Group, string Decision, string[] BlockingCaps, long? FixtureReserveIncrement,
    PreflightExposure Before, PreflightExposure After);
internal sealed record PreflightAllocation(string Status, long MaxProjectedLongUnits, long MaxGrossLeavesUnits,
    PreflightExposure Opening, PreflightCohort[] Cohorts, PreflightExposure Terminal);
internal sealed record RecordedPreflightPlan(int SchemaVersion, string Kind, bool HistoricalSyntheticOnly,
    bool ControlsAvailable, string ReportSha256, string CaseId, string ContinuitySha256, string SidecarSha256,
    string Verdict, PreflightContinuity Continuity, PreflightAllocation? Allocation, NativeWindow[] InitialWindows);

internal static class RecordedPreflightPresentation
{
    private const string Evaluated = "counterfactualFixtureCohortsEvaluated";
    private const int ByteLimit = 3854;
    private static readonly (string CaseId, int Length, string Hash, string Verdict)[] Reports =
    [
        ("matched", 3854, "e0f57f8d6b4e98a3d8b4af8092047723cfdad0cfd47946be6a0f02e439546586", Evaluated),
        ("late-idle", 818, "dfa39f10702145f9bcee6badd079d909683fe86da01e16635e947493daf9e499", "continuityLockedAtFinalCut"),
        ("recovered-known-zero", 3564, "7500f8b5293e04f140e767afbdad591aded87f53d014a935cf867184a5188bb1", Evaluated),
        ("proof-history-missing", 1042, "fed85f0917ec5ae5c19e71d32f7b87042b1597e7a7e9f546d9a98aa5afcb1b75", "historicalOrderIdentityMissing")
    ];
    private const string ContinuityPin = "c0b9e25d928ef578b01d10b27857e54b92489002bd0583c7d3a155d90b91a743";
    private const string SidecarPin = "72bda157204fcb4a84626ae1ab57087b09bb63889305dd89322b81307016940a";

    internal static RecordedPreflightPlan Read(string path)
    {
        var bytes = new byte[ByteLimit + 1];
        using var file = File.OpenRead(path);
        int count = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        string hash = SnapshotCodec.Hash(bytes.AsSpan(0, count));
        var pin = Reports.SingleOrDefault(x => x.Length == count && x.Hash == hash);
        if (pin.CaseId is null)
            throw new InvalidDataException("Expected one of four exact canonical synthetic reservation preflight receipts.");

        // Parse the single verified capture, not a reopened path. Case is never caller-supplied.
        using var document = JsonDocument.Parse(bytes.AsMemory(0, count));
        var root = document.RootElement;
        if (Number(root, "schemaVersion") != 1 || String(root, "kind") != "syntheticReservationPreflight" ||
            String(root, "protocol") != "synthetic-reservation-preflight-v1" ||
            String(root, "caseId") != pin.CaseId || String(root, "verdict") != pin.Verdict ||
            String(root, "continuitySha256") != ContinuityPin || String(root, "sidecarSha256") != SidecarPin ||
            !Flag(root, "syntheticOnly") || Flag(root, "actualAuthorityVerified") || Flag(root, "ordersGenerated") ||
            Flag(root, "newEntriesAllowed") || Flag(root, "reservationsReleased"))
            throw new InvalidDataException("Unexpected contract in pinned historical preflight receipt.");

        int highWater = Integer(root, "streamHighWater");
        long cut = Number(root, "evaluationCutTick");
        bool locked = Flag(root, "recoveryLock");
        var known = ReadObservation(root.GetProperty("current"));
        bool historyOnly = Flag(root, "lastKnownIsHistorical");
        var historical = historyOnly ? ReadObservation(root.GetProperty("lastKnown")) : null;
        if (locked != (pin.Verdict == "continuityLockedAtFinalCut") || locked != historyOnly ||
            (locked
                ? known is not null || historical is null || historical.Cursor > highWater || historical.OriginalReceivedTick > cut
                : known is null || known.Cursor != highWater || known.OriginalReceivedTick > cut))
            throw new InvalidDataException("Unexpected continuity state in pinned historical preflight receipt.");
        var continuity = new PreflightContinuity(cut, highWater, locked, known, historical);

        var rawAllocation = root.GetProperty("allocation");
        var allocation = rawAllocation.ValueKind == JsonValueKind.Null ? null : ReadAllocation(rawAllocation);
        if ((allocation is not null) != (pin.Verdict == Evaluated) || locked && allocation is not null)
            throw new InvalidDataException("Unexpected allocator state in pinned historical preflight receipt.");

        var window = new NativeWindow("recordedPreflight", "EGM | Account preflight | HISTORICAL", 820, 680,
            BuildBody(pin.CaseId, pin.Verdict, continuity, allocation), Scrollable: true, MenuLabel: "Recorded preflight");
        return new(1, "omarchyRecordedSyntheticReservationPreflight", true, false, hash, pin.CaseId, ContinuityPin,
            SidecarPin, pin.Verdict, continuity, allocation, [window]);
    }

    private static PreflightObservation? ReadObservation(JsonElement observation)
    {
        if (observation.ValueKind == JsonValueKind.Null) return null;
        var orders = observation.GetProperty("workingOrders").EnumerateArray().Select(row =>
            new PreflightWorkingOrder(String(row, "id"), String(row, "side"), Integer(row, "leaves"))).ToArray();
        return new(Integer(observation, "cursor"), Number(observation, "sourceTick"),
            Number(observation, "originalReceivedTick"), Integer(observation, "heldUnits"), orders);
    }

    private static PreflightAllocation ReadAllocation(JsonElement allocation)
    {
        var caps = allocation.GetProperty("caps");
        if (allocation.GetProperty("preExistingBreaches").GetArrayLength() != 0)
            throw new InvalidDataException("Unexpected pre-existing cap breach in a pinned preflight example.");
        var rows = allocation.GetProperty("cohorts").EnumerateArray().Select(row =>
        {
            string decision = String(row, "decision");
            string[] blocked = row.GetProperty("blockingCaps").EnumerateArray().Select(x =>
                x.GetString() ?? throw new InvalidDataException("Missing blocked fixture cap identity.")).ToArray();
            long reserve = Number(row, "newlyReservedBuyUnits");
            if (decision is not ("conflictNoEntry" or "reserved" or "limitBlocked" or "shortUnsupported") ||
                (decision == "limitBlocked") != (blocked.Length > 0) || (decision == "reserved") != (reserve > 0) ||
                blocked.Distinct(StringComparer.Ordinal).Count() != blocked.Length ||
                blocked.Any(cap => cap is not ("projectedLongUnits" or "grossLeavesUnits")))
                throw new InvalidDataException("Unexpected cohort disposition in pinned preflight receipt.");
            return new PreflightCohort(Number(row, "decisionTick"), decision, blocked,
                decision == "reserved" ? reserve : null, Exposure(row.GetProperty("before")), Exposure(row.GetProperty("after")));
        }).ToArray();
        return new("counterfactualOnly", Number(caps, "maxProjectedLongUnits"), Number(caps, "maxGrossLeavesUnits"),
            Exposure(allocation.GetProperty("opening")), rows, Exposure(allocation.GetProperty("terminal")));
    }

    private static PreflightExposure Exposure(JsonElement value) => new(Number(value, "heldUnits"),
        Number(value, "buyLeavesUnits"), Number(value, "sellLeavesUnits"), Number(value, "newReservedBuyUnits"),
        Number(value, "projectedLongUnits"), Number(value, "grossLeavesUnits"));

    private static string BuildBody(string caseId, string verdict, PreflightContinuity continuity, PreflightAllocation? allocation)
    {
        var text = new StringBuilder();
        text.Append("HISTORICAL SYNTHETIC ACCOUNT PRECHECK\n");
        text.Append("Recorded fixture evidence only. No live account, entry, order, exit coverage, or reservation release.\n\n");
        text.Append("Case: ").Append(caseId).Append("\n\nCONTINUITY AT RECORDED FIXTURE CUT\n");
        text.Append(FormattableString.Invariant(
            $"Fixture tick {continuity.EvaluationCutTick}; stream high-water C{continuity.StreamHighWater}.\n"));
        if (continuity.KnownAtRecordedCut is { } known)
        {
            text.Append("Known at the recorded cut only.\n");
            Describe("Fixture exposure", known);
        }
        else
        {
            text.Append("Recovery locked. Exposure at the recorded cut is unknown.\n");
            if (continuity.HistoricalLastKnown is { } historical) Describe("Stale last-known (history only)", historical);
        }
        text.Append("\nALLOCATOR EVIDENCE (COUNTERFACTUAL ONLY)\n");
        if (allocation is null)
        {
            text.Append(verdict == "continuityLockedAtFinalCut"
                ? "Not evaluated: continuity was locked at the final cut."
                : "Not evaluated: historical order proof was incomplete, even though cut exposure was known.");
            text.Append("\nNo cap verdict or allocation quantities recorded.");
            return text.ToString();
        }

        text.Append("Validated fixture inputs only; cohort labels are not executable times or actions.\n");
        text.Append(FormattableString.Invariant(
            $"Fixture caps: projected long {allocation.MaxProjectedLongUnits}; gross leaves {allocation.MaxGrossLeavesUnits}.\n"));
        text.Append(FormattableString.Invariant(
            $"Opening projection: long {allocation.Opening.ProjectedLongUnits}; gross leaves {allocation.Opening.GrossLeavesUnits}.\n"));
        foreach (var row in allocation.Cohorts)
        {
            text.Append(FormattableString.Invariant($"Group {row.Group}: "));
            text.Append(row.Decision switch
            {
                "conflictNoEntry" => "Opposed proposals; cap checks not reached.",
                "reserved" => FormattableString.Invariant($"Passed fixture caps; +{row.FixtureReserveIncrement} projected reservation units."),
                "limitBlocked" => "Blocked by " + string.Join(" and ", row.BlockingCaps.Select(CapLabel)) + ".",
                "shortUnsupported" => "Short proposal unsupported; cap checks not reached.",
                _ => throw new InvalidOperationException("Unknown historical fixture decision.")
            }).Append('\n');
        }
        text.Append(FormattableString.Invariant(
            $"Terminal projection: long {allocation.Terminal.ProjectedLongUnits}; gross leaves {allocation.Terminal.GrossLeavesUnits}."));
        return text.ToString();

        void Describe(string heading, PreflightObservation observation)
        {
            text.Append(FormattableString.Invariant(
                $"{heading}: C{observation.Cursor}, source tick {observation.SourceTick}, original receipt tick {observation.OriginalReceivedTick}.\n"));
            text.Append(FormattableString.Invariant($"Held units: {observation.HeldUnits}.\n"));
            text.Append("Working order evidence: ");
            text.Append(observation.WorkingOrders.Length == 0 ? "none in this fixture." : string.Join(", ",
                observation.WorkingOrders.Select(o => FormattableString.Invariant($"{o.Id} {o.Side} leaves {o.Leaves}"))) + ".");
            text.Append('\n');
        }
    }

    private static string CapLabel(string cap) => cap == "projectedLongUnits" ? "projected long cap" : "gross leaves cap";
    private static string String(JsonElement obj, string key) => obj.GetProperty(key).GetString()
        ?? throw new InvalidDataException("Missing pinned preflight text.");
    private static bool Flag(JsonElement obj, string key) => obj.GetProperty(key).GetBoolean();
    private static long Number(JsonElement obj, string key) => obj.GetProperty(key).GetInt64();
    private static int Integer(JsonElement obj, string key) => obj.GetProperty(key).GetInt32();
}
