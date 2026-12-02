internal static partial class PortfolioAuthority
{
    private const string FixtureInterpreter="/usr/bin/python3";
    private const string FixtureInterpreterPin="889c603f0d17cb54060951bcf4c4f9b8c9ebd9e52b392c70209bbb9755d797d9";
    private const string FixtureCodePin="d3d8df109b5d9104a85460205e46ce6c7cbc5931be5b771c5f7d0f9055951828";

    private static OwnedPipes LaunchOwnedFixture(string roleRoot,string script,string test)
    {
        Need(Path.GetFileName(script)=="paired_pipe_controlled_child.py" &&
            Path.GetFileName(roleRoot)=="paired-paper-pipe","pipeFixturePath");
        PathCheck(roleRoot);
        return new(ExactPipeStart(PinPhysicalProgram(FixtureInterpreter,FixtureInterpreterPin),"-I","-B",
            PinPhysicalProgram(script,FixtureCodePin),test,roleRoot));
    }

    private static object GatedPhase(string name,OwnedPipes child,SavedClient c,SavedReadCounts counts)
        =>new{phase=name,stdoutBytes=child.StdoutCount,stderrBytes=child.StderrCount,
            stdoutEof=child.StdoutEof,stderrEof=child.StderrEof,alive=child.Alive,wait=child.WaitObserved,
            exit=child.ActualExit,byteAdmissions=counts.Bytes,typed=counts.Typed,consume=counts.Consume,value=PipeLocal(c)};

    private static void GateBench(OwnedPipes child,SavedClient client,SavedTicket r,SavedReadCounts cnt,
        List<object>? phases,Action? beforeRelease=null)
    {
        var initial=client.Local;
        var counts=(cnt.Bytes,cnt.Typed,cnt.Consume);
        child.Until(()=>child.StdoutCount==3779,2000);
        void Observe(string phase,bool stdout,bool stderr)
        {
            Need(child.StdoutCount==3779&&child.StderrCount==0&&child.StdoutEof==stdout&&child.StderrEof==stderr&&
                child.Alive&&!child.WaitObserved,"pipeGatedPhase");
            Need(DeliverOwned(client,r,child)=="Pending"&&ReferenceEquals(initial,client.Local)&&
                counts==(cnt.Bytes,cnt.Typed,cnt.Consume),"pipePrematureDelivery");
            phases?.Add(GatedPhase(phase,child,client,cnt));
        }
        Observe("fullBytesOnly",false,false);
        child.Send((byte)'1');
        child.Until(()=>child.StdoutEof,2000);
        Observe("stdoutEOFOnly",true,false);
        child.Send((byte)'2');
        child.Until(()=>child.StderrEof,2000);
        Observe("bothEOFOwnedAlive",true,true);
        beforeRelease?.Invoke();
        child.Send((byte)'3');
        child.CloseInput();
    }

    private static int ExerciseOwnedClosure(string metadata,string script,string roleRoot)
    {
        var cnt=new SavedReadCounts();
        var c=new SavedClient(LoadEnrollment(metadata),cnt);
        Need(c.Attach(Epoch));
        string[] cases=["gated-c5","owned-deadline","retired-real-terminal","nonzero-exit","nonempty-stderr",
            "unavailable","short-header","short-body","unknown-tag","trailing-byte","second-frame","declared-too-large",
            "bad-image","stdout-cap-exact","stderr-cap-exact","stdout-cap-plus-one","stderr-cap-plus-one"];
        var results=new List<object>(cases.Length);
        var phases=new List<object>(4);
        var revoked=new List<object>(6);
        foreach(string test in cases)
        {
            var initial=c.Local;
            var request=c.Issue();
            var old=(cnt.Bytes,cnt.Typed,cnt.Consume);
            string CopyState()=>c.Local.Pair is null?"Empty":c.Local.State=="verifiedAsOf"?
                (ReferenceEquals(initial.Pair,c.Local.Pair)?"SameVerifiedC5":"C5VerifiedAsOf"):"SameHistoricalC5";
            void Revoked(string name,bool newer,bool expected)
            {
                Need(ReferenceEquals(initial,c.Local)&&old==(cnt.Bytes,cnt.Typed,cnt.Consume),"pipeRevokedMutation");
                revoked.Add(new{stage=name,holdsReplaced=newer,owns=expected,sameLocal=true,
                    bytes=cnt.Bytes-old.Item1,typed=cnt.Typed-old.Item2,consume=cnt.Consume-old.Item3,value=PipeLocal(c)});
            }
            using var child=LaunchOwnedFixture(roleRoot,script,test);
            string result;
            if(test=="gated-c5")
            {
                GateBench(child,c,request,cnt,phases);
                result=ResolveOwned(c,request,child,Math.Min(2000,child.RemainingLifetime(8000)));
                phases.Add(GatedPhase("actualCleanTerminal",child,c,cnt));
            }
            else if(test=="owned-deadline")
            {
                child.Until(()=>child.StdoutCount==3779,2000);
                Need(c.Owns(request)&&child.Alive&&DeliverOwned(c,request,child)=="Pending");
                Revoked("retained-c5-before-timeout",false,true);
                result=ResolveOwned(c,request,child,350);
                Need(result=="UnknownRevoked"&&!c.Owns(request),"pipeRevokedTicket");
                Revoked("unknown-current-revokes",false,false);
                // The on-time physical report was lost. Re-offer retained
                // material to the exact stale ticket without asserting a
                // successful post-stop OS child outcome.
                var early=SavedReply.Full(child.OutBytes()[PipeHeader..]);
                c.Deliver(request,early);
                Revoked("late-from-owned-pending-queue",false,false);
                var replacement=c.Issue();
                Need(c.Owns(replacement));
                Revoked("issue-replacement",true,true);
                Need(!c.RevokeExactPending(request)&&c.Owns(replacement),"pipeForeignRevoke");
                Revoked("late-old-cannot-abandon-new",true,false);
                c.Deliver(request,early);
                Need(c.Owns(replacement),"pipeForeignRevoke");
                Revoked("old-result-with-new-latest",true,false);
                Need(c.RevokeExactPending(replacement));
            }
            else if(test=="retired-real-terminal")
            {
                SavedTicket? successor=null;
                GateBench(child,c,request,cnt,null,()=>successor=c.Issue());
                result=ResolveOwned(c,request,child,Math.Min(2000,child.RemainingLifetime(8000)));
                Need(result=="NoOp"&&successor is not null&&c.RevokeExactPending(successor)&&
                    ReferenceEquals(initial,c.Local),"pipeRetiredTerminal");
            }
            else
            {
                if(!test.EndsWith("-cap-plus-one",StringComparison.Ordinal))child.CloseInput();
                result=ResolveOwned(c,request,child,3000);
            }
            results.Add(new{test,outcome=result,whole=CopyState(),samePair=ReferenceEquals(initial.Pair,c.Local.Pair),
                bytes=cnt.Bytes-old.Item1,typed=cnt.Typed-old.Item2,consume=cnt.Consume-old.Item3,
                value=PipeLocal(c),child=child.Witness});
        }
        c.Dispose();
        Emit(new{kind="pairedSavedPipeOwnedCases",phases,revoked,results});
        return 0;
    }
}
