using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed partial class PaperHourMode
{
    private const string GtkAuthoredAdvisory="--gtk-paper-hour-authored-advisory";
    private const string NativeAuthoredAdvisory="--native-paper-hour-authored-advisory";
    private const string AdvisorySha="b9350d97b69ec9dc438cf6e4e65f0168047d58edc91a605ee9e56435ffbd4ab7";
    private const int AdvisoryLimit=32<<10, AdvisoryBytes=9124, BodyLimit=1<<10;
    private const string Recipe="test-hour-authored-advisory-r1", Artifact="fictional-local-choice-r1";
    private const string Domain="egm:test-hour-advisory-snapshot:r1";
    private const string AdvisoryScope="Authored TEST outcome distribution (fictional). "
        +"No model or provider call. Not market odds or a paper decision.";
    private static readonly string[] OutcomeIds=["targetFirst","stopFirst","timeout"];
    private static readonly string[] OutcomeLabels=["Target first","Stop first","Timeout"];
    private readonly Dictionary<int,AdvisoryCase>? authoredAdvisories;

    private sealed record AdvisoryCapture(long ObserverReceivedAtMs,string RawPayload);
    private sealed record AdvisoryCase(int CutIndex,string RawQuoteSha256,string RequestId,string SnapshotSha256,
        long SourceAvailableAtMs,long IssuedAtMs,long DeadlineAtMs,long DisplayAtMs,AdvisoryCapture? Capture);
    private sealed record AdvisoryWire(int SchemaVersion,string Kind,bool SyntheticOnly,bool TradingAuthority,
        string Instrument,string Recipe,string ResponseArtifact,string HourReceiptSha256,string OwnerReceiptSha256,
        string ExplorerReceiptSha256,string RunId,string OwnerRunId,DateTimeOffset OriginUtc,int StepMs,int DurationMs,
        string[] OutcomeIds,AdvisoryCase[] Cases);

    private PaperHourMode(HourReport hour,ReadOnlySpan<byte> owners,ReadOnlySpan<byte> advisory) : this(hour,owners)
    {
        authoredAdvisories=DecodeAdvisories(advisory);
        fillOverlay=new(this,strategyResults!);
    }

    private static (PaperHourMode Hour,SymbolExplorer Symbols) CaptureAuthoredAdvisory(Stream input)
    {
        const int limit=HourReportLimit+OwnerReportLimit+SymbolExplorer.WitnessLimit+AdvisoryLimit;
        var bytes=new byte[limit+1];
        int size=input.ReadAtLeast(bytes,bytes.Length,throwOnEndOfStream:false);
        Require(size is > AdvisoryBytes and <= limit);
        var all=bytes.AsSpan(0,size);
        Require(all[^1]=='\n');
        int boundary=all[..^1].LastIndexOf((byte)'\n')+1;
        Require(boundary>0 && size-boundary==AdvisoryBytes && SnapshotCodec.Hash(all[boundary..])==AdvisorySha);
        return DecodeExplorerStrategyResults(all[..boundary],all[boundary..]);
    }

    private Dictionary<int,AdvisoryCase> DecodeAdvisories(ReadOnlySpan<byte> data)
    {
        var d=JsonSerializer.Deserialize<AdvisoryWire>(data,SnapshotCodec.Json) ?? throw new InvalidDataException();
        Require(d is { SchemaVersion:1,Kind:"sealedTestHourAuthoredAdvisory",SyntheticOnly:true,TradingAuthority:false,
            Instrument:"TEST",Recipe:Recipe,ResponseArtifact:Artifact,HourReceiptSha256:ReportSha,
            OwnerReceiptSha256:OwnerReportSha,ExplorerReceiptSha256:SymbolExplorer.WitnessSha,Cases.Length:10 } &&
            d.RunId==run && d.OwnerRunId==strategyResults!.RunId && d.OriginUtc==origin && d.OriginUtc.Offset==TimeSpan.Zero &&
            d.StepMs==report.StepMs && d.DurationMs==report.DurationMs && d.OutcomeIds.SequenceEqual(OutcomeIds,StringComparer.Ordinal));
        var result=new Dictionary<int,AdvisoryCase>();
        int previous=-1;
        foreach(var a in d.Cases)
        {
            Require(a.CutIndex>previous && a.CutIndex<HourPlayback.Last);
            previous=a.CutIndex;
            var cut=report.Cuts[a.CutIndex];
            long t=cut.ElapsedMs;
            string id=FormattableString.Invariant($"test-hour-choice-{a.CutIndex:D3}");
            string snapshot=SnapshotCodec.Hash(Encoding.ASCII.GetBytes(FormattableString.Invariant(
                $"{Domain}\n{run}\n{a.CutIndex}\n{cut.RawQuoteSha256}\n{t}\n{id}\n")));
            Require(cut.QuoteStatus=="ready" && !cut.Complete && a.RawQuoteSha256==cut.RawQuoteSha256 && a.RequestId==id &&
                a.SnapshotSha256==snapshot && a.SourceAvailableAtMs==t && a.IssuedAtMs==t+40 &&
                a.DeadlineAtMs==t+500 && a.DisplayAtMs==t+1000 &&
                (a.Capture is null || a.Capture.ObserverReceivedAtMs>=t && a.Capture.ObserverReceivedAtMs<t+HourPlayback.Dwell));
            result.Add(a.CutIndex,a);
        }
        return result;
    }

    private (RecordedForecastData? Forecast,string Text) AuthoredForecast(Cut cut)
    {
        if (!authoredAdvisories!.TryGetValue(cut.Index,out var a))
            return (null,AdvisoryScope+(cut.Complete ? " No current advisory; the recording ended."
                : cut.QuoteStatus!="ready" ? " No authored advisory at this unavailable TEST quote."
                : " No authored advisory request at this cut."));

        var data=VisibleAdvisory(a,run,static body=>JsonDocument.Parse(body));
        string verdict=data.AbstainReason switch
        {
            null => " Recorded outcome bars; fixture clocks only.",
            "notObservedAtAsOf" => " No response observed by the display cut. No outcome bars.",
            "receiptBeforeRequest" => " Response preceded the authored request. No outcome bars.",
            "lateReceipt" => " Response reached or missed the exclusive deadline. No outcome bars.",
            "identityMismatch" => " Response did not match this TEST request. No outcome bars.",
            "invalidDistribution" => " Invalid authored outcome distribution. No outcome bars.",
            "invalidPayload" => " Invalid authored response. No outcome bars.",
            _ => throw new InvalidDataException("Unexpected authored advisory status.")
        };
        return (data,AdvisoryScope+verdict);
    }

    // Inner parser is invoked only after visibility, timing and length checks.
    // Production supplies a fixed local JSON parser; no caller supplies a decoder.
    private static RecordedForecastData VisibleAdvisory(AdvisoryCase a,string run,Func<string,JsonDocument> parse)
    {
        var capture=a.Capture;
        if (capture is null || capture.ObserverReceivedAtMs>a.DisplayAtMs)
            return Withheld("notObservedAtAsOf","not-observed",null);
        long arrival=capture.ObserverReceivedAtMs;
        if (arrival<a.IssuedAtMs) return Withheld("receiptBeforeRequest","not-validated",arrival);
        if (arrival>=a.DeadlineAtMs) return Withheld("lateReceipt","not-validated",arrival);
        if (capture.RawPayload is not { } raw || Encoding.UTF8.GetByteCount(raw) is < 1 or > BodyLimit)
            return Withheld("invalidPayload","invalid",arrival);
        try
        {
            using var doc=parse(raw);
            var body=doc.RootElement;
            if (!ExactObject(body,["schemaVersion","kind","instrument","artifact","requestId","runId","cutIndex",
                    "rawQuoteSha256","snapshotSha256","distributionPpm"]) ||
                !ExactInteger(body.GetProperty("schemaVersion"),out int version) || version!=1 ||
                !ExactInteger(body.GetProperty("cutIndex"),out int cut) || !Text(body,"kind","fictionalChoiceResponse"))
                return Withheld("invalidPayload","invalid",arrival);
            if (!Text(body,"instrument","TEST") || !Text(body,"artifact",Artifact) || !Text(body,"requestId",a.RequestId) ||
                !Text(body,"runId",run) || cut!=a.CutIndex || !Text(body,"rawQuoteSha256",a.RawQuoteSha256) ||
                !Text(body,"snapshotSha256",a.SnapshotSha256))
                return Withheld("identityMismatch","invalid",arrival);

            var outcome=body.GetProperty("distributionPpm");
            var rows=new RecordedForecastRow[OutcomeIds.Length];
            if (!ExactObject(outcome,OutcomeIds)) return Withheld("invalidDistribution","invalid",arrival);
            int total=0;
            for(int i=0;i<OutcomeIds.Length;i++)
            {
                if (!ExactInteger(outcome.GetProperty(OutcomeIds[i]),out int ppm) || ppm>1_000_000)
                    return Withheld("invalidDistribution","invalid",arrival);
                total+=ppm;
                decimal percent=ppm/10_000m;
                rows[i]=new(OutcomeIds[i],OutcomeLabels[i],ppm,percent,
                    percent.ToString("0.####",CultureInfo.InvariantCulture)+"%",ppm/1_000_000d);
            }
            return total==1_000_000 ? new("eligibleSyntheticEvidence","valid",null,a.SourceAvailableAtMs,a.IssuedAtMs,
                a.DeadlineAtMs,a.DisplayAtMs,arrival,null,null,rows) : Withheld("invalidDistribution","invalid",arrival);
        }
        catch(JsonException) { return Withheld("invalidPayload","invalid",arrival); }

        RecordedForecastData Withheld(string reason,string state,long? observed) =>
            new("abstain",state,reason,a.SourceAvailableAtMs,a.IssuedAtMs,a.DeadlineAtMs,a.DisplayAtMs,observed,null,null,[]);
    }

    private static bool ExactObject(JsonElement value,string[] keys)
    {
        if (value.ValueKind!=JsonValueKind.Object) return false;
        var seen=new HashSet<string>(StringComparer.Ordinal);
        return value.EnumerateObject().All(p=>keys.Contains(p.Name,StringComparer.Ordinal) && seen.Add(p.Name))
            && seen.Count==keys.Length;
    }

    private static bool ExactInteger(JsonElement value,out int integer)
    {
        integer=0;
        return value.ValueKind==JsonValueKind.Number && value.GetRawText().All(char.IsAsciiDigit)
            && value.TryGetInt32(out integer);
    }

    private static bool Text(JsonElement obj,string property,string expected)
    {
        var value=obj.GetProperty(property);
        return value.ValueKind==JsonValueKind.String && value.GetString()==expected;
    }
}

