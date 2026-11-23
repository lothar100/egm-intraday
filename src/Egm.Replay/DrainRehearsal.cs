
namespace Egm.Replay;

internal sealed class DrainRehearsal(TextWriter output, int cap, int afterActions) : RiskRehearsal(output, cap)
{
    public DrainBoundary Boundary => new(afterActions, Started);

    private void Started(string disposition, PaperOrder? working, int position) =>
        WriteState("drainStarted", disposition, working, position);

    public override void Complete(PaperScenario scenario, int maxQuoteAgeMs, int actionCount, int fillCount,
        int position, string? workingOrderId, IEnumerable<PaperOrder> orders)
    {
        base.Complete(scenario, maxQuoteAgeMs, actionCount, fillCount, position, workingOrderId, orders);
        var working = workingOrderId is null ? null : orders.Single(order => order.OrderId == workingOrderId);
        WriteState("drainComplete", position == 0 && working is null ? "flatNoWorkingOrder" : "unresolvedExposure",
            working, position);
    }

    private void WriteState(string kind, string disposition, PaperOrder? working, int position)
    {
        var exposure = Exposure(position, working);
        Write(new
        {
            schemaVersion = 1, kind, afterActions, disposition, workingOrderId = working?.OrderId,
            workingSide = working?.Side, workingOutstanding = working?.Outstanding ?? 0,
            cancelPending = working?.CancelPending ?? false, heldUnits = position,
            exposure.ContingentBuyUnits, exposure.PotentialUnits
        });
    }
}
