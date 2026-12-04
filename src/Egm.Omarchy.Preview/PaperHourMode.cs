using System.Diagnostics;
using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed class HourPlayback
{
    internal const int Last = 720, Dwell = 5000;
    private static readonly long DwellTicks = checked(Stopwatch.Frequency * 5);
    internal int Index { get; private set; }
    internal string Status { get; private set; } = "Playing";
    private long next;

    internal void Restart(long now) { Index = 0; Status = "Playing"; next = checked(now + DwellTicks); }
    internal bool Pause()
    {
        if (Status != "Playing") return false;
        Status = "Paused"; return true;
    }
    internal bool Resume(long now)
    {
        if (Status != "Paused") return false;
        Status = "Playing"; next = checked(now + DwellTicks); return true;
    }
    internal bool Tick(long now)
    {
        if (Status != "Playing" || now < next) return false;
        Index++; next = checked(now + DwellTicks);
        if (Index == Last) Status = "Complete";
        return true;
    }
}

internal sealed partial class PaperHourMode
{
    private const string ReportSha = "0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0";
    private const string Scope = "SYNTHETIC PAPER TEST · no live quotes, Jev calls or orders";
    private const string ForecastScope = "Authored forecast, not live Jev or the cause of a paper decision.";
    private readonly HourReport report;
    private readonly string run;
    private readonly DateTimeOffset origin;
    private readonly int[] lastFillCut = new int[HourPlayback.Last+1];

    private sealed record Fill(string Id, string OrderId, string Side, int Units, decimal Price);
    private sealed record ActionState(int Index, string Id, string OrderId, string Type, string? Side, int? Units,
        string Outcome, string? Reason, PaperUnitCapEvaluation? Cap, Fill? Fill);
    private sealed record Work(string OrderId, string Side, int Original, int Filled, int Canceled,
        int Outstanding, string Lifecycle, bool CancelPending);
    private sealed record Forecast(string Status, long SourceMs, long DeadlineMs, long DisplayCutMs, long? ObserverMs, int[]? Ppm);
    private sealed record Cut(int Index, long ElapsedMs, string Instrument, long Sequence, string Regime,
        decimal? Bid, decimal? Ask, string QuoteStatus, string RawQuoteSha256, int Held, Work? Working,
        ActionState[] Actions, Forecast Forecast, bool Complete);
    private sealed record HourReport(int SchemaVersion, string Kind, bool SyntheticOnly, string Symbol,
        string Source, DateTimeOffset OriginUtc, string QuoteSha256, int AgeMs, int Cap, int StepMs,
        int DurationMs, bool NativeTerminal, int NativeActions, int NativeFills, bool ForecastInfluencedPaper, Cut[] Cuts);

    private PaperHourMode(HourReport report)
    {
        this.report = report;run = report.QuoteSha256; origin = report.OriginUtc;
        Require(report is { SchemaVersion:1, Kind:"sealedSyntheticPaperHour", SyntheticOnly:true, NativeTerminal:true,
            ForecastInfluencedPaper:false, Symbol:"TEST", Source:"synthetic-hour", StepMs:HourPlayback.Dwell, DurationMs:3_600_000 }
            && report.Cuts.Length == HourPlayback.Last + 1 && report.NativeActions > 20 && report.NativeFills > 0
            && report.AgeMs == 250 && report.Cap > 0 && origin.Offset == TimeSpan.Zero);
        var unique = new HashSet<string>(StringComparer.Ordinal);
        var acceptedFills = new HashSet<string>(StringComparer.Ordinal);
        int actions=0,fills=0,lastFill=-1;long sequence=0;
        foreach (var r in report.Cuts)
        {
            Require(r.Index == unique.Count && unique.Add(r.RawQuoteSha256) && r.Instrument == report.Symbol &&
                r.Sequence > sequence && r.ElapsedMs == r.Index * (long)HourPlayback.Dwell &&
                r.Complete == (r.Index == HourPlayback.Last) && r.Held >= 0);
            sequence=r.Sequence;
            if (r.QuoteStatus=="ready") Require(r.Bid is > 0 && r.Ask is > 0 && r.Bid <= r.Ask);
            else Require(r.Bid is null && r.Ask is null);
            var f=r.Forecast;
            Require(f.SourceMs==r.ElapsedMs && f.DeadlineMs==f.SourceMs+500 && f.DisplayCutMs==f.SourceMs+1000);
            if (f.Status=="authored")
                Require(r.QuoteStatus=="ready" && f.ObserverMs > f.SourceMs && f.ObserverMs < f.DeadlineMs &&
                    f.Ppm is { Length:3 } && f.Ppm.All(p=>p is >= 0 and <= 1_000_000) && f.Ppm.Sum()==1_000_000);
            else if (f.Status=="late")
                Require(r.QuoteStatus=="ready" && f.Ppm is null && f.ObserverMs >= f.DeadlineMs && f.ObserverMs <= f.DisplayCutMs);
            else Require(f.Ppm is null && f.ObserverMs is null &&
                (r.QuoteStatus=="ready" ? f.Status=="notAuthoredForCut" : f.Status=="quoteUnavailable"));
            foreach (var a in r.Actions)
            {
                Require(a.Index==++actions && (a.Fill is not null) == (a.Type=="fill" && a.Outcome=="accepted"));
                if (a.Fill is { } fill)
                {
                    fills++;
                    Require(acceptedFills.Add(fill.Id) && fill.Id==a.Id && fill.OrderId==a.OrderId && fill.Units==a.Units &&
                        r.QuoteStatus=="ready" && (fill.Side=="buy" ? fill.Price==r.Ask : fill.Side=="sell" && fill.Price==r.Bid));
                    lastFill=r.Index;
                }
            }
            lastFillCut[r.Index]=lastFill;
        }
        Require(actions==report.NativeActions && fills==report.NativeFills);
    }

    internal static bool IsMode(string? mode) => mode is "--gtk-paper-hour" or "--native-paper-hour-summary" or
        "--gtk-paper-hour-explorer" or "--native-paper-hour-explorer-summary" or
        "--native-paper-hour-owners-summary" or "--native-paper-hour-owner-cut" or GtkResults or NativeResults or GtkExplorerResults or NativeExplorerResults or GtkAuthoredAdvisory or NativeAuthoredAdvisory;

    internal static PaperHourMode Capture(string path)
    {
        var file=OmarchyPalette.ReadStableRegular(path,HourReportLimit);
        Require(SnapshotCodec.Hash(file)==ReportSha);
        return new(DecodeHour(file));
    }

    private static HourReport DecodeHour(ReadOnlySpan<byte> bytes) =>
        JsonSerializer.Deserialize<HourReport>(bytes,SnapshotCodec.Json) ?? throw new InvalidDataException();

    internal static int Run(string[] args)
    {
        string command=args[0];
        if (command is GtkResults or NativeResults) return RunStrategyResults(args);
        if (command is GtkExplorerResults or NativeExplorerResults or GtkAuthoredAdvisory or NativeAuthoredAdvisory)
            return RunExplorerStrategyResults(args);
        bool visibleExplorer=command=="--gtk-paper-hour-explorer";
        bool explorerRequest=visibleExplorer || command=="--native-paper-hour-explorer-summary";
        bool ownerCut=command=="--native-paper-hour-owner-cut";
        bool ownersRequest=ownerCut || command=="--native-paper-hour-owners-summary";
        if (args.Length!=(visibleExplorer || ownerCut?4:explorerRequest || ownersRequest?3:2)) return 2;
        int? cut=null;
        if(ownerCut)
        {
            if(!int.TryParse(args[3],NumberStyles.None,CultureInfo.InvariantCulture,out int index))return 2;
            cut=index;
        }
        try
        {
            var mode=Capture(args[1]);
            var sealedReport=mode.report;
            if(ownersRequest)
            {
                global::Preview.Emit(mode.DescribeOwners(args[2],cut),Console.OpenStandardOutput());
                return 0;
            }
            if (explorerRequest)
            {
                var explorer=SymbolExplorer.Capture(args[2],mode.origin,visibleExplorer?args[3]:null);
                if (visibleExplorer)
                {
                    int rc=GtkDesktop.RunPaperHour(mode,explorer);
                    if (rc!=0) return rc;
                    global::Preview.Emit(new { schemaVersion=1,kind="symbolExplorerPreferenceChanges",changes=explorer.Changes },
                        Console.OpenStandardOutput());
                }
                else global::Preview.Emit(new { schemaVersion=1,kind="paperHourExplorerValidated",syntheticOnly=true,
                    paperSymbol=sealedReport.Symbol,durationMs=sealedReport.DurationMs,cuts=sealedReport.Cuts.Length,
                    companionTracks=explorer.TrackCount,catalog=explorer.Catalog,nativeFills=sealedReport.NativeFills,
                    firstRecentlyTradedCut=Array.FindIndex(mode.lastFillCut,x=>x>=0) },Console.OpenStandardOutput());
                return 0;
            }
            if (command=="--gtk-paper-hour") return GtkDesktop.RunPaperHour(mode);
            global::Preview.Emit(new { schemaVersion=1,kind="paperHourValidated",syntheticOnly=true,symbol=sealedReport.Symbol,
                durationMs=sealedReport.DurationMs,cuts=sealedReport.Cuts.Length,nativeActions=sealedReport.NativeActions,
                nativeFills=sealedReport.NativeFills,nativeTerminal=true,actualElapsedPlaybackMeasured=false }, Console.OpenStandardOutput());
            return 0;
        }
        catch (Exception e) when (e is IOException or InvalidDataException or UnauthorizedAccessException or JsonException or
            InvalidOperationException or ArgumentException or OverflowException or DllNotFoundException or EntryPointNotFoundException)
        {
            Console.Error.WriteLine(ownersRequest?
                "Synthetic Hour owners refused: expected exact matching native EOF evidence." : explorerRequest?
                "Synthetic symbol Explorer refused: expected exact complete native evidence before GTK." :
                "Synthetic paper hour refused: expected exact complete native evidence before GTK.");return 1;
        }
    }

    internal int LatestNativeFill(HourPlayback play) => lastFillCut[play.Index];

    internal NativeWindowPlan View(HourPlayback play, SymbolExplorer? explorer=null)
    {
        var at=report.Cuts[play.Index];
        int n=play.Index;
        string elapsed=TimeSpan.FromMilliseconds(at.ElapsedMs).ToString(@"hh\:mm\:ss",CultureInfo.InvariantCulture);
        string status=$"{Scope}\n{play.Status} · {at.Instrument} · {elapsed} / 01:00:00";
        string quote=at.QuoteStatus=="ready"
            ? FormattableString.Invariant($"Bid {at.Bid:F2} · Ask {at.Ask:F2}")
            : $"Quote unavailable ({at.QuoteStatus}); no new price shown for this cut.";
        string time=origin.AddMilliseconds(at.ElapsedMs).ToString("HH:mm:ss",CultureInfo.InvariantCulture);
        string chart=$"{status}\n{at.Regime} · fixture {time} UTC\n{quote}\nBid solid/filled · Ask dashed/hollow · rolling synthetic chart";
        var last=at.Actions.LastOrDefault();
        string work=at.Working is { } w
            ? $"{w.OrderId} · {w.Side} · {w.Outstanding} remaining" + (w.CancelPending ? " · cancellation pending" : " · working")
            : "none";
        var cap=last?.Cap;
        var rule=cap is { } evaluated
            ? new RecordedNativeRule("Separate native paper rule: potential unit cap",evaluated.Passed?"Pass":"Block",
                $"Native cap is {report.Cap} units.",evaluated.Passed?100:0)
            : null;
        string happened=Decision(last,at,report.Cap);
        RecordedForecastData? forecastDoc;
        string forecast;
        if (authoredAdvisories is not null)
            (forecastDoc,forecast)=AuthoredForecast(at);
        else
        {
            var f=at.Forecast;
            forecast=at.Complete ? ForecastScope+" The recording ended; no current percentages." : f.Status switch
            {
                "authored"=>ForecastScope,
                "late"=>ForecastScope+" Received too late; no percentages.",
                "quoteUnavailable"=>ForecastScope+" No percentages at an unavailable quote.",
                _=>ForecastScope+" No forecast authored for this cut."
            };
            var forecastRows=!at.Complete && f.Ppm is { } ppm
                ? new[]{ "Target first", "Stop first", "Timeout" }.Select((name,i) =>
                    new RecordedForecastRow(i.ToString(CultureInfo.InvariantCulture),name,ppm[i],ppm[i]/10_000m,
                        (ppm[i]/10_000m).ToString("0.####",CultureInfo.InvariantCulture)+"%",ppm[i]/1_000_000d)).ToArray()
                : [];
            forecastDoc=new RecordedForecastData(f.Status,f.Ppm is null?"withheld":"validated",f.Ppm is null?f.Status:null,
                f.SourceMs,f.SourceMs,f.DeadlineMs,f.DisplayCutMs,f.ObserverMs,f.ObserverMs-f.SourceMs,f.DisplayCutMs-f.SourceMs,forecastRows);
        }
        string summary=$"Offline synthetic paper\n{status}\n{happened}\n{forecast}";
        int pending = at.Working is { Side:"buy" } buy ? buy.Outstanding : 0;
        string ledger=$"{status}\nHeld units: {at.Held}\nReserved buy units: {pending}\nWorking order: {work}\n" +
            (at.Complete ? "Replay complete; final recorded state, not a new action." : "Verified simulated order state at the selected quote.");
        string details=$"{summary}\n\nSelected run: {run}\nCut: {n+1}/{report.Cuts.Length}\n{quote}\n{ledger}";
        string timeline=explorer is not null && strategyResults is { } owned
            ? DecisionTimeline(owned.Cuts[n]) : "";
        var cursor=new PresentedCursor("syntheticSessionCut",run,"hour-v1",n,at.RawQuoteSha256);
        NativeWindow chartWindow=new("explorer","EGM | Explorer | OFFLINE",760,400,chart,
            RecordedQuotes:explorer is null || explorer.Selected==SymbolExplorer.TestKey ? Plot(n):null);
        if (explorer is not null) chartWindow=explorer.Project(chartWindow,play,origin,run);
        chartWindow=chartWindow with { Body=chartWindow.Body+QuoteReadout(chartWindow.RecordedQuotes,n) };
        var frame=new NativeWindowPlan(1,"omarchySyntheticPaperHour",run,cursor,false,
        [
            chartWindow,
            new("paper","EGM | Paper | OFFLINE",680,330,ledger+StrategyScoreboard(n)+(explorer is not null && strategyResults is not null ? ExplorerResultsScope : "")),
            new("detail","EGM | Detail | OFFLINE",780,420,details+timeline,RecordedForecast:forecastDoc,RecordedNativeRule:rule)
                { StreamDetail=new(summary+timeline,details+timeline) },
            new("liveDisabled","EGM | Live unavailable | OFFLINE",480,210,
                $"{status}\n\nLive view unavailable. Only this local synthetic recording is playing.")
        ]);
        return fillOverlay is null ? frame : WithRecordedFillMarkers(frame,explorer);
    }

    private static string QuoteReadout(RecordedQuotePlot? plot,int cut)
    {
        const string unavailable="unavailable";
        string spread=unavailable,change=unavailable;
        if (plot?.Segments is { Length:>0 } segments &&
            segments[^1].Points is { Length:>0 } points && points[^1].Line==cut+1)
        {
            var latest=points[^1];
            spread=(latest.Ask-latest.Bid).ToString("F2",CultureInfo.InvariantCulture);
            if (points.Length>1 && points[^2].Line==cut)
                change=(latest.Bid-points[^2].Bid).ToString("+0.00;-0.00;0.00",CultureInfo.InvariantCulture);
        }
        return $"\nRecorded spread: {spread} | Bid change vs. 5 s ago: {change}";
    }

    private static string Decision(ActionState? a,Cut c,int cap)
    {
        if (c.Complete) return "What happened? The synthetic session ended.\nWhy? Verified end of this recording; no further actions.";
        if (a is null) return "What happened? No new order action.\nWhy? This cut updates the recorded quote only.";
        if (a.Fill is { } f)
            return FormattableString.Invariant($"What happened? Simulated {f.Side} filled {f.Units} at {f.Price:F2}.\nWhy? The native paper fill was accepted at the executable quote side.");
        if (a.Reason=="potentialUnitCap")
            return $"What happened? The paper buy was blocked.\nWhy? It would exceed the {cap}-unit limit (0% Block).";
        if (a.Reason=="workingOrderExists")
            return "What happened? No new order.\nWhy? An earlier order is working; the unit cap was not evaluated.";
        if (a.Reason=="quoteNotReady")
            return $"What happened? Paper action refused.\nWhy? Quote not ready ({c.QuoteStatus}); the unit cap was not evaluated.";
        if (a.Type=="submit" && a.Outcome=="accepted")
            return $"What happened? The simulator opened a working {a.Side} order for {a.Units} units. Nothing filled.\nWhy? " +
                (a.Cap is { Passed:true } ? $"It fit the {cap}-unit limit (100% Pass)." : "The native simulator admitted this reducing order.");
        if (a.Type=="requestCancel" && a.Outcome=="accepted")
            return "What happened? Cancellation requested.\nWhy? It is still pending, and does not release the remaining order.";
        if (a.Type=="confirmCancel" && a.Outcome=="accepted")
            return "What happened? Cancellation confirmed.\nWhy? The native confirmation released only the remaining order units.";
        return $"What happened? Recorded paper action {a.Outcome}.\nWhy? {a.Reason ?? "Native evidence recorded this action."}";
    }

    private RecordedQuotePlot? Plot(int n)
    {
        int left=Math.Max(0,n-59);
        var kept=report.Cuts[left..(n+1)];
        var priced=kept.Where(c=>c.Bid is not null).ToArray();
        if (priced.Length==0) return null;
        decimal low=priced.Min(c=>c.Bid!.Value),high=priced.Max(c=>c.Ask!.Value);
        if (high==low) high=low+.01m;
        var segments=new List<RecordedQuoteSegment>();var active=new List<RecordedQuotePoint>();
        foreach (var c in kept)
        {
            if (c.Bid is null) { Finish();continue; }
            decimal x=n==left?.5m:(c.Index-left)/(decimal)(n-left);
            active.Add(new(c.Index+1,c.Sequence,c.Bid.Value,c.Ask!.Value,x,
                (high-c.Bid.Value)/(high-low),(high-c.Ask.Value)/(high-low)));
        }
        Finish();
        return new("verifiedRollingSyntheticHour",run,ReportSha,report.Source,report.Symbol,report.AgeMs,
            "fixture time","executable bid/ask","solid/filled","dashed/hollow",left+1,n+1,low,high,priced.Length,[],segments.ToArray());

        void Finish() { if (active.Count==0)return;segments.Add(new(active.ToArray()));active.Clear(); }
    }

    private static void Require(bool ok)
    {
        if(!ok) throw new InvalidDataException("Invalid exact native synthetic hour.");
    }
}
