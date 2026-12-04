namespace Egm.Omarchy.Preview;

internal sealed partial class PaperHourMode
{
    // A presented-frame operation, not an order, a transport token, or a CLI ID.
    internal sealed record FillInspectionRequest(ChartFrameHandle Handle,ChartEventKey Key,bool Clear);
    internal bool HasFillInspector => fillOverlay is not null;

    private static FillInspectionRequest? FillRequestFor(ChartActivityFrame view)
    {
        if (view.Marks.Count==0) return null;
        if (view.Inspection?.Fill is { } selected)
            return new(view.Handle,selected.Key,true);
        return new(view.Handle,view.Marks[^1].Key,false);
    }

    internal bool ApplyFillInspection(FillInspectionRequest request)
    {
        var overlay=fillOverlay;
        if (overlay?.Current is not { } current || !ReferenceEquals(current.Handle,request.Handle) ||
            current.Handle.Scope.Key!=SymbolExplorer.TestKey)
            return false;
        return request.Clear ? overlay.TryClearSelection(request.Handle,request.Key) :
            current.Inspection is null && current.Marks.Count>0 && current.Marks[^1].Key==request.Key &&
            overlay.TrySelect(request.Handle,request.Key);
    }

    private static NativeWindow WithFillInspection(NativeWindow window,int cut,ChartEventInspection inspected)
    {
        var fill=inspected.Fill ?? throw new InvalidDataException("An inspection must select a real recorded fill.");
        var order=inspected.AcceptedOrder ?? throw new InvalidDataException("A recorded fill must have its owned order.");
        var detail=window.StreamDetail ?? throw new InvalidDataException("Missing current Detail for recorded fill inspection.");
        string owner=fill.Key.Owner switch
        {
            "momentum"=>"Momentum Watch",
            "range"=>"Range Guard",
            _=>throw new InvalidDataException("Unknown recorded fill owner.")
        };
        string summary=$"\n\nInspecting recorded fill {fill.Key.ActionId} ({owner}).";
        string history=string.Join("\n",order.History.Select(step=>
            FormattableString.Invariant($"Cut {step.Key.Cut} {step.Key.ActionId}: {OrderStep(step.Kind)}")+
            (step.EarlierThanPlot?" (before the visible chart window)":"")));
        string body=summary+FormattableString.Invariant(
            $"\nHistorical simulated {fill.Side} {fill.Units} at {fill.ExecutableSide} {fill.Price:F2} (synthetic quote units), cut {fill.Key.Cut}.")+
            FormattableString.Invariant($"\nSelected order {order.Target.OrderId} through displayed cut {cut}: {OrderStatus(order.State)}.")+
            $"\nSelected order working: {Working(order.TargetWorking)}."+
            $"\nDisplayed book working (may be a different order): {Working(inspected.DisplayBook.Working)}."+
            $"\nSelected order history through this cut:\n{history}";
        return window with { Body=window.Body+body, StreamDetail=detail with {
            Summary=detail.Summary+summary,TechnicalBody=detail.TechnicalBody+body
        } };

        static string Working(ChartWork? work)=>work is null ? "none" :
            FormattableString.Invariant($"{work.OrderId}, {work.Side}, {work.Leaves} remaining")+
            (work.CancelPending?" (cancel pending)":"");

        static string OrderStatus(string state)=>state switch
        {
            "working"=>"working",
            "cancelPending"=>"cancel pending",
            "canceled"=>"canceled",
            "filled"=>"filled",
            _=>throw new InvalidDataException("Unknown recorded order state.")
        };

        static string OrderStep(string kind)=>kind switch
        {
            "submitAccepted"=>"order opened",
            "cancelRequested"=>"cancellation requested",
            "cancelConfirmed"=>"cancellation confirmed",
            "acceptedFill"=>"simulated fill accepted",
            _=>throw new InvalidDataException("Unknown recorded order history step.")
        };
    }
}

