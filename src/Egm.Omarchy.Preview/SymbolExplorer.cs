using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed class SymbolExplorer
{
    internal const string WitnessSha = "0fee5574cadc7be8ad3d64e7c0d6b35c531332fd9bcefbfd3fb58c1cc14b006f";
    internal const int WitnessLimit = 1 << 20;
    internal const string TestKey = "paper:test";
    private const string Source = "synthetic-explorer";
    internal const string Scope = "STOCK & CRYPTO EXPLORER · fictional TEST prices, no market connection";
    internal static readonly string[] Keys = [TestKey, "stock:aapl", "stock:msft", "crypto:btc-usd", "crypto:eth-usd"];
    internal sealed record Entry(string Key, string Symbol, string Name, string AssetClass);
    private sealed record Cut(int Index, long Sequence, string Result, decimal? Bid, decimal? Ask);
    private sealed record Track(string Key, string Symbol, string Name, string AssetClass, string QuoteSha256, Cut[] Cuts);
    private sealed record Document(int SchemaVersion,string Kind,bool SyntheticOnly,string Source,DateTimeOffset OriginUtc,
        int StepMs,int DurationMs,Track[] Tracks);
    private sealed record Preference(int SchemaVersion, string[] Keys, bool Persistent);
    internal sealed record PreferenceChange(string Key, bool Favorite);
    private readonly Track[] tracks;
    private readonly Entry[] catalog;
    private readonly HashSet<string> favorite;
    private readonly Dictionary<string,bool> mutations = new(StringComparer.Ordinal);
    private readonly bool persistent;
    internal string Selected { get; private set; } = TestKey;
    internal string Query { get; private set; } = "";
    internal bool ShowFavorites { get; private set; }

    private SymbolExplorer(Track[] tracks, Preference p)
    {
        this.tracks=tracks;
        catalog = [new(TestKey,"TEST","Paper demo instrument","paper"),
            .. tracks.Select(t=>new Entry(t.Key,t.Symbol,t.Name,t.AssetClass))];
        favorite = new(p.Keys,StringComparer.Ordinal);
        persistent=p.Persistent;
    }

    private static Track[] DecodeWitness(ReadOnlySpan<byte> bytes, DateTimeOffset origin)
    {
        Ensure(SnapshotCodec.Hash(bytes)==WitnessSha);
        var d=JsonSerializer.Deserialize<Document>(bytes,SnapshotCodec.Json) ?? throw new InvalidDataException();
        Ensure(d is { SchemaVersion:1,Kind:"sealedSyntheticSymbolExplorer",SyntheticOnly:true,Source:Source,
                StepMs:HourPlayback.Dwell,DurationMs:3_600_000 } && d.OriginUtc==origin && d.OriginUtc.Offset==TimeSpan.Zero &&
               d.Tracks.Length==Keys.Length-1);
        var digests=new HashSet<string>(StringComparer.Ordinal);
        for(int j=0;j<d.Tracks.Length;j++)
        {
            var t=d.Tracks[j];
            Ensure(t.Key==Keys[j+1] && t.Symbol.Length is >0 and <=12 && t.Name.Length is >0 and <=30 &&
                   t.AssetClass==(j<2?"stock":"crypto") && t.Cuts.Length==HourPlayback.Last+1 && digests.Add(t.QuoteSha256));
            long last=0;
            for(int i=0;i<t.Cuts.Length;i++)
            {
                var c=t.Cuts[i];
                Ensure(c.Index==i && c.Sequence>last);
                Ensure(c.Result=="ready" ? c.Bid is >0 && c.Ask is >0 && c.Bid<=c.Ask :
                    (c.Result is "sequenceGap" or "snapshotRequired" or "staleQuote" or "marketHalted") &&
                    c.Bid is null && c.Ask is null);
                last=c.Sequence;
            }
        }
        return d.Tracks;
    }

    internal static SymbolExplorer FromSessionWitness(ReadOnlySpan<byte> bytes, DateTimeOffset origin) =>
        new(DecodeWitness(bytes,origin),new Preference(1,[],false));

    internal static SymbolExplorer Capture(string path, DateTimeOffset origin, string? prefs)
    {
        var tracks=DecodeWitness(OmarchyPalette.ReadStableRegular(path,WitnessLimit),origin);
        var p=new Preference(1,[],false);
        if (prefs is not null)
        {
            var raw=OmarchyPalette.ReadStableRegular(prefs,1024);
            p=JsonSerializer.Deserialize<Preference>(raw,SnapshotCodec.Json) ?? throw new InvalidDataException();
            Ensure(p is { SchemaVersion:1,Keys.Length:<=5 } &&
                   p.Keys.Distinct(StringComparer.Ordinal).Count()==p.Keys.Length &&
                   p.Keys.All(k=>Keys.Contains(k,StringComparer.Ordinal)));
        }
        return new SymbolExplorer(tracks,p);
    }

    private static void Ensure(bool condition)
    {
        if (!condition) throw new InvalidDataException("Expected exact bounded synthetic Explorer evidence.");
    }

    internal void Search(string query) => Query=query.Length>40 ? query[..40].Trim() : query.Trim();
    internal void FilterFavorites() => ShowFavorites=!ShowFavorites;
    internal Entry[] Results() => catalog.Where(x=>(!ShowFavorites || favorite.Contains(x.Key)) &&
        (x.Symbol.Contains(Query.Replace('/','-'),StringComparison.OrdinalIgnoreCase) || x.Name.Contains(Query,StringComparison.OrdinalIgnoreCase) ||
         x.AssetClass.Contains(Query,StringComparison.OrdinalIgnoreCase))).ToArray();
    internal bool Select(string key, bool fromRecent = false)
    {
        if (!(fromRecent ? key==TestKey : Results().Any(p=>p.Key==key))) return false;
        Selected=key;return true;
    }

    internal void ToggleFavorite()
    {
        bool next=favorite.Add(Selected);
        if (!next) favorite.Remove(Selected);
        if (persistent) mutations[Selected]=next;
    }

    internal string Row(Entry e) => $"{e.Symbol} · {e.Name} · {e.AssetClass}" + (favorite.Contains(e.Key)?" · favorite":"");
    internal string FavoriteButton => (favorite.Contains(Selected)?"Remove favorite":"Add favorite") +
        (persistent?" (saves on close)":" (this session)");
    internal string FilterButton => ShowFavorites?"Show all symbols":"Show favorites";
    internal PreferenceChange[] Changes => Keys.Where(mutations.ContainsKey).Select(k=>new PreferenceChange(k,mutations[k])).ToArray();
    internal int TrackCount => tracks.Length;
    internal Entry[] Catalog => catalog;

    internal sealed record CompanionChart(string Source, string Instrument, string ReceiptSha256,
        string CurrentQuoteStatus, PaperHourMode.ChartPointEvidence[] ReadyPoints);

    // Identity and bounded Ready observations from the already validated
    // selected companion. No new plot, receipt, preference read or shared-tape alias.
    internal CompanionChart DescribeSelectedCompanion(int cut, int left)
    {
        Ensure(Selected != TestKey && cut >= left && left >= 0 && cut <= HourPlayback.Last);
        var t = tracks.Single(track => track.Key == Selected);
        var ready = t.Cuts[left..(cut + 1)].Where(row => row.Result == "ready")
            .Select(row => new PaperHourMode.ChartPointEvidence(row.Index, row.Sequence, row.Bid!.Value, row.Ask!.Value))
            .ToArray();
        return new(Source, t.Symbol, t.QuoteSha256, t.Cuts[cut].Result, ready);
    }

    internal NativeWindow Project(NativeWindow baseline, HourPlayback play, DateTimeOffset origin, string run)
    {
        if (Selected==TestKey)
            return baseline with { Body=Scope+"\nChart selection: TEST · paper demo instrument\n"+baseline.Body };
        var t=tracks.Single(x=>x.Key==Selected);
        var n=play.Index;var c=t.Cuts[n];
        string elapsed=TimeSpan.FromMilliseconds(n*(long)HourPlayback.Dwell).ToString(@"hh\:mm\:ss",CultureInfo.InvariantCulture);
        string value=c.Bid is { } bid
            ? FormattableString.Invariant($"Fictional bid {bid:F2} · ask {c.Ask:F2}")
            : $"No quote at this cut ({c.Result}). Do not carry forward a prior price.";
        string stamp=origin.AddMilliseconds(n*(long)HourPlayback.Dwell).ToString("HH:mm:ss",CultureInfo.InvariantCulture);
        return baseline with { Body=$"{Scope}\n{play.Status} · {t.Symbol} · {elapsed} / 01:00:00\n" +
            $"{t.Name} · {t.AssetClass} · fixture {stamp} UTC\n{value}\nBid solid/filled · Ask dashed/hollow · 60-cut chart",
            RecordedQuotes=Plot(t,n,run) };
    }

    private static RecordedQuotePlot? Plot(Track t, int n, string run)
    {
        int left=Math.Max(0,n-59);
        var kept=t.Cuts[left..(n+1)];
        var ready=kept.Where(x=>x.Bid is not null).ToArray();
        if (ready.Length==0) return null;
        decimal low=ready.Min(x=>x.Bid!.Value),high=ready.Max(x=>x.Ask!.Value);
        if (high==low) high=low+.01m;
        List<RecordedQuoteSegment> segments=[];
        List<RecordedQuotePoint> dots=[];
        foreach (var c in kept)
        {
            if (c.Bid is null) { Flush();continue; }
            decimal x=n==left?.5m:(c.Index-left)/(decimal)(n-left);
            dots.Add(new(c.Index+1,c.Sequence,c.Bid.Value,c.Ask!.Value,x,
                (high-c.Bid.Value)/(high-low),(high-c.Ask.Value)/(high-low)));
        }
        Flush();
        return new("verifiedExplorerFictionalTrack",run,t.QuoteSha256,Source,t.Symbol,250,
            "fixture time","fictional bid/ask","solid/filled","dashed/hollow",left+1,n+1,low,high,ready.Length,[],segments.ToArray());
        void Flush() { if (dots.Count!=0) { segments.Add(new(dots.ToArray()));dots.Clear(); } }
    }
}
