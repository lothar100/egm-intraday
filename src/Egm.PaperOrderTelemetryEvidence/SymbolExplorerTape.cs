using Egm.Replay;
using System.Text.Json;

// These are fictional test tracks, not recordings of these listed assets.
internal static class SymbolExplorerTape
{
    internal const int MaxBytes = 1 << 20;
    private const string Source = "synthetic-explorer";
    private const int Last = 720, StepMs = 5000, AgeMs = 250;
    private static readonly DateTimeOffset Origin = new(2026, 1, 5, 14, 30, 0, TimeSpan.Zero);
    private sealed record Instrument(string Key, string Symbol, string Name, string AssetClass, int Base, int Seed);
    private sealed record Mark(int Index, long Sequence, QuoteResult Result, decimal? Bid, decimal? Ask);
    private sealed record Track(string Key, string Symbol, string Name, string AssetClass, string QuoteSha256, Mark[] Cuts);
    private static readonly Instrument[] Catalog =
    [
        new("stock:aapl", "AAPL", "Apple", "stock", 16_000, 3),
        new("stock:msft", "MSFT", "Microsoft", "stock", 36_500, 7),
        new("crypto:btc-usd", "BTC-USD", "Bitcoin", "crypto", 5_100_000, 11),
        new("crypto:eth-usd", "ETH-USD", "Ethereum", "crypto", 305_000, 13),
    ];

    private static QuoteEvent Quote(Instrument symbol, int i)
    {
        var receipt = Origin.AddMilliseconds(i * (long)StepMs);
        int seed = symbol.Seed, gap = 248 + seed, halt = 363 + seed;
        int trend = ((i + seed * 7) / 64) % 2 == 0 ? i % 64 : 64 - i % 64;
        int center = symbol.Base + trend * (seed + 2) + ((i * (seed + 29) + i / 9) % 17) * seed +
            (i / 90 % 4 - 1) * seed * 11;
        int width = 2 + i % 5 + seed;
        bool snapshot = i == 0 || i == gap + 2 || i == halt + 4 || i % 41 == 0;
        var market = i >= halt && i < halt + 4 ? MarketStatus.Halted : MarketStatus.Open;
        bool stale = i == 175 + seed || i == 491 - seed;
        return new(1,Source,symbol.Symbol,i+1+(i>=gap?1:0),snapshot?QuoteKind.Snapshot:QuoteKind.Update,
            receipt.AddMilliseconds(stale?-625:-21),receipt,(center-width)/100m,(center+width)/100m,market);
    }

    internal static void Write(Stream output)
    {
        var tracks = Catalog.Select(symbol =>
        {
            string[] raw = Enumerable.Range(0,Last+1).Select(i=>JsonSerializer.Serialize(Quote(symbol,i),QuoteReplayReader.Json)).ToArray();
            var bytes = System.Text.Encoding.UTF8.GetBytes(string.Join('\n',raw)+'\n');
            Mark[] cuts = new QuoteReplayReader(AgeMs).Read(raw).Select((q,i)=>
            {
                if (q.Line!=i+1 || q.Quote.Instrument!=symbol.Symbol || q.Quote.Source!=Source ||
                    q.Quote.ReceivedAtUtc!=Origin.AddMilliseconds(i*(long)StepMs))
                    throw new InvalidDataException("Misaligned synthetic symbol receipt.");
                return new Mark(i,q.Quote.Sequence,q.Result,q.EntryDataReady?q.Quote.Bid:null,q.EntryDataReady?q.Quote.Ask:null);
            }).ToArray();
            if (cuts.Length!=Last+1) throw new InvalidDataException("Incomplete symbol track.");
            return new Track(symbol.Key,symbol.Symbol,symbol.Name,symbol.AssetClass,PinnedSyntheticInput.Hash(bytes),cuts);
        }).ToArray();
        var payload = JsonSerializer.SerializeToUtf8Bytes(new { schemaVersion=1,kind="sealedSyntheticSymbolExplorer",
            syntheticOnly=true,source=Source,originUtc=Origin,stepMs=StepMs,durationMs=Last*StepMs,tracks },QuoteReplayReader.Json);
        if (payload.Length>=MaxBytes) throw new InvalidDataException("Synthetic symbol tracks exceed the envelope limit.");
        output.Write(payload);output.WriteByte((byte)'\n');
    }
}
