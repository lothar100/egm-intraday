using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record RecordedUnitCapSource(int Replay, string ReceiptSha256, string QuoteSha256,
    string ScenarioSha256, string PolicySha256, string RiskReportSha256, int MaxQuoteAgeMs, int MaxPotentialUnits,
    int ActionCount);
internal sealed record RecordedUnitCapSection(string Heading, string Context, RecordedUnitCapSource[] Sources,
    JevRow[] Rows);

internal static class RecordedUnitCapPresentation
{
    internal static RecordedUnitCapSection Load((string Path, string Digest)[] inputs)
    {
        var sources = new List<RecordedUnitCapSource>();
        var rows = new List<JevRow>();
        foreach (var (path, digest) in inputs)
        {
            if (!SnapshotCodec.IsDigest(digest))
                throw new InvalidDataException("A lowercase Paper unit-cap receipt SHA-256 is required.");
            using var file = File.OpenRead(path);
            if (!file.CanSeek) throw new InvalidDataException("Expected a seekable local paper unit-cap receipt.");
            var bytes = new byte[PaperUnitCapReceiptCodec.ByteLimit + 1];
            int count = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
            var receipt = PaperUnitCapReceiptCodec.Decode(bytes[..count], digest);
            int replay = sources.Count + 1;
            sources.Add(new(replay, digest, receipt.QuoteSha256, receipt.ScenarioSha256, receipt.PolicySha256,
                receipt.RiskReportSha256, receipt.MaxQuoteAgeMs, receipt.MaxPotentialUnits, receipt.ActionCount));
            if (rows.Count + receipt.BuySubmits.Length > 12)
                throw new InvalidDataException("This paper unit-cap window can show at most 12 recorded buy actions.");
            foreach (var row in receipt.BuySubmits)
            {
                string id = FormattableString.Invariant($"cap-{replay}-{row.Index}");
                string label = FormattableString.Invariant(
                    $"Replay {replay}, action {row.Index} {row.ActionId}/{row.OrderId} (quote line {row.QuoteLine}, seq {row.QuoteSequence})");
                string units = FormattableString.Invariant($"Requested {row.RequestedUnits}");
                if (row.Evaluation is not { } gate)
                {
                    rows.Add(new(id, label, null, "Not evaluated",
                        $"{units}. Earlier disposition: {row.Reason}."));
                    continue;
                }
                string math = FormattableString.Invariant(
                    $"{units}; held {gate.HeldBefore} + reserved {gate.ReservedBuyBefore}; cap {gate.Cap}");
                string outcome = gate.Passed
                    ? FormattableString.Invariant($"Paper accepted and reserved {row.ReservedBuyAfter}; no fill on this action.")
                    : "Paper rejected by potentialUnitCap; no fill on this action.";
                rows.Add(new(id, label, gate.Passed ? 100 : 0, gate.Passed ? "Pass" : "Block", $"{math}. {outcome}"));
            }
        }

        string context = "Recorded unit-cap verdicts from completed local paper replays. The Jev timeline and demo checks are separate. " +
            "Percentages are binary rule outcomes, not probabilities or permission to trade. Nothing is executed by this window.";
        if (rows.Count == 0) context += " No buy submits were recorded.";
        return new("RECORDED PAPER-SIMULATOR RULE | UNIT CAP (HISTORICAL)", context, sources.ToArray(), rows.ToArray());
    }
}
