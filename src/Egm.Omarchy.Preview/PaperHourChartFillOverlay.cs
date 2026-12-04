namespace Egm.Omarchy.Preview;

internal sealed partial class PaperHourMode
{
    private readonly ChartActivity? fillOverlay;

    private NativeWindowPlan WithRecordedFillMarkers(NativeWindowPlan frame,SymbolExplorer? explorer)
    {
        // Show checks the underlying immutable, *unadorned* real Chart.
        // The marked plot is sent only downstream to the existing renderer.
        var activity=fillOverlay!.Show(frame,explorer);
        if (activity.Handle.Scope.Key!=SymbolExplorer.TestKey)
        {
            Require(activity.Marks.Count==0);
            return frame;
        }

        var chart=frame.InitialWindows.Single(w=>w.Role=="explorer");
        Require(ReferenceEquals(activity.Plot,chart.RecordedQuotes));
        var lines=new HashSet<int>();
        var markers=new List<ArchivedQuoteMarker>(activity.Marks.Count);
        foreach(var m in activity.Marks)
        {
            Require(m.Key.ChartKey==SymbolExplorer.TestKey && m.Key.Cut>=activity.FirstCut &&
                m.Key.Cut<=activity.Handle.Cut && m.Key.PhysicalLine==m.Key.Cut+1 &&
                m.Key.NativeActionIndex>0 && m.Side is "buy" or "sell" &&
                lines.Add(m.Key.PhysicalLine) && activity.Plot is not null);
            markers.Add(new(m.Key.PhysicalLine,m.QuoteSequence,m.Price,m.X,m.Y,
                [m.Key.NativeActionIndex],m.Side=="buy"?1:0,m.Side=="sell"?1:0));
        }
        const string Legend="Diamonds mark simulated buys at Ask and sells at Bid.";
        string note=activity.Marks.Count==0
            ? $"\nRecorded simulated fills: none visible in this 60-cut window. {Legend}"
            : FormattableString.Invariant($"\nRecorded simulated fills in this 60-cut window: {markers.Count}. {Legend} ")
                + FormattableString.Invariant($"Last visible {activity.Marks[^1].Key.ActionId}, cut {activity.Marks[^1].Key.Cut}: {activity.Marks[^1].Label}");
        var request=FillRequestFor(activity);
        return frame with { InitialWindows = frame.InitialWindows.Select(w=>w.Role switch {
            "explorer" => w with {
                Body=w.Body+note, FillInspection=request,
                RecordedQuotes=markers.Count==0 ? w.RecordedQuotes : w.RecordedQuotes! with { ArchiveMarkers=markers.ToArray() }
            },
            "detail" when activity.Inspection is { } inspected => WithFillInspection(w,activity.Handle.Cut,inspected),
            _ => w
        }).ToArray() };
    }
}

