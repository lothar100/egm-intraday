using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

internal static class PaperSessionRecap
{
    internal static void Write(string quotes, string scenarioPath, string ledger, int maxAge,
        QuoteReplayReader reader, Stream output)
    {
        using var saved = PaperLedgerInput.OpenSnapshot(ledger);
        var scenario = PaperScenario.Load(quotes, scenarioPath);
        var gates = new SortedDictionary<string, int>(StringComparer.Ordinal);
        var projection = new Capture();
        PaperLedgerVerification.ReproduceAndVerify(saved, scenario, maxAge, reader,
            sink => new RecapLedger(sink, projection), audit =>
            {
                var gate = Name(audit.Result);
                gates[gate] = gates.GetValueOrDefault(gate) + 1;
            });
        var raw = saved.GetBuffer().AsSpan(0, checked((int)saved.Length));
        var fills = projection.Fills.ToArray();
        var recap = new PaperRecap(1, PaperRecapCodec.Kind, scenario.QuoteSha256, scenario.ScenarioSha256!,
            SnapshotCodec.Hash(raw), raw.Length, maxAge, scenario.Quotes.Length, scenario.Actions.Length,
            projection.PositionUnits, projection.Working, PaperRecapCodec.Cash(fills),
            gates.Select(p => new RecapCount(p.Key, p.Value)).ToArray(), fills, projection.Rejections.ToArray());
        output.Write(PaperRecapCodec.Encode(recap));
    }

    private static string Name(QuoteResult result) => JsonNamingPolicy.CamelCase.ConvertName(result.ToString());

    private sealed class Capture
    {
        internal List<RecapFill> Fills { get; } = [];
        internal List<RecapRejection> Rejections { get; } = [];
        internal int PositionUnits { get; set; }
        internal RecapWorkingOrder? Working { get; set; }
    }

    private sealed class RecapLedger(TextWriter sink, Capture recap) : PaperLedger(sink)
    {
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            base.Action(index, action, audit, outcome, reason, originalIndex, fill, order, workingOrder, position);
            if (fill is not null)
                recap.Fills.Add(new(index, audit.Line, fill.Id, fill.OrderId, fill.Side, fill.Units,
                    PaperMoney.Format(PaperMoney.Scaled(fill.Price))));
            if (outcome == "rejected")
                recap.Rejections.Add(new(index, audit.Line, action.Type, reason!, Name(audit.Result)));
        }

        public override void Complete(PaperScenario scenario, int maxQuoteAgeMs, int actionCount, int fillCount,
            int position, string? workingOrderId, IEnumerable<PaperOrder> orders)
        {
            base.Complete(scenario, maxQuoteAgeMs, actionCount, fillCount, position, workingOrderId, orders);
            recap.PositionUnits = position;
            if (workingOrderId is not null)
            {
                var order = orders.Single(o => o.OrderId == workingOrderId);
                recap.Working = new(order.OrderId, order.Side, order.Outstanding, order.CancelPending);
            }
        }
    }
}
