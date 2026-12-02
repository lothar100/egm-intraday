using Egm.Replay;

internal static partial class PortfolioAuthority
{
    private const string SavedC4 = "57943eb9ccddbaffa12d7d38343f9316548f20a193b16a23223c35cb71f24620";
    private const string SavedC5 = "c0a2c202ded4c197717668fc1b2a7298831d156c0999620765efaa74cee309a2";

    private sealed class SavedReadCounts
    {
        internal int Captures, SourceTyped, Bytes, Typed, Consume;
    }

    private sealed record SavedBook(string Key,string Instrument,string Owner,int Position,int ReservedBuy,
        string? WorkingOrder,string EntryControl,string Cancellation);
    private sealed record SavedPair(string HeadSha256,int Revision,int Cut,string Receiver,string? PredecessorSha256,
        SavedBook A,SavedBook B)
    {
        internal object Wire=>new { schemaVersion=1,kind="pairedPaperSavedView",enrollmentSha256=EnrollmentPin,
            portfolioScope=Scope,HeadSha256,Revision,Cut,Receiver,PredecessorSha256,A,B,sharedAdmission="unavailable",
            availableCashCents=(int?)null,operatingAuthority=false };
    }

    // No caller-supplied revision, trust pin, or separately supplied book.
    private sealed class SavedReply
    {
        private readonly byte[]? captured;
        private SavedReply(byte[]? ownedCopy)=>captured=ownedCopy;
        internal static SavedReply Full(byte[] raw)
        {
            Need(raw.Length is >=2 and <=MaxState,"savedBound");
            return new SavedReply((byte[])raw.Clone());
        }
        internal static SavedReply Unavailable {get;}=new(null);
        internal byte[]? CopyRaw()=>captured is null?null:(byte[])captured.Clone();
    }

    private sealed class SavedAttachment
    {
        internal SavedAttachment(object audience,int generation)=>(Audience,Generation)=(audience,generation);
        internal object Audience {get;}
        internal int Generation {get;}
    }
    private sealed class SavedTicket
    {
        internal SavedTicket(SavedAttachment attachment,int request)=>(Attachment,Request)=(attachment,request);
        internal SavedAttachment Attachment {get;}
        internal int Request {get;}
    }
    private sealed record SavedLocal(string State,string? Reason,SavedPair? Pair);

    // Owner-serialized, one last immutable pair plus one exact pending request.
    // This closed fixture has no transport identity, login, or liveness API.
    private sealed class SavedClient(Enrolled enrollment,SavedReadCounts counts)
    {
        private readonly object audience=new();
        private SavedAttachment? attachment;
        private SavedTicket? pending;
        private int generation,request;
        private bool disposed;
        internal SavedLocal Local {get;private set;}=new("unattached",null,null);
        internal bool Quiescent=>attachment is null && pending is null;

        internal bool Attach(string epoch)
        {
            if(disposed || !string.Equals(epoch,Epoch,StringComparison.Ordinal) || attachment is not null)return false;
            attachment=new(audience,checked(++generation));
            request=0;
            if(Local.Pair is null)Local=new("empty",null,null);
            return true;
        }
        internal SavedTicket Issue()
        {
            if(attachment is null)throw new Refusal("detached");
            return pending=new(attachment,checked(++request));
        }
        internal bool Owns(SavedTicket ticket)=>!disposed && attachment is not null &&
            ReferenceEquals(ticket.Attachment.Audience,audience) &&
            ReferenceEquals(ticket.Attachment,attachment) &&
            ReferenceEquals(ticket,pending);
        internal bool RevokeExactPending(SavedTicket ticket)
        {
            if(!Owns(ticket))return false;
            pending=null;
            return true;
        }
        internal void Detach()
        {
            pending=null; attachment=null;
            Local=Local.Pair is null?new("unattached",null,null):new("historical","detached",Local.Pair);
        }
        internal void Dispose()
        {
            pending=null; attachment=null; disposed=true;
            Local=new("unattached",null,null);
        }
        internal void Deliver(SavedTicket ticket,SavedReply? reply)
        {
            if(!Owns(ticket))return;
            pending=null;
            ++counts.Consume;
            if(reply is null)
            {
                // No-content or external revision/digest-only claim has no
                // Full payload and cannot confirm any saved observation.
                if(Local.State=="verifiedAsOf")Historical("noContent");
                return;
            }
            byte[]? bytes=reply.CopyRaw();
            if(bytes is null){Historical("unavailable");return;}
            ++counts.Bytes;
            SavedPair current;
            try
            {
                current=DecodeSaved(bytes,enrollment,()=>++counts.Typed);
            }
            catch(Exception failure) when(Closed(failure))
            {
                Historical("invalidImage");return;
            }
            if(Local.Pair is { } last)
            {
                if(current.Revision<last.Revision){Historical("olderRevision");return;}
                if(current.Revision==last.Revision)
                {
                    if(current.HeadSha256!=last.HeadSha256){Historical("invalidImage");return;}
                    Local=new("verifiedAsOf",null,last);
                    return;
                }
                if(current.PredecessorSha256!=last.HeadSha256){Historical("invalidImage");return;}
            }
            Local=new("verifiedAsOf",null,current);
        }
        private void Historical(string reason)=>Local=new(Local.Pair is null?"empty":"historical",reason,Local.Pair);
    }

    private sealed class SavedSource(string path,Enrolled enrollment,SavedReadCounts counts)
    {
        internal SavedReply? Capture(SavedClient client,SavedTicket request)
        {
            if(!client.Owns(request))return null;
            return ReadCurrentSaved(path,enrollment,counts);
        }
    }

    private static SavedReply ReadCurrentSaved(string path,Enrolled enrollment,SavedReadCounts counts)
    {
        try
        {
            using var stable=new FencedPaperStore(path,seed:false,readOnly:true);
            byte[] body=stable.Read();
            ++counts.Captures;
            _=DecodeSaved(body,enrollment,()=>++counts.SourceTyped);
            return SavedReply.Full(body);
        }
        catch(Exception failure) when(Closed(failure))
        {
            return SavedReply.Unavailable;
        }
    }

    private static SavedPair DecodeSaved(byte[] body,Enrolled enrollment,Action onTyped)
    {
        Need(body.Length is >=2 and <=MaxState,"savedBound");
        string digest=H(body);
        string? prior=digest switch { SavedC4=>null,SavedC5=>SavedC4,_=>throw new Refusal("savedImagePin") };
        onTyped();
        var head=ReadHead(body,digest,prior,enrollment,new Stats());
        Need(head.Generation==(digest==SavedC4?1:2) && head.Books.Length==2,"savedRevision");
        static SavedBook Public(Book book)
        {
            var order=book.Native.Orders.Single();
            return new(book.Spec.Key,book.Spec.Instrument,book.Spec.Owner,book.Native.Position,book.Reserved,
                book.Native.WorkingId,"paused",order.CancelPending?"pending":order.Canceled>0?"confirmed":"none");
        }
        return new(digest,head.Generation,head.Cohort.Cut,head.Cohort.ReceiverUtc,head.Prior,Public(head.Books[0]),Public(head.Books[1]));
    }
}
