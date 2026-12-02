using System.Globalization;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal static class HydrationWire
{
    internal const string Run = "f994bc4d58240c151606fe5e32ba063a7e125655f4fa29747e51114065f153c6";
    internal const string Book = "demo-book-v1", Owner = "paper-owner-v1", Source = "synthetic", Instrument = "DEMO";
    internal const string Prefix = "paper-prefix-v1", Suffix = "paper-suffix-v1";
    internal const string First = "paper-authority-writer-v1", Second = "paper-authority-restarted-v1";
    internal const int Cap = 4, Age = 250, Limit = 4096;
    private const string ClockFormat = "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'";
    private const string Kind = "syntheticPaperAuthorityState";
    private static readonly UTF8Encoding Ascii = new(false, true);
    private static readonly JsonDocumentOptions Parse = new() { MaxDepth = 8, AllowDuplicateProperties = false };

    internal sealed record StoredQuote(string Feed, int Line, long Sequence, string EventUtc, string ReceivedUtc, string RawLfSha256)
    {
        internal DateTimeOffset Event => Clock(EventUtc);
        internal DateTimeOffset Received => Clock(ReceivedUtc);
        internal object[] Wire => [Feed, Line, Sequence, EventUtc, ReceivedUtc, RawLfSha256];
    }

    internal sealed record Pause(int Index, string Feed, int Line, string Disposition)
    {
        internal object[] Wire => [Index, Feed, Line, Disposition];
    }

    internal sealed record StoredAction(int Index, string Feed, PaperAction Action, string Outcome, string? Reason, int? OriginalIndex)
    {
        internal object?[] Wire => [Index, Feed, Action.Line, Action.Type, Action.Id, Action.OrderId, Action.Side, Action.Units,
            Action.Operator, Outcome, Reason, OriginalIndex];
    }

    internal sealed record StoredFill(int Index, string Id, string Order, string Side, int Units, int Cents,
        string Feed, int Line, long Sequence, string RawLfSha256)
    {
        internal object[] Wire => [Index, Id, Order, Side, Units, Cents, Feed, Line, Sequence, RawLfSha256];
    }

    internal sealed record Head(int Generation, string AuthorityEpoch, string? PredecessorSha256, StoredQuote Frontier,
        Pause PausedFrom, NativePaperBook Native, StoredAction[] Actions, StoredFill[] Fills);
    internal sealed record Offered(int Index, PaperAction Action);
    internal sealed record Plan(string Feed, Offered[] Actions, (int Index, int Line)? PauseAfter);

    internal static void Need(bool value)
    {
        if (!value) throw new InvalidDataException("Paper hydration declined.");
    }

    internal static byte[] Wire<T>(T value)
    {
        byte[] raw = JsonSerializer.SerializeToUtf8Bytes(value, QuoteReplayReader.Json);
        return [..raw, (byte)'\n'];
    }

    private static void Keys(JsonElement e, params string[] names) => Need(e.ValueKind == JsonValueKind.Object &&
        e.EnumerateObject().Select(x => x.Name).SequenceEqual(names));
    private static JsonElement[] Seq(JsonElement e, int min, int max)
    {
        Need(e.ValueKind == JsonValueKind.Array && e.GetArrayLength() >= min && e.GetArrayLength() <= max);
        return e.EnumerateArray().ToArray();
    }
    private static JsonElement[] Row(JsonElement e, int count) => Seq(e, count, count);
    private static string Text(JsonElement e)
    {
        Need(e.ValueKind == JsonValueKind.String);
        string s = e.GetString()!;
        Need(s.Length is >= 1 and <= 96 && s.All(c => c is >= ' ' and <= '~'));
        return s;
    }
    private static string Tag(JsonElement e)
    {
        string s = Text(e);
        Need(s.Length <= 64 && s.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-' or '.'));
        return s;
    }
    private static string? MaybeTag(JsonElement e) => e.ValueKind == JsonValueKind.Null ? null : Tag(e);
    private static int Nat(JsonElement e, int min = 0, int max = 1_000_000)
    {
        Need(e.ValueKind == JsonValueKind.Number && e.GetRawText().All(char.IsAsciiDigit));
        int value = e.GetInt32();
        Need(value >= min && value <= max);
        return value;
    }
    private static int? MaybeNat(JsonElement e) => e.ValueKind == JsonValueKind.Null ? null : Nat(e, 1);
    private static string Pin(JsonElement e)
    {
        string s = Text(e);
        Need(PinnedSyntheticInput.IsPin(s));
        return s;
    }
    private static bool Bool(JsonElement e)
    {
        Need(e.ValueKind is JsonValueKind.True or JsonValueKind.False);
        return e.GetBoolean();
    }
    private static DateTimeOffset Clock(string value)
    {
        bool ok = DateTimeOffset.TryParseExact(value, ClockFormat, CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal, out DateTimeOffset utc);
        Need(ok && FormatClock(utc) == value);
        return utc;
    }
    internal static string FormatClock(DateTimeOffset utc) => utc.UtcDateTime.ToString(ClockFormat, CultureInfo.InvariantCulture);

    private static JsonDocument Doc(byte[] bytes, int bound)
    {
        Need(bytes.Length is >= 2 && bytes.Length <= bound && bytes[^1] == (byte)'\n' &&
            Array.IndexOf(bytes, (byte)'\n') == bytes.Length - 1 && bytes.All(v => (v is >= 32 and <= 126) || v == (byte)'\n'));
        return JsonDocument.Parse(bytes, Parse);
    }

    private static PaperAction ActionAt(JsonElement[] c, int offset)
    {
        var line = Nat(c[offset], 1, 7);
        var type = Tag(c[offset+1]);
        var id = Tag(c[offset+2]);
        var order = Tag(c[offset+3]);
        var side = MaybeTag(c[offset+4]);
        var units = MaybeNat(c[offset+5]);
        Need(type switch
        {
            "submit" => (side is "buy" or "sell") && units.HasValue,
            "fill" => side is null && units.HasValue,
            "requestCancel" or "confirmCancel" => side is null && units is null,
            _ => false
        });
        return new PaperAction(line, type, id, order, side, units);
    }

    internal static Plan DecodePlan(byte[] raw, string feed, int first, int count, int quoteCount, bool pause)
    {
        using var doc = Doc(raw, Limit);
        var e = doc.RootElement;
        if(pause) Keys(e,"wire","feedEpoch","nativeActionFields","actions","oneControlAfter");
        else Keys(e,"wire","feedEpoch","nativeActionFields","actions");
        Need(Text(e.GetProperty("wire")) == "paper-hydration-native-actions-v1" &&
            Text(e.GetProperty("feedEpoch")) == feed &&
            Row(e.GetProperty("nativeActionFields"), 7).Select(Text).SequenceEqual(
                ["index","physicalLine","type","id","orderId","side","units"]));
        var offers = Row(e.GetProperty("actions"),count).Select((x,i) =>
        {
            var a = Row(x,7);
            var ordinal = Nat(a[0],1,8);
            var action = ActionAt(a,1);
            Need(ordinal == first + i && action.Line <= quoteCount);
            return new Offered(ordinal,action);
        }).ToArray();
        Need(offers.Select(o=>o.Action.Line).SequenceEqual(offers.Select(o=>o.Action.Line).Order()));
        if (!pause) return new Plan(feed,offers,null);
        var t = Row(e.GetProperty("oneControlAfter"),3);
        Need(Nat(t[0],1,5) == 4 && Nat(t[1],1,7) == 4 && Text(t[2])=="paused" &&
            offers.Any(a=>a.Index==4 && a.Action.Line==4));
        return new Plan(feed,offers,(4,4));
    }

    internal static (string Raw, string Pin)[] QuoteRows(byte[] raw, int count)
    {
        Need(raw.Length is >= 2 and <= Limit && raw[^1] == (byte)'\n' &&
            raw.All(b => b == (byte)'\n' || b is >= 32 and <= 126));
        string[] lines = Ascii.GetString(raw).Split('\n');
        Need(lines.Length == count + 1 && lines[^1].Length == 0 && lines.Take(count).All(l=>l.Length is > 0 and < 512));
        return lines.Take(count).Select(l=>(l,PinnedSyntheticInput.Hash(Ascii.GetBytes(l+"\n")))).ToArray();
    }

    internal static byte[] Encode(Head h) => Wire(new
    {
        schemaVersion=1, kind=Kind, runId=Run, book=Book, owner=Owner, source=Source, instrument=Instrument,
        maxPotentialUnits=Cap, maxQuoteAgeMs=Age, generation=h.Generation, h.AuthorityEpoch, h.PredecessorSha256,
        nativeIndex=h.Actions.Length, quoteFrontier=h.Frontier.Wire, entryControl=h.Native.Control.ToString().ToLowerInvariant(),
        pausedFrom=h.PausedFrom.Wire, position=h.Native.Position,
        reservedBuy=h.Native.Orders.Where(o=>o.Side=="buy").Sum(o=>o.Outstanding), workingOrderId=h.Native.WorkingId,
        fillCount=h.Native.FillCount,
        orders=h.Native.Orders.Select(o=>new object[]{o.OrderId,o.Side,o.Original,o.Filled,o.Canceled,o.Outstanding,o.Lifecycle,o.CancelPending}),
        actions=h.Actions.Select(a=>a.Wire), fills=h.Fills.Select(f=>f.Wire)
    });

    internal static Head Decode(byte[] raw, int expectedGeneration)
    {
        using var doc=Doc(raw,Limit);
        var o=doc.RootElement;
        Keys(o,"schemaVersion","kind","runId","book","owner","source","instrument","maxPotentialUnits","maxQuoteAgeMs",
            "generation","authorityEpoch","predecessorSha256","nativeIndex","quoteFrontier","entryControl","pausedFrom",
            "position","reservedBuy","workingOrderId","fillCount","orders","actions","fills");
        JsonElement P(string n)=>o.GetProperty(n);
        Need(Nat(P("schemaVersion"))==1 && Text(P("kind"))==Kind && Pin(P("runId"))==Run && Tag(P("book"))==Book &&
            Tag(P("owner"))==Owner && Tag(P("source"))==Source && Tag(P("instrument"))==Instrument &&
            Nat(P("maxPotentialUnits"))==Cap && Nat(P("maxQuoteAgeMs"))==Age);
        int generation=Nat(P("generation"),1,2), index=Nat(P("nativeIndex"),5,8);
        Need(generation==expectedGeneration && index==(generation==1?5:8));
        string authority=Tag(P("authorityEpoch"));
        Need(authority==(generation==1?First:Second));
        string? prior=P("predecessorSha256").ValueKind==JsonValueKind.Null?null:Pin(P("predecessorSha256"));
        Need((prior is null)==(generation==1));
        var q=Row(P("quoteFrontier"),6);
        var frontier=new StoredQuote(Tag(q[0]),Nat(q[1],1,7),Nat(q[2],1),Text(q[3]),Text(q[4]),Pin(q[5]));
        Need(frontier.Feed==(generation==1?Prefix:Suffix) && frontier.Event<=frontier.Received &&
            (frontier.Received-frontier.Event).TotalMilliseconds<=Age);
        var p=Row(P("pausedFrom"),4);
        var paused=new Pause(Nat(p[0],1,index),Tag(p[1]),Nat(p[2],1,7),Tag(p[3]));
        Need(Tag(P("entryControl"))=="paused" && paused.Disposition=="workingOrderUnchanged");
        var actions=Row(P("actions"),index).Select((x,i)=>
        {
            var a=Row(x,12);
            var act=ActionAt(a,2);
            int ordinal=Nat(a[0],1,index);
            string feed=Tag(a[1]);
            string outcome=Tag(a[9]);
            Need(ordinal==i+1 && feed==(ordinal<=5?Prefix:Suffix) &&
                Bool(a[8])==act.Operator && outcome is "accepted" or "rejected" or "duplicate");
            return new StoredAction(ordinal,feed,act,outcome,MaybeTag(a[10]),MaybeNat(a[11]));
        }).ToArray();
        var fills=Row(P("fills"),Nat(P("fillCount"),2,2)).Select(x=>
        {
            var a=Row(x,10);
            return new StoredFill(Nat(a[0],1,index),Tag(a[1]),Tag(a[2]),Tag(a[3]),Nat(a[4],1),Nat(a[5],1),
                Tag(a[6]),Nat(a[7],1,7),Nat(a[8],1),Pin(a[9]));
        }).ToArray();
        var orders=Seq(P("orders"),1,1).Select(x=>
        {
            var a=Row(x,8);
            return new PaperOrder(Tag(a[0]),Tag(a[1]),Nat(a[2],1),Nat(a[3]),Nat(a[4]),Nat(a[5]),Tag(a[6]),Bool(a[7]));
        }).ToArray();
        int position=Nat(P("position"),0,Cap), reserved=Nat(P("reservedBuy"),0,Cap);
        string? working=MaybeTag(P("workingOrderId"));
        var seen=Validate(generation,index,frontier,paused,position,reserved,working,orders,actions,fills);
        var native=new NativePaperBook(PaperEntryControl.Paused,position,working,fills.Length,orders,seen);
        var head=new Head(generation,authority,prior,frontier,paused,native,actions,fills);
        Need(raw.AsSpan().SequenceEqual(Encode(head)));
        return head;
    }

    // A bounded relational validator, not a second native decision engine.
    private static (PaperAction Action,int Index)[] Validate(int generation,int index,StoredQuote frontier,Pause pause,
        int position,int reserved,string? working,PaperOrder[] orders,StoredAction[] actions,StoredFill[] fills)
    {
        Need(actions[^1].Action.Line==frontier.Line && actions[^1].Feed==frontier.Feed &&
            actions.Where(a=>a.Feed==Prefix).Select(a=>a.Action.Line).SequenceEqual(actions.Where(a=>a.Feed==Prefix).Select(a=>a.Action.Line).Order()) &&
            actions.Where(a=>a.Feed==Suffix).Select(a=>a.Action.Line).SequenceEqual(actions.Where(a=>a.Feed==Suffix).Select(a=>a.Action.Line).Order()));
        var scoped=new Dictionary<(bool,string),StoredAction>();
        foreach(var a in actions)
        {
            var key=(a.Action.Operator,a.Action.Id);
            if(a.Outcome=="duplicate")
            {
                Need(a.Reason=="duplicateId" && scoped.TryGetValue(key,out var old) &&
                    old.Index==a.OriginalIndex && a.Action.SamePayload(old.Action));
                continue;
            }
            Need(a.OriginalIndex is null && scoped.TryAdd(key,a) &&
                (a.Outcome=="accepted"?a.Reason is null:
                    a.Action.Type=="submit" && a.Reason=="potentialUnitCap" && a.Action.Units>Cap));
        }
        Need(scoped.Values.Count(a=>a.Outcome=="rejected")==1 &&
            scoped.Values.Count(a=>a.Outcome=="accepted")== (generation==1?4:5));
        var accepted=actions.Where(a=>a.Outcome=="accepted").ToArray();
        var submits=accepted.Where(a=>a.Action.Type=="submit").ToArray();
        var fillsByAction=accepted.Where(a=>a.Action.Type=="fill").ToArray();
        Need(submits.Length==orders.Length && fillsByAction.Length==fills.Length &&
            fills.Select(f=>f.Index).SequenceEqual(fillsByAction.Select(a=>a.Index)) &&
            fills.Select(f=>f.Id).Distinct(StringComparer.Ordinal).Count()==fills.Length);
        var stop=actions[pause.Index-1];
        Need(stop is { Outcome:"accepted", Action.Type:"requestCancel" } && stop.Feed==pause.Feed && stop.Action.Line==pause.Line);
        foreach(var (f,a) in fills.Zip(fillsByAction))
            Need((f.Feed,f.Line,f.Id,f.Order,f.Units)==(a.Feed,a.Action.Line,a.Action.Id,a.Action.OrderId,a.Action.Units.GetValueOrDefault()) &&
                (f.Line!=frontier.Line || f.Feed!=frontier.Feed || (f.Sequence==frontier.Sequence && f.RawLfSha256==frontier.RawLfSha256)));
        foreach(var (order,submitted) in orders.Zip(submits))
        {
            Need(order.OrderId==submitted.Action.OrderId && order.Side==submitted.Action.Side && order.Side=="buy" &&
                order.Original==submitted.Action.Units && order.Original==order.Filled+order.Canceled+order.Outstanding);
            var orderFills=fills.Where(f=>f.Order==order.OrderId).ToArray();
            var confirms=accepted.Where(a=>a.Action.Type=="confirmCancel" && a.Action.OrderId==order.OrderId).ToArray();
            Need(orderFills.All(f=>f.Side==order.Side && f.Index>submitted.Index) &&
                orderFills.Sum(f=>f.Units)==order.Filled && orderFills.Length==fills.Length &&
                stop.Action.OrderId==order.OrderId && stop.Index>submitted.Index &&
                confirms.Length==(generation==1?0:1) &&
                confirms.All(c=>c.Index>stop.Index && orderFills.All(f=>f.Index<c.Index)));
            Need((generation==1 && working==order.OrderId && order.Outstanding>0 && order.Canceled==0 &&
                    order.CancelPending && order.Lifecycle=="partial") ||
                 (generation==2 && working is null && order.Outstanding==0 && order.Canceled>0 &&
                    !order.CancelPending && order.Lifecycle=="canceled"));
        }
        Need(position==fills.Sum(f=>f.Units) && reserved==orders.Sum(o=>o.Outstanding) && position+reserved<=Cap);
        return scoped.Values.Select(a=>(a.Action,a.Index)).OrderBy(a=>a.Index).ToArray();
    }
}
