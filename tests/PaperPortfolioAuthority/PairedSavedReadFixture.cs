using System.Text;
using Egm.Replay;

internal static partial class PortfolioAuthority
{
    private const string SyncSchedulePin="b723c7ba0f2419919bb6b20dfdad5a5ff15be491541e12e46dd62382c9486d22";
    private const string SyncMixedPin="e4319faef9830d2670442a0b2aa98dfbc4f066d820fbad149b3dd7d69bae95d3";
    private const string SyncMalformedPin="60498ebafa3f473a2a72c1242e8c3202bf50a6d81dfc721958be1550f46faf33";

    private static void ReadSyncBarrier()
    {
        ReadOnlySpan<byte> token="PAIRED-SYNC-C5\n"u8;
        Span<byte> got=stackalloc byte[token.Length];
        var stdin=Console.OpenStandardInput();
        stdin.ReadExactly(got);
        Need(got.SequenceEqual(token) && stdin.ReadByte()==-1,"syncBarrier");
    }

    private static int ExerciseSavedSync(string metadata,string storeArg,string fixture)
    {
        PathCheck(fixture);
        var enrollment=LoadEnrollment(metadata);
        string path=StorePath(storeArg);
        byte[] FileRole(string name,int bound,string digest)=>PinnedSyntheticInput.Read(
            Path.Combine(fixture,name),bound,digest,"paired saved sync literal");
        var steps=Encoding.ASCII.GetString(FileRole("proposed-steps.tsv",1496,SyncSchedulePin)).Split('\n');
        Need(steps.Length==57&&steps[0]=="step\toperation\tview\tticket\tpayload"&&steps[^1]=="","syncSteps");
        byte[] mixed=FileRole("known-mixed-a-current-b-prior.json",3549,SyncMixedPin);
        byte[] bad=FileRole("current-malformed.json",9,SyncMalformedPin);
        int mixedTyped=0;
        string? mixedRefusal=null;
        var mixedStats=new Stats();
        try { ++mixedTyped; _=ReadHead(mixed,SyncMixedPin,SavedC4,enrollment,mixedStats); }
        catch(Refusal r){ mixedRefusal=r.Stage; }
        Need(mixedRefusal=="crossCohort" && mixedStats.MatchedOuter==1 && mixedStats.ValidatedPairs==0,"syncMixed");

        var counts=new SavedReadCounts();
        var a=new SavedClient(enrollment,counts);
        var b=new SavedClient(enrollment,counts);
        SavedClient? bnew=null;
        SavedClient Pick(string name)=>name switch
        {
            "A"=>a,"B"=>b,"Bnew"=>bnew??throw new Refusal("syncSteps"),
            _=>throw new Refusal("syncSteps")
        };
        var source=new SavedSource(path,enrollment,counts);
        // These dictionaries belong to the finite witnessed input driver only,
        // not the client or reader. Their full input is already pinned above.
        var tickets=new Dictionary<string,SavedTicket>(24,StringComparer.Ordinal);
        var captures=new Dictionary<string,SavedReply>(8,StringComparer.Ordinal);
        var observed=new List<object>(55);
        for(int i=1;i<=55;i++)
        {
            var step=steps[i].Split('\t');
            Need(step.Length==5&&step[0]==i.ToString("00",System.Globalization.CultureInfo.InvariantCulture),"syncSteps");
            string label=step[0],op=step[1],view=step[2],id=step[3],input=step[4];
            var oldA=a.Local.Pair;
            var oldB=(bnew??b).Local.Pair;
            var count=(counts.Captures,counts.SourceTyped,counts.Bytes,counts.Typed,counts.Consume);
            switch(op)
            {
                case "attach":
                    if(view=="Bnew"){Need(bnew is null&&b.Quiescent,"syncSteps");bnew=new(enrollment,counts);}
                    Need(input=="local-epoch"&&Pick(view).Attach(Epoch),"syncSteps");
                    break;
                case "issue":
                    var ticket=Pick(view).Issue();
                    string identity=$"{view}{ticket.Attachment.Generation}.{ticket.Request}";
                    Need(id==identity && tickets.TryAdd(id,ticket),"syncSteps");
                    break;
                case "capture":
                    var reply=source.Capture(Pick(view),tickets[id]);
                    Need(reply is not null && reply.CopyRaw() is not null,"syncCapture");
                    captures.Add("capture-"+label,reply!);
                    break;
                case "deliver":
                    SavedReply? delivered=input switch
                    {
                        "unavailable"=>SavedReply.Unavailable,
                        "digest-only-c5"=>null,
                        "current-malformed"=>SavedReply.Full(bad),
                        "current-mixed-authentic-members"=>SavedReply.Full(mixed),
                        _=>captures[input]
                    };
                    Pick(view).Deliver(tickets[id],delivered);
                    break;
                case "detach": Pick(view).Detach();break;
                case "dispose": Pick(view).Dispose();break;
                case "refuse-foreign-attach":
                    Need(!Pick(view).Attach(Epoch+"-foreign"),"syncForeignEpoch");
                    break;
                case "owner-barrier":
                    Need(i==15&&a.Quiescent&&b.Quiescent&&bnew is null,"syncBarrier");
                    Emit(new {kind="pairedSyncDetachedReady"});
                    ReadSyncBarrier();
                    break;
                default: throw new Refusal("syncSteps");
            }
            static object View(SavedLocal row)=>new {row.State,row.Reason,pair=row.Pair?.Wire};
            var B=bnew??b;
            observed.Add(new {step=label,capture=counts.Captures-count.Item1,sourceTyped=counts.SourceTyped-count.Item2,
                bytes=counts.Bytes-count.Item3,typed=counts.Typed-count.Item4,consume=counts.Consume-count.Item5,
                changedA=!ReferenceEquals(oldA,a.Local.Pair),changedB=!ReferenceEquals(oldB,B.Local.Pair),
                a=View(a.Local),b=View(B.Local)});
        }
        Need(a.Quiescent&&b.Quiescent&&bnew is not null&&bnew.Quiescent&&captures.Count==8,"syncFinal");
        Emit(new {kind="syntheticPairedSavedReadSync",data="offlineSynthetic",scope="savedObservationOnly",
            mixed=new {stage=mixedRefusal,typed=mixedTyped,matchedOuter=mixedStats.MatchedOuter,verified=mixedStats.ValidatedPairs},
            steps=observed});
        return 0;
    }
}
