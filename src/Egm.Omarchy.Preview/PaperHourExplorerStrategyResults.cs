using System.Diagnostics;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed partial class PaperHourMode
{
    private const string GtkExplorerResults = "--gtk-paper-hour-explorer-strategy-results";
    private const string NativeExplorerResults = "--native-paper-hour-explorer-strategy-results";
    private const string ExplorerResultsScope = "\nPaper results are for TEST only; chart selection does not change the strategy.";

    private static (PaperHourMode Hour,SymbolExplorer Symbols) CaptureExplorerStrategyResults(Stream input)
    {
        const int max = HourReportLimit+OwnerReportLimit+SymbolExplorer.WitnessLimit;
        var bytes = new byte[max+1];
        int size = input.ReadAtLeast(bytes,bytes.Length,throwOnEndOfStream:false);
        Require(size is > 5 and <= max);
        return DecodeExplorerStrategyResults(bytes.AsSpan(0,size));
    }

    private static (PaperHourMode Hour,SymbolExplorer Symbols) DecodeExplorerStrategyResults(
        ReadOnlySpan<byte> triple, ReadOnlySpan<byte> advisory=default)
    {
        Require(triple.Length is > 5 and <= HourReportLimit+OwnerReportLimit+SymbolExplorer.WitnessLimit);
        int h = triple.IndexOf((byte)'\n')+1;
        Require(h is > 1 and <= HourReportLimit && h<triple.Length);
        var tail = triple[h..];
        int o = tail.IndexOf((byte)'\n')+1;
        Require(o is > 1 and <= OwnerReportLimit && o<tail.Length);
        var chart = tail[o..];
        Require(chart.Length is > 1 and <= SymbolExplorer.WitnessLimit &&
            chart.IndexOf((byte)'\n')==chart.Length-1 &&
            SnapshotCodec.Hash(triple[..h])==ReportSha && SnapshotCodec.Hash(tail[..o])==OwnerReportSha &&
            SnapshotCodec.Hash(chart)==SymbolExplorer.WitnessSha);
        var report=DecodeHour(triple[..h]);
        var hour=advisory.IsEmpty ? new PaperHourMode(report,tail[..o]) : new PaperHourMode(report,tail[..o],advisory);
        return (hour,SymbolExplorer.FromSessionWitness(chart,hour.origin));
    }

    private static int RunExplorerStrategyResults(string[] args)
    {
        bool authored=args[0] is GtkAuthoredAdvisory or NativeAuthoredAdvisory;
        bool gtk=args[0] is GtkExplorerResults or GtkAuthoredAdvisory;
        bool audit=!authored && !gtk && args.Length==3 && args[2]=="--decision-timeline";
        bool dark=args is [GtkAuthoredAdvisory, "--appearance", "dark"];
        if (gtk ? args.Length!=1 && !dark : (args.Length!=2 && !audit) || !SymbolExplorer.Keys.Contains(args[1],StringComparer.Ordinal))
            return 2;
        try
        {
            using var input=Console.OpenStandardInput();
            var (hour,symbols)=authored ? CaptureAuthoredAdvisory(input) : CaptureExplorerStrategyResults(input);
            if (gtk) return GtkDesktop.RunPaperHour(hour,symbols,dark);
            string key=args[1];
            Require(symbols.Select(key));
            string instrument=symbols.Catalog.Single(x=>x.Key==key).Symbol;
            using var output=Console.OpenStandardOutput();
            var play=new HourPlayback();
            play.Restart(0);
            for (int cut=0;cut<=HourPlayback.Last;cut++)
            {
                if (cut!=0) Require(play.Tick(cut*Stopwatch.Frequency*5L));
                var view=hour.View(play,symbols);
                var chart=view.InitialWindows.Single(w=>w.Role=="explorer");
                var paper=view.InitialWindows.Single(w=>w.Role=="paper");
                var plot=chart.RecordedQuotes;
                bool quoteAvailable=plot?.Segments.LastOrDefault()?.Points.LastOrDefault()?.Line==cut+1;
                if (authored)
                {
                    var detail=view.InitialWindows.Single(w=>w.Role=="detail");
                    if (key==SymbolExplorer.TestKey)
                        global::Preview.Emit(new { cut=play.Index,status=play.Status,key,instrument,quoteAvailable,
                            chart=chart.Body,paper=paper.Body,detail=detail.StreamDetail,forecast=detail.RecordedForecast,
                            nativeRule=detail.RecordedNativeRule,markers=plot?.ArchiveMarkers ?? [] },output);
                    else
                        global::Preview.Emit(new { cut=play.Index,status=play.Status,key,instrument,quoteAvailable,
                            chart=chart.Body,paper=paper.Body,detail=detail.StreamDetail,forecast=detail.RecordedForecast,
                            nativeRule=detail.RecordedNativeRule },output);
                }
                else if (audit)
                {
                    var detail=view.InitialWindows.Single(w=>w.Role=="detail").StreamDetail ??
                        throw new InvalidDataException("Missing recorded decision view.");
                    global::Preview.Emit(new { cut=play.Index,status=play.Status,key,instrument,quoteAvailable,
                        chart=chart.Body,paper=paper.Body,detail },output);
                }
                else global::Preview.Emit(new { cut=play.Index,status=play.Status,key,instrument,quoteAvailable,
                    chart=chart.Body,paper=paper.Body },output);
            }
            return 0;
        }
        catch (Exception e) when (e is IOException or InvalidDataException or UnauthorizedAccessException or JsonException or
            InvalidOperationException or ArgumentException or OverflowException or DllNotFoundException or EntryPointNotFoundException)
        {
            Console.Error.WriteLine(authored ?
                "Recorded TEST authored advisory refused: expected the exact four fixture receipts through EOF." :
                "Recorded Hour Explorer and strategy results refused: expected exact three native receipts through EOF.");
            return 1;
        }
    }
}

