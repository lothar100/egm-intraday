using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record IncidentCrossing(long ReceiptTick, long[] Sequences, long[] BidCents);
internal sealed record IncidentQuoteSummary(bool CaptureWindowCovered, IncidentCrossing? FirstProvenCrossing,
    IncidentCrossing? FirstObservedCandidate, string Status);
internal sealed record IncidentCoverage(int ObservedFillUnits, int DerivedResidualUnits, string Phase,
    bool WorkingAckObserved, bool ReceiptCoverageLost, int? ObservedWorkingLeaves, int? LastKnownWorkingLeaves,
    int? UncoveredUnits, string CoverageStatus);
internal sealed record IncidentReceipt(string Id, int Sequence, long ReceiptTick, string Kind, string? OrderId,
    string? Side, int? Units, int? CumulativeFilled, int? WorkingLeaves, bool? Confirmed);
internal sealed record IncidentReceiptRow(int PhysicalRow, IncidentReceipt Receipt, string Result, int FirstPhysicalRow,
    IncidentCoverage Derived);
internal sealed record RecordedProtectionPlan(int SchemaVersion, string Kind, bool HistoricalSyntheticOnly,
    bool ControlsAvailable, bool AccountStateVerified, bool FlatVerified, bool ServiceShutdownSafe, string CaseId,
    string ReportSha256, string FixtureSha256, int ReferenceHeldUnits, long StopBidCents, IncidentQuoteSummary QuoteSummary,
    bool SubmissionProvablyAfterTrigger, IncidentReceiptRow[] PhysicalReceiptEvidence, IncidentCoverage Terminal,
    NativeWindow[] InitialWindows);

internal static class RecordedProtectionPresentation
{
    private const int ReportBytes = 25486;
    private const string ReportPin = "0430aa88a8ca19fb4287fff2424acb4a3c94e6a9728f61308d82aa8979013f35";
    private const string FixturePin = "4603040a90eb3d3e649c818404b49e4da81cafc2239bfbfd12da35629685a8e6";

    internal static RecordedProtectionPlan Read(string path, string caseId)
    {
        var bytes = new byte[ReportBytes + 1];
        using var file = File.OpenRead(path);
        int count = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (count != ReportBytes || SnapshotCodec.Hash(bytes.AsSpan(0, count)) != ReportPin)
            throw new InvalidDataException("Expected the exact canonical synthetic protective-exit report.");

        // Interpret exactly the capture that passed the compiled pin. Never open a quote tape or execute the inspector.
        using var doc = JsonDocument.Parse(bytes.AsMemory(0, count));
        var root = doc.RootElement;
        if (Integer(root, "schemaVersion") != 1 || String(root, "kind") != "syntheticProtectiveExitHistory" ||
            String(root, "instrument") != "DEMO" || String(root, "fixtureSha256") != FixturePin ||
            !Flag(root, "syntheticOnly") || Flag(root, "ordersGenerated") || Flag(root, "accountStateVerified") ||
            Flag(root, "tradingAuthority"))
            throw new InvalidDataException("Unexpected protective-exit fixture report contract.");
        var cases = root.GetProperty("cases");
        if (cases.GetArrayLength() != 17) throw new InvalidDataException("Unexpected protective-exit case inventory.");
        var matches = cases.EnumerateArray().Where(c => string.Equals(String(c, "id"), caseId, StringComparison.Ordinal)).ToArray();
        if (matches.Length != 1) throw new InvalidDataException("Choose one exact protective-exit report case ID.");
        var item = matches[0];
        if (Flag(item, "flatVerified") || Flag(item, "serviceShutdownSafe"))
            throw new InvalidDataException("Protective evidence cannot authorize flatness or shutdown.");
        var q = item.GetProperty("quotes");
        var summary = new IncidentQuoteSummary(Flag(q, "captureWindowCovered"), Crossing(q, "firstProvenCrossing"),
            Crossing(q, "firstObservedCandidate"), String(q, "status"));
        bool afterTrigger = Flag(item, "submissionProvablyAfterTrigger");
        var rows = item.GetProperty("receipts").EnumerateArray().Select((r, i) => ReceiptRow(r, i + 1)).ToArray();
        var terminal = Coverage(item.GetProperty("terminal"));
        int reference = Integer(item, "referenceHeldUnits");
        long stop = Number(root, "stopBidCents");
        var window = new NativeWindow("recordedProtection", "EGM | Protective exit evidence | HISTORICAL", 870, 710,
            Body(caseId, reference, stop, summary, afterTrigger, rows, terminal), Scrollable: true,
            MenuLabel: "Recorded protection");
        return new(1, "omarchyRecordedSyntheticProtectiveExit", true, false, false, false, false, caseId, ReportPin,
            FixturePin, reference, stop, summary, afterTrigger, rows, terminal, [window]);
    }

    private static IncidentCrossing? Crossing(JsonElement summary, string key)
    {
        var item = summary.GetProperty(key);
        if (item.ValueKind == JsonValueKind.Null) return null;
        long[] sequences = item.GetProperty("sequences").EnumerateArray().Select(x => x.GetInt64()).ToArray();
        long[] bids = item.GetProperty("bidCents").EnumerateArray().Select(x => x.GetInt64()).ToArray();
        if (sequences.Length == 0 || bids.Length != sequences.Length)
            throw new InvalidDataException("Unexpected crossing summary in pinned evidence.");
        return new(Number(item, "receiptTick"), sequences, bids);
    }

    private static IncidentReceiptRow ReceiptRow(JsonElement row, int expectedPhysicalRow)
    {
        var receipt = row.GetProperty("receipt");
        string result = String(row, "result");
        int first = Integer(row, "firstPhysicalRow");
        if (Integer(row, "physicalRow") != expectedPhysicalRow ||
            (result == "observed" ? first != expectedPhysicalRow
                : result != "identicalRetry" || first < 1 || first >= expectedPhysicalRow))
            throw new InvalidDataException("Unexpected physical ordering in pinned exit receipts.");
        var data = new IncidentReceipt(String(receipt, "id"), Integer(receipt, "sequence"), Number(receipt, "receiptTick"),
            String(receipt, "kind"), receipt.GetProperty("orderId").GetString(), receipt.GetProperty("side").GetString(),
            OptionalInt(receipt, "units"), OptionalInt(receipt, "cumulativeFilled"), OptionalInt(receipt, "workingLeaves"),
            receipt.GetProperty("confirmed").ValueKind == JsonValueKind.Null ? null : Flag(receipt, "confirmed"));
        return new(expectedPhysicalRow, data, result, first, Coverage(row.GetProperty("derived")));
    }

    private static IncidentCoverage Coverage(JsonElement value)
    {
        int? working = OptionalInt(value, "observedWorkingLeaves");
        int? uncovered = OptionalInt(value, "uncoveredUnits");
        string status = String(value, "coverageStatus");
        if (status is not ("workingCoverageUnknown" or "protectionGap") ||
            (status == "workingCoverageUnknown" ? working is not null || uncovered is not null
                : working is null || uncovered is null))
            throw new InvalidDataException("Unexpected derived coverage status in pinned exit receipts.");
        return new(Integer(value, "observedFillUnits"), Integer(value, "derivedResidualUnits"), String(value, "phase"),
            Flag(value, "workingAckObserved"), Flag(value, "receiptCoverageLost"), working,
            OptionalInt(value, "lastKnownWorkingLeaves"), uncovered, status);
    }

    private static string Body(string caseId, int held, long stop, IncidentQuoteSummary summary, bool afterTrigger,
        IncidentReceiptRow[] rows, IncidentCoverage terminal)
    {
        var s = new StringBuilder();
        s.Append("HISTORICAL SYNTHETIC PROTECTIVE EXIT EVIDENCE\n");
        s.Append("Separate fixture observations, not a live account, actual fill, price guarantee or trading control.\n");
        s.Append("Ticks are fixture-relative; quote and receipt sections are not a merged chronology.\n");
        s.Append("Flatness and safe shutdown are not verified, including when derived residual is zero.\n");
        s.Append(FormattableString.Invariant($"Case: {caseId}; reference held units: {held}.\n\n"));
        s.Append("QUOTE CAPTURE SUMMARY (NOT A QUOTE TIMELINE)\n");
        s.Append(FormattableString.Invariant($"Fixture stop bid: {stop} cents; only the recorded quote summary is available.\n"));
        s.Append(summary.Status switch
        {
            "firstCrossingProvedInFixture" => "First crossing proved in this fixture.",
            "observedCrossingUnprovenFirst" => "Observed crossing candidate; first crossing is not proved.",
            "noCrossingInCoveredWindow" => "No crossing observed in the covered window.",
            "noCrossingEvidenceWithGap" => "No crossing evidence with a coverage gap; absence is not proved.",
            _ => throw new InvalidDataException("Unexpected quote-capture summary status.")
        }).Append('\n');
        s.Append(summary.CaptureWindowCovered ? "Full fixture quote window covered.\n" : "Full fixture quote window not covered.\n");
        DescribeCrossing("First proved crossing", summary.FirstProvenCrossing);
        DescribeCrossing("First observed candidate", summary.FirstObservedCandidate);
        s.Append(afterTrigger
            ? "Submit receipt was strictly later than the proved crossing; this does not establish causation.\n"
            : "A submit strictly after the proved crossing is not established; no earlier or causal order is inferred.\n");
        s.Append("\nINDEPENDENT EXIT RECEIPTS (PHYSICAL RECORD ORDER)\n");
        if (rows.Length == 0) s.Append(terminal.ReceiptCoverageLost
            ? "No receipt rows available; visibility missing.\n" : "No receipt rows in this fixture capture.\n");
        foreach (var row in rows)
        {
            var r = row.Receipt;
            string kind = r.Kind switch
            {
                "submit" => "Submit observed",
                "ack" => "Working acknowledgment observed",
                "fill" => "Execution receipt",
                "cancel" => "Cancellation receipt",
                "reject" => "Rejection receipt",
                "visibilityLost" => "Receipt visibility lost",
                _ => throw new InvalidDataException("Unexpected protective-exit receipt kind.")
            };
            s.Append(FormattableString.Invariant($"Row {row.PhysicalRow} (sequence {r.Sequence}, tick {r.ReceiptTick}, {r.Id}): {kind}."));
            if (row.Result == "identicalRetry")
                s.Append(FormattableString.Invariant($" Identical retry of row {row.FirstPhysicalRow}; no new effect."));
            s.Append('\n');
            if (r.OrderId is { } orderId) s.Append($"  Recorded order {orderId}; side {r.Side}.\n");
            if (r.Units is { } units) s.Append(FormattableString.Invariant($"  Receipt quantity: {units}.\n"));
            if (r.CumulativeFilled is { } cumulative) s.Append(FormattableString.Invariant($"  Reported cumulative fills: {cumulative}.\n"));
            if (r.WorkingLeaves is { } leaves) s.Append(FormattableString.Invariant($"  Receipt's working leaves: {leaves}.\n"));
            if (r.Confirmed is { } confirmed) s.Append(confirmed ? "  Receipt confirmation recorded.\n" : "  Receipt not confirmed.\n");
            DescribeCoverage(row.Derived);
        }
        s.Append("\nTERMINAL FIXTURE EVIDENCE (NOT CURRENT STATE)\n");
        DescribeCoverage(terminal);
        s.Append("Recorded working leaves are not guaranteed price or protection.");
        return s.ToString();

        void DescribeCrossing(string label, IncidentCrossing? crossing)
        {
            s.Append(label).Append(": ");
            if (crossing is null) s.Append("not recorded.\n");
            else s.Append(FormattableString.Invariant($"receipt tick {crossing.ReceiptTick}; "))
                .Append(string.Join(", ", crossing.Sequences.Zip(crossing.BidCents).Select(pair =>
                    FormattableString.Invariant($"sequence {pair.First}: bid {pair.Second} cents")))).Append(".\n");
        }

        void DescribeCoverage(IncidentCoverage c)
        {
            s.Append(FormattableString.Invariant($"  Observed filled units: {c.ObservedFillUnits}; derived residual: {c.DerivedResidualUnits}.\n"));
            s.Append(c.WorkingAckObserved ? "  Acknowledgment was observed; this does not prove coverage.\n"
                : "  No working acknowledgment observed.\n");
            if (c.ReceiptCoverageLost) s.Append("  Receipt visibility is incomplete.\n");
            s.Append($"  Observed working leaves: {Units(c.ObservedWorkingLeaves)}; uncovered units: {Units(c.UncoveredUnits)}.\n");
            if (c.ObservedWorkingLeaves is null && c.LastKnownWorkingLeaves is { } historical)
                s.Append(FormattableString.Invariant($"  Last-known working leaves (history only): {historical}.\n"));
            s.Append(c.CoverageStatus == "workingCoverageUnknown"
                ? "  Fixture working coverage unknown.\n" : "  Fixture protection gap.\n");
        }
    }

    private static string Units(int? value) => value is { } n ? FormattableString.Invariant($"{n}") : "unknown";
    private static string String(JsonElement obj, string key) => obj.GetProperty(key).GetString()
        ?? throw new InvalidDataException("Missing pinned protective exit text.");
    private static bool Flag(JsonElement obj, string key) => obj.GetProperty(key).GetBoolean();
    private static long Number(JsonElement obj, string key) => obj.GetProperty(key).GetInt64();
    private static int Integer(JsonElement obj, string key) => obj.GetProperty(key).GetInt32();
    private static int? OptionalInt(JsonElement obj, string key)
    {
        var item = obj.GetProperty(key);
        return item.ValueKind == JsonValueKind.Null ? null : item.GetInt32();
    }
}
