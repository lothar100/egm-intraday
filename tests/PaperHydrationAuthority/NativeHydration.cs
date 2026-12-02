namespace Egm.Replay;

// The linked local store depends on this refusal type. This fixture has no
// access to, and does not compile, the old fenced-paper dispatch route.
internal sealed class SyntheticFencedPaperRefusal(string message) : IOException(message);

internal sealed record NativePaperBook(PaperEntryControl Control, int Position, string? WorkingId, int FillCount,
    PaperOrder[] Orders, (PaperAction Action, int Index)[] Seen);

internal sealed partial class PaperOrderProcessor
{
    internal NativePaperBook CaptureHydrationFixture() =>
        new(entryControl, position, workingOrderId, fillCount,
            orders.Values.OrderBy(o => o.OrderId, StringComparer.Ordinal).ToArray(),
            seen.Values.OrderBy(o => o.Index).ToArray());

    internal static PaperOrderProcessor RestoreHydrationFixture(PaperLedger ledger, int cap, NativePaperBook checkedBook)
    {
        var processor = new PaperOrderProcessor(ledger, cap)
        {
            entryControl = checkedBook.Control,
            position = checkedBook.Position,
            workingOrderId = checkedBook.WorkingId,
            fillCount = checkedBook.FillCount
        };
        foreach (var row in checkedBook.Orders)
            processor.orders.Add(row.OrderId, row);
        foreach (var (action, index) in checkedBook.Seen)
            processor.seen.Add((action.Operator, action.Id), (action, index));
        return processor;
    }
}
