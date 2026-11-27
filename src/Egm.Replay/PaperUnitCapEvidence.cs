using System.Text;
using Egm.Snapshot;

namespace Egm.Replay;

internal static class PaperUnitCapEvidence
{
    internal static void Write(string quotes, string scenarioPath, string policyPath, int age,
        QuoteReplayReader reader, Stream destination)
    {
        var (scenario, policy) = RiskRehearsal.LoadPinned(quotes, scenarioPath, policyPath);
        using var buffer = new MemoryStream();
        var rows = new List<PaperUnitCapRow>();
        bool completed = false;
        using (var writer = new StreamWriter(buffer, new UTF8Encoding(false), leaveOpen: true))
        {
            var ledger = new RiskRehearsal(writer, policy.MaxPotentialUnits);
            foreach (var step in new PaperOrderProcessor(ledger, policy.MaxPotentialUnits).Walk(scenario, reader, age))
            {
                if (step is not { } evaluated) { completed = true; continue; }
                if (evaluated.Action is not { Type: "submit", Side: "buy", Units: int requested } action) continue;
                rows.Add(new(evaluated.Index, action.Line, evaluated.Audit.Quote.Sequence, action.Id, action.OrderId,
                    requested, evaluated.Outcome, evaluated.Reason, evaluated.UnitCap, evaluated.HeldAfter,
                    evaluated.ReservedBuyAfter, evaluated.Filled));
            }
        }
        if (!completed) throw new InvalidDataException("Paper unit-cap receipt requires replay completion.");
        var receipt = new PaperUnitCapReceipt(1, PaperUnitCapReceiptCodec.Kind, scenario.QuoteSha256,
            policy.ScenarioSha256, policy.PolicySha256, age, policy.MaxPotentialUnits,
            SnapshotCodec.Hash(buffer.GetBuffer().AsSpan(0, checked((int)buffer.Length))), scenario.Actions.Length, rows.ToArray());
        destination.Write(PaperUnitCapReceiptCodec.Encode(receipt));
    }
}
