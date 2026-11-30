using System.Text.Json;
using Egm.Replay;

// A shared accounting fold for sealed synthetic receipts only, never engine or account state.
internal sealed class StrategyEconomics(IEnumerable<string> ownerKeys,int expectedCuts=16,int expectedFills=5)
{
    private const int FeePerUnitEachSide=1;
    private const int Scale=100;
    private const int MaxLength=1<<17;

    private sealed record Lot(string FillId,int Units,long UnitCostCents);
    private sealed record Match(string EntryFillId,string ExitFillId,int Units,long NetRealizedCents);
    private sealed record Mark(string QuoteSha256,long BidCents,DateTimeOffset ReceivedAtUtc,long AgeMs);
    private sealed record Owner(string Key,int HeldUnits,long NetCashMovementCents,long OpenBasisCents,long PaidFeesCents,
        long RealizedNetCents,long? UnrealizedCents,long? TotalCents,Match[] ClosedLots);
    private sealed record Cut(int Index,long CutMs,string QuoteSha256,QuoteResult QuoteResult,Mark? Mark,Owner[] Owners);

    private sealed class Book
    {
        internal LinkedList<Lot> Lots { get; } = new();
        internal List<Match> Matches { get; } = [];
        internal long Cash,Fees,Realized;

        internal void Apply(PaperFill fill)
        {
            Need(fill.Units>0 && fill.Side is "buy" or "sell");
            var price=Cents(fill.Price);
            int units=fill.Units;
            checked
            {
                var fees=(long)units*FeePerUnitEachSide;
                if(fill.Side=="buy")
                {
                    Lots.AddLast(new Lot(fill.Id,units,price+FeePerUnitEachSide));
                    Cash-=units*price+fees;
                }
                else
                {
                    Need(Lots.Sum(x=>x.Units)>=units && price>=FeePerUnitEachSide);
                    long unitCredit=price-FeePerUnitEachSide;
                    Cash+=units*price-fees;
                    while(units>0)
                    {
                        var oldest=Lots.First ?? throw new InvalidDataException();
                        var lot=oldest.Value;
                        int matched=Math.Min(units,lot.Units);
                        long net=matched*(unitCredit-lot.UnitCostCents);
                        Realized+=net;
                        Matches.Add(new Match(lot.FillId,fill.Id,matched,net));
                        if(lot.Units==matched) Lots.RemoveFirst();
                        else oldest.Value=lot with { Units=lot.Units-matched };
                        units-=matched;
                    }
                }
                Fees+=fees;
            }
        }

        internal Owner FinishCut(string key,int nativeHeld,Mark? mark)
        {
            checked
            {
                int held=Lots.Sum(l=>l.Units);
                long basis=Lots.Sum(l=>checked(l.Units*l.UnitCostCents));
                Need(nativeHeld==held && Cash+basis==Realized && Fees>=0);
                long? unrealized=held==0?0L:mark is null?null:held*mark.BidCents-basis;
                long? total=unrealized is long p?Realized+p:null;
                if(mark is not null) Need(Cash+held*mark.BidCents==total);
                var result=new Owner(key,held,Cash,basis,Fees,Realized,unrealized,total,Matches.ToArray());
                Matches.Clear();
                return result;
            }
        }
    }

    private readonly Dictionary<string,Book> books=ownerKeys.ToDictionary(k=>k,_=>new Book(),StringComparer.Ordinal);
    private readonly HashSet<string> seenFills=new(StringComparer.Ordinal);
    private readonly List<Cut> cuts=[];

    internal void Fill(string owner,PaperFill fill)
    {
        Need(seenFills.Add(fill.Id));
        books[owner].Apply(fill);
    }

    internal void FinishCut(int index,long cutMs,string quoteSha,QuoteAudit audit,IReadOnlyDictionary<string,int> held)
    {
        Need(index==cuts.Count && audit.Line==index+1 && held.Count==books.Count);
        var age=(audit.Quote.ReceivedAtUtc-audit.Quote.EventAtUtc).Ticks;
        Mark? mark=null;
        if(audit.Result==QuoteResult.Ready)
        {
            Need(age>=0 && age%TimeSpan.TicksPerMillisecond==0);
            mark=new(quoteSha,Cents(audit.Quote.Bid),audit.Quote.ReceivedAtUtc,age/TimeSpan.TicksPerMillisecond);
        }
        cuts.Add(new(index,cutMs,quoteSha,audit.Result,mark,books.Select(b=>b.Value.FinishCut(b.Key,held[b.Key],mark)).ToArray()));
    }

    internal byte[] Complete(string run,string quote,string plan,string instrument,string timeline)
    {
        RequireComplete();
        var raw=JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion=1, kind="sealedSyntheticStrategyEconomics", syntheticOnly=true, nativeTerminal=true,
            runId=run, quoteSha256=quote, planSha256=plan, timelineSha256=timeline, instrument,
            feePolicy=new { amountPerFilledUnitCents=FeePerUnitEachSide, appliesTo="acceptedBuyAndSellFills", hypotheticalExitFee=false },
            currency="syntheticQuoteUnits", centsPerUnit=Scale, allocation="chronologicalFifo",
            cuts,
        },QuoteReplayReader.Json);
        Need(raw.Length<MaxLength);
        return raw;
    }

    internal static object FeePolicy => new { amountPerFilledUnitCents=FeePerUnitEachSide,
        appliesTo="acceptedBuyAndSellFills", hypotheticalExitFee=false };

    internal static string[] CompactOwnerFields =>
        ["heldUnits","netCashMovementCents","openBasisCents","paidFeesCents","realizedNetCents","unrealizedCents","totalCents"];

    internal void RequireComplete()
    {
        Need(expectedCuts>0 && cuts.Count==expectedCuts && seenFills.Count==expectedFills &&
             cuts[^1].Owners.All(o=>o.HeldUnits==0));
    }

    internal object?[][] CompactCuts(IReadOnlyList<object?[]?> working,Func<QuoteResult,int> stateIndex)
    {
        RequireComplete();Need(working.Count==cuts.Count);
        return cuts.Select((c,i)=>new object?[]{
            c.Index,c.QuoteSha256,stateIndex(c.QuoteResult),c.Mark?.BidCents,c.Mark?.AgeMs,working[i],
            c.Owners.Select(o=>new long?[]{o.HeldUnits,o.NetCashMovementCents,o.OpenBasisCents,o.PaidFeesCents,
                o.RealizedNetCents,o.UnrealizedCents,o.TotalCents}).ToArray()
        }).ToArray();
    }

    internal object?[][] CompactAllocations()
    {
        RequireComplete();
        return cuts.SelectMany(c=>c.Owners.SelectMany(o=>o.ClosedLots.Select(m=>new object?[]{
            c.Index,o.Key,m.EntryFillId,m.ExitFillId,m.Units,m.NetRealizedCents
        }))).ToArray();
    }

    private static long Cents(decimal price)
    {
        decimal exact=checked(price*Scale);
        Need(exact>0 && exact==decimal.Truncate(exact));
        return checked((long)exact);
    }

    private static void Need(bool yes)
    {
        if(!yes) throw new InvalidDataException("Synthetic strategy economics did not match exact native receipts.");
    }
}
