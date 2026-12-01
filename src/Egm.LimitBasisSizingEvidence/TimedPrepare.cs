using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.Replay;
using Egm.SyntheticEntryRules;

namespace Egm.LimitBasisSizingEvidence;

internal static partial class Study
{
    private static partial class Timed
    {
        private const string Domain="egm-synthetic-sized-expiry-v1", Origin="2035-07-15T13:00:00.0000000Z";
        private const string ContractId="sized-expiry-c1", Version="grid-limit-timed-v1";
        internal const string Refusal="Invalid sealed synthetic sized-order expiry evidence.";
        private const int Count=9, Age=250, Cap=18, Opening=2500;
        private const long LastReceiver=10_700_000, Horizon=11_000_000, LatestDeadlineExclusive=14_000_000;
        private const string CoverageId="SZE-CIVIL-COVER", Zone="SizedExpiry-Synthetic";
        private static readonly long OriginTick=Utc(Origin);
        private static readonly MarketIdentity Market=new("SYNTH-SIZED-EXPIRY","VENUE-SIZED-EXPIRY","synthetic-sized-expiry-quotes",
            "sized-expiry-v1","fictionalCents");
        private static readonly OwnerIdentity Owner=new("fixture-sized-expiry-account","sized-expiry-paper-book","synthetic-sized-expiry-owner",
            "synthetic-sized-expiry-roster");
        private static readonly MarketKey MarketScope=new(Market.Venue,Market.Instrument,Market.QuoteSource,Market.MarketEpoch,Market.Currency);
        private static readonly OwnerKey OwnerScope=new(Owner.Account,Owner.Book,Owner.Identity,Owner.MembershipSource);
        private static readonly TimedSources Source=new("synthetic-sized-expiry-offsets","synthetic-sized-expiry-calendar",
            "synthetic-sized-expiry-prints","synthetic-sized-expiry-coverage","synthetic-sized-expiry-risk","synthetic-sized-expiry-notional",
            "synthetic-sized-expiry-power","synthetic-sized-expiry-participation","synthetic-sized-expiry-authorizer",
            "synthetic-sized-expiry-execution","synthetic-sized-expiry-deadline-authority");
        private static readonly Dictionary<string,Enrollment> Pins=new(StringComparer.Ordinal)
        {
            ["q9-expiry-q9-successor"] = new("dbdeb7fdca82dce90b6544b0a99616a166ce50a535c3635f4e02dc817c75772a","frontiers/three-proposals","allowances/q9-expiry-q9-successor","deadlines/q9-expiry-q9-successor"),
            ["q12-expiry-q9-successor"] = new("d55e02abd355e023799e549a7cde64752a4243f368041c84b89ade5732bcc45f","frontiers/two-proposals","allowances/q12-expiry-q9-successor","deadlines/q12-expiry-q9-successor"),
            ["q9-late-no-release"] = new("d39577bd222bcbc74fd400f260bfd8fdaa9effb5fbd6360135ba0a2c19a2845f","frontiers/three-proposals","allowances/q9-late-no-release","deadlines/q9-late-no-release"),
            ["q9-expiry-q12-successor"] = new("72baf1739826f3dc6c713798cf9d2961cead8e470c41901228a4a077d68545cf","frontiers/three-proposals","allowances/q9-expiry-q12-successor","deadlines/q9-expiry-q12-successor"),
            ["q9-expiry-contender-unknown"] = new("3bf7a6d42c2ee13eb2ea72922f0ab093c764a605a2baef469a810c161030be42","frontiers/three-proposals","allowances/q9-expiry-contender-unknown","deadlines/q9-expiry-contender-unknown"),
        };

        private sealed record TimedSources(string Offsets,string Calendar,string Prints,string Coverage,string Risk,string Notional,
            string BuyingPower,string Participation,string Authorization,string Execution,string Deadline);
        private sealed record Contract(int SchemaVersion,string Domain,MarketIdentity Market,OwnerIdentity Owner,string ContractId,
            string ContractVersion,TimedSources Sources,string OriginAtUtc,int PhysicalCuts,int MaxQuoteAgeMs,long MaxAllowanceSourceAgeTicks,
            int OpeningHeld,string? OpeningWorkingOrder,int FictionalOpeningPrincipalCents,long LastDecisionReceiver,
            long MaxDeadlineReceiverExclusive,Grid OrderGrid,PrintRules PrintRules,bool SyntheticOnly,bool ExecutionAuthority);
        private sealed record Enrollment(string Pin,string Frontiers,string Allowances,string Deadlines);
        private sealed record RawFrontier(int SchemaVersion,string Domain,MarketIdentity Market,int PhysicalCut,long DecisionReceiptOffsetTicks,
            string RawQuoteLfSha256,bool Terminal,JsonElement[] Ordinary);
        private abstract record Intent(string Kind);
        private sealed record Proposal(string Kind,OwnerIdentity Owner,string ContractId,string ContractVersion,OrderVersion OrderVersion,
            string Side,string IntentId,string NativeId,string AuthorityId,string DeadlineEvidenceId,int ImmutableLimitCents):Intent(Kind);
        private sealed record FillNotice(string Kind,OwnerIdentity Owner,string ContractId,string ContractVersion,OrderVersion OrderVersion,
            string Side,string OriginIntentId,string LinkedActualAcceptingSubmitId,string NativeId,string EvidenceSource,string EvidenceId,
            int EventPhysicalCut,string RawQuoteLfSha256,int EligibleWholeUnits):Intent(Kind);
        private sealed record ConfirmNotice(string Kind,OwnerIdentity Owner,string ContractId,string ContractVersion,OrderVersion OrderVersion,
            string Side,string OriginIntentId,string LinkedActualAcceptingSubmitId,string NativeId,string EvidenceSource,string EvidenceId,
            int EventPhysicalCut,string RawQuoteLfSha256,string ExpectedScopedExpiryRequestId):Intent(Kind);
        private sealed record Replay(string Kind,int OriginalPhysicalCut,Proposal Original):Intent(Kind);
        private sealed record AllowWire(int SchemaVersion,string Domain,MarketIdentity Market,OwnerIdentity Owner,string ContractId,
            string ContractVersion,string IntentId,OrderVersion OrderVersion,int AuthorizedCut,string AuthorityId,string EvidenceType,
            string EvidenceSource,string EvidenceId,long SourceOffsetTicks,long ReceiptOffsetTicks,JsonElement Payload);
        private sealed record DeadlineWire(int SchemaVersion,string Domain,MarketIdentity Market,OwnerIdentity Owner,string ContractId,
            string ContractVersion,string IntentId,OrderVersion OrderVersion,string ExpectedAcceptingSubmitId,int AcceptedQuotePhysicalCut,
            long ExpectedAcceptingReceiverTicks,int ApprovedLimitCents,string EvidenceSource,string DeadlineEvidenceId,string ExpiryRequestNativeId,
            long SourceOffsetTicks,long ReceiptOffsetTicks,long DeadlineReceiverTicks);
        private sealed record Funds(AllowWire[] Rows,int? Limit,BigInteger? Risk,BigInteger? Stop,BigInteger? Stress,
            BigInteger? Notional,BigInteger? Power,BigInteger? Participation);
        private sealed record Candidate(Proposal Wire,Quote At,Funds Funds,DeadlineWire Deadline);
        private sealed record TimedCut(Quote Quote,Intent? Ordinary);
        private sealed record Prepared(string Profile,TimedCut[] Cuts,string[] Quotes,string QuotePin,SyntheticBuyGrid Grid,
            Dictionary<OrderVersion,Candidate> Candidates,MembershipTape Membership,CivilRules Civil,CalendarRole Calendar,
            ResolvedCivilWindow Window,TradeTape Trade);

        private static CivilStamp ReadCivil(Stamp s)
        {
            if(s.Local is not {Length:27}||!s.Local.StartsWith("2035-07-15T",StringComparison.Ordinal)||s.Fold!=0||s.OffsetMinutes!=0||
               !DateTime.TryParseExact(s.Local,LocalFormat,CultureInfo.InvariantCulture,DateTimeStyles.None,out var d)||
               d.Kind!=DateTimeKind.Unspecified)throw Bad();
            return new(d.Ticks,s.Fold,s.OffsetMinutes);
        }

    private static Quote[] ParseQuotes(string[] rows)
    {
        for (int i = 0; i < rows.Length; ++i)
        {
            using var d = JsonDocument.Parse(rows[i], Elements);
            var row = d.RootElement;
            Need(row.EnumerateObject().Select(p => p.Name).SequenceEqual(new[] { "schemaVersion", "source", "instrument",
                "sequence", "kind", "eventAtUtc", "receivedAtUtc", "bid", "ask", "marketStatus" }, StringComparer.Ordinal) &&
                row.GetProperty("schemaVersion").GetInt32() == 1 && row.GetProperty("kind").GetString() == (i == 0 ? "snapshot" : "update") &&
                row.GetProperty("marketStatus").GetString() == (i == Count - 1 ? "closed" : "open") &&
                Price.IsMatch(row.GetProperty("bid").GetRawText()) && Price.IsMatch(row.GetProperty("ask").GetRawText()));
            _ = Utc(row.GetProperty("eventAtUtc").GetString()); _ = Utc(row.GetProperty("receivedAtUtc").GetString());
        }
        long prevEvent = 0, prevReceipt = 0;
        return new QuoteReplayReader(Age).Read(rows).Select((a, i) =>
        {
            var q = a.Quote;
            long ev = q.EventAtUtc.UtcTicks - OriginTick, rc = q.ReceivedAtUtc.UtcTicks - OriginTick;
            int bid = Cents(q.Bid), ask = Cents(q.Ask);
            Need(a.Line == i + 1 && q.Sequence == i + 1 && q.Source == Market.QuoteSource && q.Instrument == Market.Instrument &&
                bid < ask && ev > prevEvent && rc > prevReceipt && ev <= rc && rc <= LastReceiver &&
                (i == Count - 1 ? a.Result == QuoteResult.MarketClosed
                : a.Result is QuoteResult.Ready or QuoteResult.StaleQuote));
            Need(i != Count - 1 || rc == LastReceiver);
            prevEvent = ev; prevReceipt = rc;
            return new Quote(i + 1, a, new(MarketScope, ev, rc, OriginTick), bid, ask,
                PinnedSyntheticInput.Hash(System.Text.Encoding.ASCII.GetBytes(rows[i] + "\n")));
        }).ToArray();
    }

        private static bool InScope(OwnerIdentity o,string contract,string version) => o==Owner && contract==ContractId && version==Version;

        private static Funds ParseFunds(string[] all,int offset,Proposal p,Quote quote,HashSet<string> evidence)
        {
            string[] types=["authorization","risk","notional","buyingPower","participation"];
            string[] sources=[Source.Authorization,Source.Risk,Source.Notional,Source.BuyingPower,Source.Participation];
            var rows=all.Skip(offset).Take(5).Select(From<AllowWire>).ToArray();
            Need(rows.Length==types.Length);
            for(int i=0;i<rows.Length;i++)
            {
                var x=rows[i];
                Need(x.SchemaVersion==1 && x.Domain==Domain+"/allowance-observation" && x.Market==Market &&
                    InScope(x.Owner,x.ContractId,x.ContractVersion) && x.IntentId==p.IntentId && x.OrderVersion==p.OrderVersion &&
                    x.AuthorizedCut==quote.Cut && x.AuthorityId==p.AuthorityId && x.EvidenceType==types[i] &&
                    x.EvidenceSource==sources[i] && Id(x.EvidenceId) && evidence.Add(x.EvidenceId) && x.SourceOffsetTicks>0 &&
                    x.SourceOffsetTicks<=x.ReceiptOffsetTicks && x.ReceiptOffsetTicks<=LastReceiver);
            }
            var a=From<AuthorityAmount>(rows[0].Payload).ApprovedLimitCents;
            Need(a is null || a==p.ImmutableLimitCents);
            var risk=From<RiskAmount>(rows[1].Payload);
            return new(rows,a,Nat(risk.RemainingRiskCents),Nat(risk.StopCents),Nat(risk.StressCents),
                Nat(From<NotionalAmount>(rows[2].Payload).RemainingNotionalCents),
                Nat(From<PowerAmount>(rows[3].Payload).RemainingPowerCents),Nat(From<ParticipationAmount>(rows[4].Payload).RemainingUnits));
        }

        private static Prepared Prepare(string[] args,bool enroll)
        {
            Need(args.Length==22&&Enumerable.Range(0,11).All(i=>PinnedSyntheticInput.IsPin(args[2*i+1])));
            var paths=Enumerable.Range(0,11).Select(i=>args[2*i]).ToArray();
            Need(paths.Distinct(StringComparer.Ordinal).Count()==paths.Length && paths.All(p=>Path.IsPathFullyQualified(p)&&
                Path.GetFullPath(p)==p&&!p.Contains("//",StringComparison.Ordinal)));
            if(enroll)Need(Pins.Values.Any(x=>x.Pin==args[21]));
            byte[] Read(int i,int max,string role)=>PinnedSyntheticInput.Read(paths[i],max,args[2*i+1],role);
            var plan=From<Plan>(Lines(Read(10,3500,"plan"),1,1,3500)[0]);
            Need(plan is {SchemaVersion:1,Domain:Domain+"/plan",FirstCut:1,LastCut:Count} && plan.Market==Market &&
                InScope(plan.Owner,plan.ContractId,plan.ContractVersion) && plan.Roles.Length==10);
            if(!Pins.TryGetValue(plan.Profile,out var enrollment)||enroll&&enrollment.Pin!=args[21])throw Bad();
            string[] roles=["contract","quotes","offsets","calendar","membership","prints","coverage",enrollment.Frontiers,
                enrollment.Allowances,enrollment.Deadlines];
            int[] bounds=[2400,4800,2400,2400,2600,9200,4200,9600,20000,7500];
            var raw=new byte[10][];
            for(int i=0;i<raw.Length;i++)
            {
                var expected=plan.Roles[i];var role=roles[i];
                Need(expected is not null && expected.Role==role && expected.Sha256==args[2*i+1] &&
                    expected.Bytes>0 && expected.Bytes<=bounds[i]);
                raw[i]=Read(i,bounds[i],role);Need(raw[i].Length==expected.Bytes);
            }
            var c=From<Contract>(Lines(raw[0],1,1,bounds[0])[0]);
            Need(c==new Contract(1,Domain+"/contract",Market,Owner,ContractId,Version,Source,Origin,Count,Age,AllowanceAge,0,null,
                Opening,LastReceiver,LatestDeadlineExclusive,new(5,3,945,Cap,Opening,1),new(Lookback,MinCount,MinLots),true,false));
            var g=c.OrderGrid;var grid=new SyntheticBuyGrid(g.PriceTickCents,g.QuantityStep,g.MinOrderValueCents,
                g.NativePotentialCapUnits,g.FixedOpeningOrderCashCeilingCents,g.Multiplier);
            var quotes=Lines(raw[1],Count,Count,470);
            var q=ParseQuotes(quotes);
            var off=From<OffsetRole>(Lines(raw[2],1,1,bounds[2])[0]);
            Need(off is {SchemaVersion:1,Domain:Domain+"/offset-coverage",CoverageId:CoverageId,SyntheticZone:Zone} &&
                off.Market==Market&&off.EvidenceSource==Source.Offsets&&off.Segments.Length==1&&off.Segments[0] is {OffsetMinutes:0});
            var civil=CivilRules.Bind(MarketScope,Source.Offsets,off.Segments.Select(s=>
                new CivilOffset(MarketScope,off.EvidenceSource,s.Id,Utc(s.UtcFromInclusive),Utc(s.UtcUntilExclusive),s.OffsetMinutes)));
            var calendar=From<CalendarRole>(Lines(raw[3],1,1,bounds[3])[0]);
            Need(calendar is {SchemaVersion:1,Domain:Domain+"/calendar-observation",CoverageId:CoverageId,SyntheticZone:Zone} &&
                calendar.Market==Market&&calendar.EvidenceSource==Source.Calendar&&Id(calendar.ReceiptId)&&Id(calendar.CalendarId)&&
                calendar.SourcePublishedOffsetTicks>0&&calendar.SourcePublishedOffsetTicks<=calendar.ObservedReceiptOffsetTicks&&
                calendar.ObservedReceiptOffsetTicks<=LastReceiver);
            var window=civil.Normalize(ReadCivil(calendar.Open),ReadCivil(calendar.EntryCutoff),ReadCivil(calendar.SessionEnd));
            Need(window.Bounds is not null);
            var memberships=Lines(raw[4],1,1,1150).Select((r,i)=>
            {
                var m=From<MemberRole>(r);
                Need(m is {SchemaVersion:1,Domain:Domain+"/membership-observation"}&&m.Market==Market&&m.Owner==Owner&&
                    m.PhysicalOrdinal==i+1&&m.ObservedReceiptOffsetTicks<=LastReceiver&&m.EffectiveUntilEventTicksExclusive<=Horizon);
                return new MembershipFact(MarketScope,OwnerScope,m.ReceiptId,m.RevisionId,m.State,m.EffectiveFromEventTicks,m.EffectiveUntilEventTicksExclusive,
                    m.SourcePublishedOffsetTicks,m.ObservedReceiptOffsetTicks,m.SupersedesRevisionId);
            });
            var member=MembershipTape.Bind(MarketScope,OwnerScope,memberships);
            var prints=Lines(raw[5],6,6,1200).Select(r=>
            {
                var w=From<TradeRole>(r);var t=w.Payload;
                Need(w is {SchemaVersion:1,Domain:Domain+"/print-observation"}&&w.Market==Market&&w.EvidenceSource==Source.Prints);
                return new PrintObservation(MarketScope,w.EvidenceSource,w.PhysicalOrdinal,w.ObservedReceiptOffsetTicks,
                    new(t.TradeId,t.Revision,t.Observation,t.OriginalEventOffsetTicks,t.VersionSourceOffsetTicks,t.Quantity,t.PriceCents));
            }).ToArray();
            var coverage=Lines(raw[6],3,3,1200).Select(r=>
            {
                var w=From<CoverageRole>(r);
                Need(w is {SchemaVersion:1,Domain:Domain+"/print-coverage"}&&w.Market==Market&&w.EvidenceSource==Source.Coverage);
                return new CoverageFact(MarketScope,w.EvidenceSource,w.PhysicalOrdinal,w.ReceiptId,w.FromSourceEventOpenTicks,
                    w.ThroughSourceEventInclusiveTicks,w.SourcePublishedOffsetTicks,w.ObservedReceiptOffsetTicks,w.CoverageKind);
            }).ToArray();
            var trade=TradeTape.Bind(MarketScope,Source.Prints,Source.Coverage,prints,coverage,LastReceiver);
            var fronts=Lines(raw[7],Count,Count,2500);
            var byIntent=new Dictionary<string,(Proposal P,Quote Q)>(StringComparer.Ordinal);
            var ordered=new List<(Proposal P,Quote Q)>();
            var orderIds=new HashSet<string>(StringComparer.Ordinal);var gens=new HashSet<int>();
            var actions=new HashSet<string>(StringComparer.Ordinal);
            var evidence=new HashSet<string>(StringComparer.Ordinal);
            var cuts=new TimedCut[Count];
            for(int i=0;i<Count;i++)
            {
                var quote=q[i];var cut=From<RawFrontier>(fronts[i]);
                Need(cut is {SchemaVersion:1,Domain:Domain+"/native-frontier"}&&cut.Market==Market&&cut.PhysicalCut==quote.Cut&&
                    cut.DecisionReceiptOffsetTicks==quote.Clock.Receiver&&cut.RawQuoteLfSha256==quote.Pin&&
                    cut.Terminal==(i==Count-1)&&cut.Ordinary.Length<=1&&(!cut.Terminal||cut.Ordinary.Length==0));
                Intent? intent=null;
                if(cut.Ordinary.Length==1)
                {
                    var e=cut.Ordinary[0];
                    switch(e.GetProperty("kind").GetString())
                    {
                        case "buySizingProposal":
                            var p=From<Proposal>(e);
                            Need(quote.Cut is 2 or 5 or 8 && quote.Audit.EntryDataReady&&InScope(p.Owner,p.ContractId,p.ContractVersion)&&
                                p.Side=="buy" && p.ImmutableLimitCents is >0 and <=Opening && Id(p.NativeId) && actions.Add(p.NativeId) &&
                                Id(p.OrderVersion.OrderId)&&orderIds.Add(p.OrderVersion.OrderId)&&p.OrderVersion.Generation>0&&gens.Add(p.OrderVersion.Generation)&&
                                Id(p.IntentId)&&Id(p.AuthorityId)&&Id(p.DeadlineEvidenceId)&&byIntent.TryAdd(p.IntentId,(p,quote)));
                            ordered.Add((p,quote));intent=p;break;
                        case "executionPartialFillNotice":
                            var f=From<FillNotice>(e);
                            Need(quote.Cut==4 && quote.Audit.EntryDataReady && InScope(f.Owner,f.ContractId,f.ContractVersion) &&
                                f.Side=="buy"&&f.EventPhysicalCut==quote.Cut&&f.RawQuoteLfSha256==quote.Pin&&f.EligibleWholeUnits is >0 and <=Cap&&
                                f.EvidenceSource==Source.Execution&&Id(f.EvidenceId)&&evidence.Add(f.EvidenceId)&&Id(f.NativeId)&&actions.Add(f.NativeId));
                            Need(byIntent.TryGetValue(f.OriginIntentId,out var origin)&&origin.Q.Cut==2&&origin.P.OrderVersion==f.OrderVersion&&
                                origin.P.NativeId==f.LinkedActualAcceptingSubmitId&&quote.Clock.Event>origin.Q.Clock.Receiver&&quote.Clock.Receiver>origin.Q.Clock.Receiver);
                            intent=f;break;
                        case "executionCancelConfirmNotice":
                            var m=From<ConfirmNotice>(e);
                            Need(quote.Cut==6&&InScope(m.Owner,m.ContractId,m.ContractVersion)&&m.Side=="buy"&&m.EventPhysicalCut==quote.Cut&&
                                m.RawQuoteLfSha256==quote.Pin&&m.EvidenceSource==Source.Execution&&Id(m.EvidenceId)&&evidence.Add(m.EvidenceId)&&
                                Id(m.NativeId)&&actions.Add(m.NativeId)&&Id(m.ExpectedScopedExpiryRequestId));
                            Need(byIntent.TryGetValue(m.OriginIntentId,out var was)&&was.Q.Cut==2&&was.P.OrderVersion==m.OrderVersion&&
                                was.P.NativeId==m.LinkedActualAcceptingSubmitId&&quote.Clock.Receiver>was.Q.Clock.Receiver);
                            intent=m;break;
                        case "replayConsumedProposal":
                            var r=From<Replay>(e);
                            Need(quote.Cut==7&&r.OriginalPhysicalCut==5&&byIntent.TryGetValue(r.Original.IntentId,out var prior)&&
                                prior.Q.Cut==r.OriginalPhysicalCut&&prior.P==r.Original);
                            intent=r;break;
                        default: throw Bad();
                    }
                }
                cuts[i]=new(quote,intent);
            }
            bool withB=enrollment.Frontiers=="frontiers/three-proposals";
            int[] requiredCuts=withB?[2,5,8]:[2,8];
            Need(ordered.Select(x=>x.Q.Cut).SequenceEqual(requiredCuts)&&cuts[3].Ordinary is FillNotice&&
                cuts[5].Ordinary is ConfirmNotice&&((cuts[6].Ordinary is Replay)==withB)&&q.Length==Count);
            var cfm=cuts[5].Ordinary as ConfirmNotice??throw Bad();
            var allowanceRows=Lines(raw[8],5*ordered.Count,5*ordered.Count,1700);
            var deadlineRows=Lines(raw[9],ordered.Count,ordered.Count,1650);
            var candidates=new Dictionary<OrderVersion,Candidate>();
            for(int i=0;i<ordered.Count;i++)
            {
                var (p,at)=ordered[i];
                var f=ParseFunds(allowanceRows,5*i,p,at,evidence);
                var d=From<DeadlineWire>(deadlineRows[i]);
                long rc=at.Clock.Receiver;
                Need(d.SchemaVersion==1 && d.Domain==Domain+"/receiver-deadline" && d.Market==Market &&
                    InScope(d.Owner,d.ContractId,d.ContractVersion) && d.IntentId==p.IntentId && d.OrderVersion==p.OrderVersion &&
                    d.ExpectedAcceptingSubmitId==p.NativeId && d.AcceptedQuotePhysicalCut==at.Cut && d.ExpectedAcceptingReceiverTicks==rc &&
                    d.ApprovedLimitCents==p.ImmutableLimitCents && d.EvidenceSource==Source.Deadline &&
                    d.DeadlineEvidenceId==p.DeadlineEvidenceId&&evidence.Add(d.DeadlineEvidenceId)&&Id(d.ExpiryRequestNativeId)&&
                    actions.Add(d.ExpiryRequestNativeId)&&d.SourceOffsetTicks>0&&d.SourceOffsetTicks<=d.ReceiptOffsetTicks&&d.ReceiptOffsetTicks<rc&&
                    d.SourceOffsetTicks>=rc-AllowanceAge&&d.DeadlineReceiverTicks>rc&&d.DeadlineReceiverTicks<LatestDeadlineExclusive);
                candidates.Add(p.OrderVersion,new(p,at,f,d));
            }
            Need(candidates[cfm.OrderVersion].Deadline.ExpiryRequestNativeId==cfm.ExpectedScopedExpiryRequestId);
            return new(plan.Profile,cuts,quotes,args[3],grid,candidates,member,civil,calendar,window,trade);
        }
    }
}
