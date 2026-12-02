using Egm.Replay;

return PortfolioAuthority.Run(args);

internal static partial class PortfolioAuthority
{
    private sealed class Stats
    {
        public int MatchedOuter {get;set;}
        public int ValidatedPairs {get;set;}
        public int CreatedOwners {get;set;}
        public int RestoredOwners {get;set;}
        public int OwnedQuotes {get;set;}
        public int NativeApply {get;set;}
        public int HistoricalApply {get;set;}
        public int PauseEdges {get;set;}
        public int Commits {get;set;}
    }
    private sealed record Pulse(int Index,PaperAction Action,QuoteAudit Audit,string Outcome,string? Reason,int? Original,
        PaperFill? Fill,PaperOrder? Working,int Position);
    private sealed class CapturedLedger():PaperLedger(TextWriter.Null)
    {
        internal List<Pulse> Rows { get; }=[];
        public override void Action(int index,PaperAction action,QuoteAudit audit,string outcome,string? reason,
            int? originalIndex,PaperFill? fill,PaperOrder? order,PaperOrder? workingOrder,int position)=>
            Rows.Add(new(index,action,audit,outcome,reason,originalIndex,fill,workingOrder,position));
    }
    private sealed record NativeOwner(BookSpec Spec,CapturedLedger Ledger,PaperOrderProcessor Native);
    private sealed record Completed(PortfolioHead Head,byte[] Raw);
    private static void Emit(object message)
    {
        var pipe=Console.OpenStandardOutput();
        pipe.Write(Wire(message));
        pipe.Flush();
    }
    private static object PublicBook(Book book)
    {
        var order=book.Native.Orders.Single();
        return new
        {
            book.Spec.Key,book.Spec.Instrument,book.Spec.Owner,entryControl=book.Native.Control.ToString().ToLowerInvariant(),position=book.Native.Position,
            reservedBuy=book.Reserved,workingOrder=book.Native.WorkingId,cancelPending=order.CancelPending,
            cancellation=order.CancelPending?"pending":order.Canceled>0?"confirmed":"none",
            order=OrderWire(order),fills=book.Fills.Select(f=>f.Wire),
            acceptedAndRejectedIdentities=book.Actions.Select(a=>new object[]{a.Index,a.Action.Id,a.Action.Operator,a.Outcome}),
            frontier=book.Frontier.Wire
        };
    }
    private static object PublicImage(Completed d)=>new
    {
        headSha256=H(d.Raw),bytes=d.Raw.Length,d.Head.Generation,cut=d.Head.Cohort.Cut,
        observedReceiverUtc=d.Head.Cohort.ReceiverUtc,predecessorSha256=d.Head.Prior,
        sharedAdmission="unavailable",availableCashCents=(int?)null,operatingAuthority=false,
        books=d.Head.Books.Select(PublicBook)
    };
    private static void Unavailable(string stage,Stats stats)=>
        Emit(new{ kind="pairedPaperPortfolioUnavailable",stage,sharedAdmission="unavailable",
            availableCashCents=(int?)null,operatingAuthority=false,generation=(int?)null,cut=(int?)null,
            books=(object?)null,stats });
    private static string? PriorSelector(string s)
    {
        if(s=="none")return null;
        Need(PinnedSyntheticInput.IsPin(s),"pin");
        return s;
    }
    private static string StorePath(string path)
    {
        PathCheck(path);
        Need(Path.GetFileName(path)=="portfolio-basket","path");
        return path;
    }
    private static byte[] CapturedFile(string path,string pin)
    {
        PathCheck(path);
        return PinnedSyntheticInput.Read(path,MaxState,pin,"paired portfolio model");
    }

    internal static int Run(string[] args)
    {
        var stats=new Stats();
        try
        {
            if(args is ["emit-paired-saved-once",var helperEnrollment,var helperStore])
                return EmitPairedOnce(helperEnrollment,helperStore);
            if(args is ["client-paired-saved-once",var clientEnrollment,var clientStore])
                return ClientPairedOnce(clientEnrollment,clientStore);
            if(args is ["exercise-paired-owned-closure",var controlEnrollment,var controlledSource,var controlRoles])
                return ExerciseOwnedClosure(controlEnrollment,controlledSource,controlRoles);
            if(args is ["exercise-paired-read-sync",var enrollmentRoot,var savedRoot,var syncFixtures])
                return ExerciseSavedSync(enrollmentRoot,savedRoot,syncFixtures);
            if(args is ["seed-portfolio",var model,var input,var storePath])
            {
                var enrolled=LoadEnrollment(model);
                var result=Seed(StorePath(storePath),input,enrolled,stats,out var pulse);
                Emit(new {kind="pairedPaperPortfolioSeed",snapshot=PublicImage(result),native=pulse,stats});
                return 0;
            }
            if(args is ["continue-portfolio",var metadata,var fresh,var path,var expected])
            {
                var enrolled=LoadEnrollment(metadata);
                var result=Continue(StorePath(path),fresh,expected,enrolled,stats,out var trace,out var started,out var gates);
                Emit(new {kind="pairedPaperPortfolioContinued",snapshot=PublicImage(result),hydrated=started,
                    native=trace,stats,observedFresh=gates});
                return 0;
            }
            if(args is ["inspect-portfolio",var directory,var persisted,var selected,var prior])
            {
                var enrolled=LoadEnrollment(directory);
                using var store=new FencedPaperStore(StorePath(persisted),seed:false,readOnly:true);
                byte[] raw=store.Read();
                var head=ReadHead(raw,selected,PriorSelector(prior),enrolled,stats);
                Emit(new {kind="pairedPaperPortfolioHistorical",snapshot=PublicImage(new(head,raw)),stats});
                return 0;
            }
            if(args is ["probe-paired-preflight",var metadir,var file,var outerPin,var previous])
            {
                // No file can be opened for write by this benign model seam.
                // It deliberately reaches the same typed admission whose
                // success would permit construction in the true cold route.
                var e=LoadEnrollment(metadir);
                var pair=ReadHead(CapturedFile(file,outerPin),outerPin,PriorSelector(previous),e,stats);
                NativeOwner[] native=RestoreBoth(pair,stats);
                Need(native.All(n=>n.Ledger.Rows.Count==0));
                Emit(new{kind="pairedPaperPortfolioModelAccepted",cut=pair.Cohort.Cut,stats});
                return 0;
            }
            if(args is ["probe-independent-book",var metaroot,var bookFile,var ownPin,var key,var cutText])
            {
                var e=LoadEnrollment(metaroot);
                Need(cutText is "4" or "5");
                var spec=Specs.Single(b=>b.Key==key);
                int cut=cutText=="4"?4:5;
                var book=DecodeStandalone(CapturedFile(bookFile,ownPin),ownPin,e,spec,cut,stats);
                Emit(new{kind="pairedStandaloneBookVerified",cut,book=PublicBook(book),stats});
                return 0;
            }
            Console.Error.WriteLine("Closed synthetic paired portfolio mode required.");
            return 2;
        }
        catch(Exception failure) when(Closed(failure))
        {
            Unavailable(failure is Refusal r?r.Stage:"capturedInputUnavailable",stats);
            return 1;
        }
    }

    private static Completed Seed(string path,string input,Enrolled e,Stats stats,out object[] trace)
    {
        PathCheck(input);
        var ingress=Specs.Select(s=>Ingress(input,e,s,fresh:false,stats)).ToArray();
        using var store=new FencedPaperStore(path,seed:true,readOnly:false);
        var results=new List<object>(7);
        var books=new Book[2];
        for(int i=0;i<2;i++)
        {
            var spec=Specs[i];
            var ledger=new CapturedLedger();
            var owner=new NativeOwner(spec,ledger,new PaperOrderProcessor(ledger,spec.Cap));
            ++stats.CreatedOwners;
            var history=new List<Journal>(4);
            var fills=new List<FillProof>(1);
            foreach(var o in ingress[i].Actions)Apply(owner,ingress[i].Quotes[checked((int)o.Action.Line-1)],o,history,fills,results,stats);
            var prior=owner.Native.ReadControlState();
            string stop=owner.Native.ApplyEntryControl(PaperEntryControl.Paused);
            ++stats.PauseEdges;
            Need(owner.Native.ReadControlState()==(prior with {EntryControl=PaperEntryControl.Paused}) &&
                stop=="workingOrderUnchanged","pausedPerBook");
            books[i]=new Book(spec,ingress[i].Quotes[^1].Meta,new(4,e.Cohorts[3].ReceiverUtc,stop,history.Count),
                owner.Native.CaptureHydrationFixture(),history.ToArray(),fills.ToArray());
        }
        var complete=new PortfolioHead(1,e.Cohorts[3],null,books);
        var bytes=Wire(complete.Wire);
        _=ReadHead(bytes,H(bytes),null,e,new Stats());
        store.Commit(bytes,seed:true);
        ++stats.Commits;
        Need(store.Read().AsSpan().SequenceEqual(bytes),"physicalReadback");
        trace=results.ToArray();
        return new Completed(complete,bytes);
    }

    private static NativeOwner[] RestoreBoth(PortfolioHead pair,Stats stats)
    {
        // The only caller obtains pair after whole type/pin/roster and both
        // member frontiers and histories are completely validated.
        return pair.Books.Select(saved=>
        {
            var ledger=new CapturedLedger();
            var owner=new NativeOwner(saved.Spec,ledger,PaperOrderProcessor.RestoreHydrationFixture(ledger,saved.Spec.Cap,saved.Native));
            ++stats.CreatedOwners;
            ++stats.RestoredOwners;
            var loaded=owner.Native.CaptureHydrationFixture();
            Need(loaded.Control==PaperEntryControl.Paused && loaded.Position==saved.Native.Position &&
                loaded.WorkingId==saved.Native.WorkingId && loaded.FillCount==saved.Native.FillCount &&
                loaded.Orders.SequenceEqual(saved.Native.Orders) && loaded.Seen.SequenceEqual(saved.Native.Seen),"coldRestore");
            stats.HistoricalApply+=ledger.Rows.Count;
            Need(ledger.Rows.Count==0);
            return owner;
        }).ToArray();
    }

    private static Completed Continue(string path,string input,string expected,Enrolled e,Stats stats,
        out object[] trace,out object[] hydrated,out string[] observedFresh)
    {
        PathCheck(input);
        using var store=new FencedPaperStore(path,seed:false,readOnly:false);
        byte[] previously=store.Read();
        var old=ReadHead(previously,expected,null,e,stats);
        Need(old.Generation==1,"expectedHead");
        foreach(string name in Names.Where(n=>n.Contains("-old-",StringComparison.Ordinal)))
            Need(!Path.Exists(Path.Combine(input,name)),"oldIngress");
        var offered=Specs.Select(spec=>Ingress(input,e,spec,fresh:true,stats)).ToArray();
        for(int i=0;i<2;i++)
        {
            var actual=offered[i].Quotes.Single().Meta;
            var prior=old.Books[i].Frontier;
            Need(actual.Event>prior.Event && actual.Received>prior.Received && actual.Seq>prior.Seq,"clocksOrCut");
        }
        observedFresh=offered.Select(b=>System.Text.Json.JsonNamingPolicy.CamelCase.ConvertName(b.Quotes.Single().Actual.Result.ToString())).ToArray();
        var owners=RestoreBoth(old,stats);
        var before=old.Books.Select((book,i)=>book with {Native=owners[i].Native.CaptureHydrationFixture()}).ToArray();
        hydrated=before.Select(PublicBook).ToArray();
        var results=new List<object>(1);
        var books=new Book[2];
        for(int i=0;i<2;i++)
        {
            var book=before[i];
            var history=book.Actions.ToList();
            var fills=book.Fills.ToList();
            foreach(var command in offered[i].Actions)
                Apply(owners[i],offered[i].Quotes.Single(),command,history,fills,results,stats);
            books[i]=book with {Native=owners[i].Native.CaptureHydrationFixture(),Actions=history.ToArray(),
                Fills=fills.ToArray(),Frontier=offered[i].Quotes.Single().Meta};
        }
        Need(owners[0].Ledger.Rows.Count==0 && owners[1].Ledger.Rows is [{Outcome:"accepted",Action.Type:"confirmCancel",Fill:null}] &&
            books[0].Native.Position==before[0].Native.Position && books[0].Native.Orders.SequenceEqual(before[0].Native.Orders) &&
            books[0].Fills.SequenceEqual(before[0].Fills) && books[1].Fills.SequenceEqual(before[1].Fills) &&
            books[1].Native.Position==before[1].Native.Position && books[1].Reserved==0 && before[1].Reserved>0,
            "ownConfirmation");
        var complete=new PortfolioHead(2,e.Cohorts[4],expected,books);
        byte[] bytes=Wire(complete.Wire);
        _=ReadHead(bytes,H(bytes),expected,e,new Stats());
        // Same cooperative exclusive FencedPaperStore instance owns both the
        // terminal expected-head compare and the single physical replacement.
        Need(store.Read().AsSpan().SequenceEqual(previously),"expectedHead");
        store.Commit(bytes);
        ++stats.Commits;
        Need(store.Read().AsSpan().SequenceEqual(bytes),"physicalReadback");
        trace=results.ToArray();
        return new Completed(complete,bytes);
    }

    private static int Minor(decimal price)
    {
        decimal v=price*100;
        Need(v>0 && v<=int.MaxValue && v==decimal.Truncate(v),"minorUnits");
        return (int)v;
    }
    private static void Apply(NativeOwner owner,QuoteCut observed,Offered offer,List<Journal> hist,List<FillProof> fills,
        List<object> chain,Stats stats)
    {
        Need(offer.Index==hist.Count+1 && offer.Action.Line==observed.Actual.Line);
        int n=owner.Ledger.Rows.Count;
        var result=owner.Native.Apply(offer.Action,offer.Index,observed.Actual);
        ++stats.NativeApply;
        Need(owner.Ledger.Rows.Count==n+1);
        var p=owner.Ledger.Rows[^1];
        Need(p.Index==result.Index && p.Action==result.Action && p.Audit==result.Audit && p.Outcome==result.Outcome &&
            p.Reason==result.Reason && p.Position==result.HeldAfter && (p.Fill is not null)==result.Filled &&
            result.ReservedBuyAfter==(p.Working is {Side:"buy"} w?w.Outstanding:0),"actualNative");
        string quote=System.Text.Json.JsonNamingPolicy.CamelCase.ConvertName(p.Audit.Result.ToString());
        var actual=new Journal(p.Index,p.Action,p.Outcome,p.Reason,p.Original,quote,observed.Meta);
        hist.Add(actual);
        if (p.Fill is { } f)
            fills.Add(new(p.Index,f.Id,f.OrderId,f.Side,f.Units,Minor(f.Price),quote,observed.Meta));
        chain.Add(new
        {
            owner.Spec.Key,phase=observed.Meta.Phase,line=observed.Meta.Line,
            nativeIndex=p.Index,p.Action.Id,order=p.Action.OrderId,p.Outcome,p.Reason,
            held=p.Position,reserved=result.ReservedBuyAfter,working=p.Working?.OrderId,
            cancelPending=p.Working?.CancelPending??false,fillUnits=p.Fill?.Units,fillMinor=p.Fill is { } paid?Minor(paid.Price):(int?)null,
            quoteResult=quote
        });
    }
}
