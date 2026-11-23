using System.Text.Json;

namespace Egm.Replay;

internal sealed record PaperFill(string Id, string OrderId, string Side, int Units, decimal Price);

internal sealed record PaperOrder(string OrderId, string Side, int Original, int Filled, int Canceled,
    int Outstanding, string Lifecycle, bool CancelPending);

internal sealed class PaperLedger(TextWriter output)
{
    public void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
        int? originalIndex, PaperFill? fill, PaperOrder? order, int position)
    {
        Write(new
        {
            schemaVersion = 1, kind = "action", index, action.Line, quoteResult = audit.Result,
            action.Type, action.Id, action.OrderId, action.Side, action.Units, outcome, reason,
            originalIndex, fill, order, position
        });
    }

    public void Complete(PaperScenario scenario, int maxQuoteAgeMs, int actionCount, int fillCount,
        int position, string? workingOrderId, IEnumerable<PaperOrder> orders)
    {
        Write(new
        {
            schemaVersion = 1, kind = "complete", index = actionCount + 1, scenario.QuoteSha256,
            maxQuoteAgeMs, quoteCount = scenario.Quotes.Length, actionCount, fillCount, position,
            workingOrderId, orders = orders.OrderBy(order => order.OrderId, StringComparer.Ordinal)
        });
    }

    private void Write<T>(T record)
    {
        output.Write(JsonSerializer.Serialize(record, QuoteReplayReader.Json));
        output.Write('\n');
    }
}
