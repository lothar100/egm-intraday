using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Egm.Replay;

namespace Egm.NativeUniverseEvidence;

internal static partial class Study
{
    private const string Domain = "egm-synthetic-point-in-time-universe-v1";
    private const string Version = "universe-contract-1";
    private const string Origin = "2032-04-12T15:00:00.0000000Z";
    private const string Refusal = "Invalid sealed synthetic point-in-time universe evidence.";
    private const string ContractPin = "6223b5a6a9caf0b0986cee6dccdf7bbe541eeb99cff37a58791de4990e8ec435";
    private const string OpeningPin = "468a7c6c8b488f8f54db92874dd093eaa15a9e11520c2ba50edeb2a935020b2a";
    private const int CutCount = 13, Age = 250, Cap = 5;
    private static readonly DateTimeOffset Start = Clock(Origin);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 12 };
    private static readonly JsonDocumentOptions RawJson = new() { MaxDepth = 12, AllowDuplicateProperties = false };
    private static readonly Regex Price = new(@"\A(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,2})?\z", RegexOptions.CultureInvariant);
    private static readonly Scope Common = new("case-universe-account", "universe-epoch-1", "synth-probe-owner");
    private static readonly Identity A = new(Common.Account, Common.CaptureEpoch, Common.Owner, "A", "VENUE-UNIVERSE-A",
        "SYNTH-UNIVERSE-A", "DEMO", "synthetic-source-a", "synthetic-roster-a");
    private static readonly Identity B = new(Common.Account, Common.CaptureEpoch, Common.Owner, "B", "VENUE-UNIVERSE-B",
        "SYNTH-UNIVERSE-B", "DEMO", "synthetic-source-b", "synthetic-roster-b");
    private static readonly Dictionary<string, string> Enrolled = new(StringComparer.Ordinal)
    {
        ["retired"] = "b6dd4def6f05b4d1e15ffa4fb5571d3f6a1b0adc3e8409a33de9078e20338159",
        ["renewed"] = "baf824b8998686247765686b8367118b492a282b5e25779e9d31dd636e9a154f",
        ["receipt-equality-control"] = "da915744318239cecc05692cb0c2196cc306fdf0a012cb42aaaa9ab3fe32dce6",
    };

    private sealed record Scope(string Account, string CaptureEpoch, string Owner);
    private sealed record Identity(string Account, string CaptureEpoch, string Owner, string Book, string Venue, string Instrument,
        string DisplayTicker, string QuoteSource, string RosterSource);
    private sealed record Role(string RoleName, int Bytes, string Sha256);
    private sealed record Plan(int SchemaVersion, string Domain, string Profile, string CaseVersion, Scope Scope, int FirstCut, int LastCut,
        JsonElement[] Roles);
    private sealed record Opening(int SchemaVersion, string Domain, Scope Scope, OpeningBook[] Books);
    private sealed record OpeningBook(Identity Identity, int Held, JsonElement? Working, long ResearchCashOpeningCents, int UnitMultiplier);
    private sealed record Roster(int SchemaVersion, string Domain, Identity Identity, string ReceiptId, string RevisionId, string State,
        long EffectiveFromEventTicks, long EffectiveUntilEventTicksExclusive, long SourcePublishedTicks, long ObservedReceiptTicks,
        string? SupersedesRevisionId);
    private sealed record RawAuthority(int SchemaVersion, string Domain, Identity Identity, string AuthorizationId, string Side,
        int Quantity, string ForOriginalNativeFillId, string ForOriginalOrderId, string NativeId, string ReducingOrderId,
        int AdmittedPhysicalCut, long SourcePublishedTicks, long ObservedReceiptTicks, long FirstProtectedReceiptTicksInclusive,
        long ProtectedUntilReceiptTicksExclusive, string Behaviour);
    private sealed record BoundQuote(string Book, string RawQuoteLfSha256, int PhysicalLine);
    private sealed record Frontier(int SchemaVersion, string Domain, int PhysicalCut, long DecisionReceiptTicks,
        BoundQuote[] Quotes, JsonElement[] Proposals);
    private abstract record Action(string Kind);
    private sealed record Entry(string Kind, Identity Identity, string AttemptId, string NativeId, string OrderId, string Side, int Quantity) : Action(Kind);
    private sealed record Fill(string Kind, Identity Identity, string NativeId, string OrderId, string OriginId, int Quantity) : Action(Kind);
    private sealed record Reduce(string Kind, Identity Identity, string AuthorizationId, string AcquiredNativeFillId, string NativeId,
        string OrderId, string Side, int Quantity) : Action(Kind);
    private sealed record Retry(string Kind, int OriginalPhysicalCut, Entry Original) : Action(Kind);
    private sealed record Quote(QuoteAudit Audit, int Cut, long Event, long Receipt, int Bid, int Ask, string Pin);
    private sealed record Cut(int Index, Quote A, Quote B, Action[] Actions);
    private sealed record Input(Opening Opening, RawAuthority Authority, Roster[] Roster, string[][] QuoteLines, string[] QuotePins, Cut[] Cuts);
    private sealed record Placement(Identity Identity, int Cut, string Order, string Intent, string Side, int Quantity);

    private static InvalidDataException Invalid() => new(Refusal);
    private static void Need(bool value) { if (!value) throw Invalid(); }
    private static bool Tag(string? text) => text is {Length: >= 1 and <= 52} &&
        text.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '/');
    private static Identity Known(Identity? id) => id == A ? A : id == B ? B : throw Invalid();
    private static DateTimeOffset Clock(string? value)
    {
        if (value is not {Length: 28} || !DateTimeOffset.TryParseExact(value, "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'",
            CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var actual))
            throw Invalid();
        return actual;
    }
    private static int Cents(decimal v)
    {
        decimal c = v * 100;
        Need(c is > 0 and <= 100_000 && decimal.Truncate(c) == c);
        return checked((int)c);
    }
    private static string[] Lines(byte[] data, int count, int lineLimit)
    {
        Need(data.Length > 1 && data[^1] == 10 && data.All(c => c is 10 or (>= 32 and <= 126)));
        var lines = Encoding.ASCII.GetString(data)[..^1].Split('\n');
        Need(lines.Length == count && lines.All(l => l.Length > 0 && l.Length <= lineLimit));
        return lines;
    }
    private static T Parse<T>(string line) where T : class => JsonSerializer.Deserialize<T>(line, Json) ?? throw Invalid();
    private static T Parse<T>(JsonElement row) where T : class => row.Deserialize<T>(Json) ?? throw Invalid();

    private static Role ReadRole(JsonElement e)
    {
        var keys = e.EnumerateObject().Select(p => p.Name).ToArray();
        Need(keys.SequenceEqual(new[] {"role", "bytes", "sha256"}, StringComparer.Ordinal));
        var n = e.GetProperty("role").GetString() ?? throw Invalid();
        var pin = e.GetProperty("sha256").GetString() ?? throw Invalid();
        Need(Tag(n) && PinnedSyntheticInput.IsPin(pin));
        return new(n, e.GetProperty("bytes").GetInt32(), pin);
    }

    private static Quote[] ReadQuotes(Identity owner, string[] lines)
    {
        for (int i = 0; i < lines.Length; ++i)
        {
            using var doc = JsonDocument.Parse(lines[i], RawJson);
            var r = doc.RootElement;
            _ = Clock(r.GetProperty("eventAtUtc").GetString());
            _ = Clock(r.GetProperty("receivedAtUtc").GetString());
            Need(r.GetProperty("kind").GetString() == (i == 0 ? "snapshot" : "update") &&
                r.GetProperty("marketStatus").GetString() == "open" &&
                Price.IsMatch(r.GetProperty("bid").GetRawText()) && Price.IsMatch(r.GetProperty("ask").GetRawText()));
        }
        return new QuoteReplayReader(Age).Read(lines).Select((a, i) =>
        {
            var q = a.Quote;
            long ev = (q.EventAtUtc - Start).Ticks, rx = (q.ReceivedAtUtc - Start).Ticks;
            int bid = Cents(q.Bid), ask = Cents(q.Ask);
            Need(a.Line == i+1 && a.EntryDataReady && a.Result==QuoteResult.Ready && q.MarketStatus==MarketStatus.Open &&
                q.Sequence==i+1 && q.Source==owner.QuoteSource && q.Instrument==owner.Instrument &&
                rx==1_000_000L*(i+1) && ev>0 && rx-ev==100_000 && bid<ask);
            return new Quote(a, i+1, ev, rx, bid, ask, PinnedSyntheticInput.Hash(Encoding.ASCII.GetBytes(lines[i]+"\n")));
        }).ToArray();
    }

    private static Input Prepare(string[] args, bool enrolled)
    {
        Need(args.Length==16 && Enumerable.Range(0,8).All(i=>PinnedSyntheticInput.IsPin(args[2*i+1])));
        var paths=Enumerable.Range(0,8).Select(i=>args[2*i]).ToArray();
        Need(paths.Distinct(StringComparer.Ordinal).Count()==8 && paths.All(p=>Path.IsPathFullyQualified(p) &&
            Path.GetFullPath(p)==p && !p.Contains("//",StringComparison.Ordinal)));
        if (enrolled) Need(Enrolled.ContainsValue(args[15]));
        byte[] Get(int i,int max,string role)=>PinnedSyntheticInput.Read(paths[i],max,args[2*i+1],role);
        var p=Parse<Plan>(Lines(Get(7,1600,"plan"),1,1600)[0]);
        Need(p is {SchemaVersion:1,Domain:Domain+"/plan",CaseVersion:Version,FirstCut:1,LastCut:CutCount} &&
            p.Scope==Common && Enrolled.ContainsKey(p.Profile) && (!enrolled || Enrolled[p.Profile]==args[15]) &&
            p.Roles.Length==7 && args[1]==ContractPin && args[3]==OpeningPin);
        string[] names=["contract","opening","quotes/A","quotes/B","reduce/authority","roster/"+p.Profile,"actions/"+p.Profile];
        int[] limits=[1600,1600,6200,6200,1600,4096,15000];
        var bodies=new byte[7][];
        for (int i=0;i<7;++i)
        {
            var role=ReadRole(p.Roles[i]);
            Need(role.RoleName==names[i] && role.Sha256==args[2*i+1] && role.Bytes>0 && role.Bytes<=limits[i]);
            bodies[i]=Get(i,limits[i],names[i]);
            Need(bodies[i].Length==role.Bytes);
        }
        _=Lines(bodies[0],1,1600);
        var opening=Parse<Opening>(Lines(bodies[1],1,1600)[0]);
        Need(opening is {SchemaVersion:1,Domain:Domain+"/opening"} && opening.Scope==Common &&
            opening.Books.SequenceEqual(new OpeningBook[]{new(A,0,null,1000,1),new(B,0,null,2000,1)}));

        string[][] quotes=[Lines(bodies[2],CutCount,512),Lines(bodies[3],CutCount,512)];
        Quote[][] ready=[ReadQuotes(A,quotes[0]),ReadQuotes(B,quotes[1])];
        Need(ready.All(a=>a.Length==CutCount));
        var roster=Lines(bodies[5],3,900).Select(Parse<Roster>).ToArray();
        var receipts=new HashSet<string>(StringComparer.Ordinal);
        var revisionIds=new HashSet<string>(StringComparer.Ordinal);
        var prior=new Dictionary<Identity,Roster>();
        long last=0;
        foreach (var m in roster)
        {
            var id=Known(m.Identity);
            Need(m is {SchemaVersion:1,Domain:Domain+"/roster",State:"approved" or "retired"} &&
                Tag(m.ReceiptId) && Tag(m.RevisionId) && receipts.Add(m.ReceiptId) && revisionIds.Add(m.RevisionId) &&
                m.SourcePublishedTicks>0 && m.SourcePublishedTicks<=m.ObservedReceiptTicks && m.ObservedReceiptTicks>last &&
                m.ObservedReceiptTicks<=13_000_000 && m.EffectiveFromEventTicks>=0 &&
                m.EffectiveFromEventTicks<m.EffectiveUntilEventTicksExclusive && m.EffectiveUntilEventTicksExclusive<=20_000_000);
            if (prior.TryGetValue(id,out var earlier))
                Need(m.SupersedesRevisionId==earlier.RevisionId && earlier.EffectiveUntilEventTicksExclusive<=m.EffectiveFromEventTicks);
            else Need(m.SupersedesRevisionId is null && m.EffectiveFromEventTicks==0 && m.State=="approved");
            prior[id]=m;
            last=m.ObservedReceiptTicks;
        }
        Need(roster[0].Identity==A && roster[1].Identity==B && roster[2].Identity==A);
        var auth=Parse<RawAuthority>(Lines(bodies[4],1,1200)[0]);
        Need(auth is {SchemaVersion:1,Domain:Domain+"/reduce-authority",Side:"sell",Quantity:1,
            Behaviour:"sameHeldBookExistingRiskOnlyNoEntry",AdmittedPhysicalCut:11} && auth.Identity==A &&
            Tag(auth.AuthorizationId) && Tag(auth.ForOriginalNativeFillId) && Tag(auth.ForOriginalOrderId) &&
            Tag(auth.NativeId) && Tag(auth.ReducingOrderId) && auth.SourcePublishedTicks>0 &&
            auth.SourcePublishedTicks<=auth.ObservedReceiptTicks &&
            auth.ObservedReceiptTicks<auth.FirstProtectedReceiptTicksInclusive &&
            auth.FirstProtectedReceiptTicksInclusive<auth.ProtectedUntilReceiptTicksExclusive &&
            auth.ProtectedUntilReceiptTicksExclusive<=13_000_000);
        var cuts=new Cut[CutCount];
        var appearances=new Dictionary<string,(int Cut,Entry Entry)>(StringComparer.Ordinal);
        var orders=new Dictionary<string,Placement>(StringComparer.Ordinal);
        var fills=new Dictionary<string,(int Cut,Fill Fill)>(StringComparer.Ordinal);
        var filledOrders=new HashSet<string>(StringComparer.Ordinal);
        var nativeIds=new HashSet<string>(StringComparer.Ordinal);
        bool seenAuth=false;
        var tape=Lines(bodies[6],CutCount,1800);
        for(int i=0;i<CutCount;++i)
        {
            var qA=ready[0][i]; var qB=ready[1][i]; int count=i+1;
            var row=Parse<Frontier>(tape[i]);
            Need(row is {SchemaVersion:1,Domain:Domain+"/frontier"} && row.PhysicalCut==count &&
                row.DecisionReceiptTicks==qA.Receipt && qA.Receipt==qB.Receipt &&
                row.Quotes.SequenceEqual(new BoundQuote[]{new("A",qA.Pin,count),new("B",qB.Pin,count)}) &&
                row.Proposals.Length<=2);
            var actions=new List<Action>();
            string lastBook="";
            foreach(var raw in row.Proposals)
            {
                Action action=raw.GetProperty("kind").GetString() switch
                {
                    "entry"=>Parse<Entry>(raw), "fill"=>Parse<Fill>(raw), "reduce"=>Parse<Reduce>(raw),
                    "exactRetry"=>Parse<Retry>(raw), _=>throw Invalid()
                };
                Identity id=Known(action switch {Entry e=>e.Identity, Fill f=>f.Identity, Reduce g=>g.Identity,
                    Retry retry=>retry.Original.Identity, _=>throw Invalid()});
                Need(string.CompareOrdinal(lastBook,id.Book)<0); lastBook=id.Book;
                var q=id==A?qA:qB;
                switch(action)
                {
                    case Entry e:
                        Need(e.Side=="buy" && e.Quantity==1 && Tag(e.AttemptId) && Tag(e.NativeId) && Tag(e.OrderId) &&
                            nativeIds.Add(e.NativeId) && appearances.TryAdd(e.AttemptId,(count,e)) &&
                            orders.TryAdd(e.OrderId,new(id,count,e.OrderId,e.AttemptId,e.Side,e.Quantity)));
                        break;
                    case Fill f:
                        Need(Tag(f.NativeId) && nativeIds.Add(f.NativeId) && orders.ContainsKey(f.OrderId));
                        var o=orders[f.OrderId];
                        Need(o.Identity==id && o.Intent==f.OriginId && o.Cut<count && f.Quantity==o.Quantity &&
                            filledOrders.Add(f.OrderId) && fills.TryAdd(f.NativeId,(count,f)) &&
                            q.Event>1_000_000L*o.Cut && q.Receipt>1_000_000L*o.Cut);
                        var originalQuote=ready[id==A?0:1][o.Cut-1];
                        Need(Seen(roster,id,originalQuote).State==(o.Side=="buy"?"approved":"retired"));
                        break;
                    case Reduce g:
                        Need(!seenAuth && g.Identity==auth.Identity && g.AuthorizationId==auth.AuthorizationId &&
                            g.OrderId==auth.ReducingOrderId && g.NativeId==auth.NativeId && g.Side=="sell" && g.Quantity==auth.Quantity &&
                            g.AcquiredNativeFillId==auth.ForOriginalNativeFillId && fills.ContainsKey(g.AcquiredNativeFillId) &&
                            count==auth.AdmittedPhysicalCut && Seen(roster,id,q).State=="retired" && auth.ObservedReceiptTicks<q.Receipt &&
                            q.Receipt>=auth.FirstProtectedReceiptTicksInclusive && q.Receipt<auth.ProtectedUntilReceiptTicksExclusive &&
                            nativeIds.Add(g.NativeId) && orders.TryAdd(g.OrderId,new(id,count,g.OrderId,g.AuthorizationId,g.Side,g.Quantity)));
                        var f0=fills[g.AcquiredNativeFillId];
                        Need(f0.Cut<count && f0.Fill.Identity==id && f0.Fill.OrderId==auth.ForOriginalOrderId &&
                            orders[f0.Fill.OrderId].Side=="buy" && f0.Fill.Quantity==g.Quantity);
                        seenAuth=true;
                        break;
                    case Retry retry:
                        Need(appearances.TryGetValue(retry.Original.AttemptId,out var v) && retry.Original==v.Entry &&
                            retry.OriginalPhysicalCut==v.Cut && v.Cut<count);
                        break;
                }
                actions.Add(action);
            }
            cuts[i]=new(count,qA,qB,actions.ToArray());
        }
        Need(cuts[0].Actions.Length==0 && cuts[^1].Actions.Length==0);
        // The detached reducing authority's independently cited historical fill must bind even in a no-use profile.
        Need(fills.TryGetValue(auth.ForOriginalNativeFillId,out var origin) && origin.Fill.Identity==A &&
            origin.Fill.OrderId==auth.ForOriginalOrderId && orders[origin.Fill.OrderId].Side=="buy");
        return new(opening,auth,roster,quotes,[args[5],args[7]],cuts);
    }
}
