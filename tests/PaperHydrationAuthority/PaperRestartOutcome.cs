using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using static Egm.Replay.HydrationWire;

internal static partial class HydrationAuthority
{
    private const string RestartProtocol = "bae148f3074c758b7a2fa79d8e4d6f48e3382d0d5a59229cd18251d846c8e569";
    private const string IntentKind = "syntheticPaperRestartIntent";
    private const string PreparedKind = "syntheticPaperRestartPrepared";
    private const string ReleaseKind = "syntheticPaperRestartRelease";
    private const string AckKind = "syntheticPaperRestartAck";
    private const string StopKind = "syntheticPaperRestartPostCommit";
    private const string TerminalKind = "syntheticPaperRestartOriginalTerminal";
    private const int ReceiptLimit = 2048;
    private const int ReleaseLimit = 512;
    private const int AckLimit = 1024;
    private static readonly TimeSpan ReleaseWindow = TimeSpan.FromSeconds(6);

    private sealed record RestartIntent(int SchemaVersion, string Kind, string ProtocolSha256, string Nonce,
        string Mode, JsonElement[] Scope, string PriorSha256, string[] Ingress, string SourceTree,
        string HostSha256, string AuthoritySha256, string GuardSha256);
    private sealed record RestartPrepared(int SchemaVersion, string Kind, string IntentSha256, string Nonce,
        string PriorSha256, string NextSha256, int NextBytes, int NextGeneration, int NextRevision, string NextEpoch,
        string BootId, int Pid, long StartTicks, int HistoricalApply, JsonElement[][] Native);
    private sealed record RestartRelease(int SchemaVersion, string Kind, string IntentSha256, string PreparedSha256, string Nonce);
    private sealed record RestartAck(int SchemaVersion, string Kind, string IntentSha256, string PreparedSha256,
        string Nonce, string PriorSha256, string NextSha256, int NextBytes);
    private sealed record RestartTerminal(int SchemaVersion, string Kind, string IntentSha256, string PreparedSha256,
        string Nonce, string BootId, int Pid, long StartTicks, int WaitExit, bool StdoutEof, bool StderrEof,
        JsonElement[] Stdout, JsonElement[] Stderr);
    private sealed record RestartAttempt(RestartCaseDirectory Case, RestartIntent Intent, string IntentPin,
        string BootId, int Pid, long StartTicks);
    private sealed class RestartReleaseDeclined : IOException;
    private enum RestartBookState { Unavailable, Prior, Successor }
    private enum RestartAckState { NotObserved, NotVerified, Verified }
    private sealed record RestartOutcome(RestartBookState State, RecoveryBook? Book, RestartAckState Ack);

    private static bool RestartHex(string? text, int length) =>
        text is not null && text.Length==length && text.All(c=>c is >= '0' and <= '9' or >= 'a' and <= 'f');
    private static bool RestartBoot(string text) => Guid.TryParseExact(text,"D",out Guid value) && value.ToString("D")==text;
    private static string HashRestart(ReadOnlySpan<byte> bytes) => PinnedSyntheticInput.Hash(bytes);
    private static string RestartText(JsonElement value) => value.GetString() ?? throw new InvalidDataException();
    private static string? RestartNullText(JsonElement value) => value.GetString();
    private static int RestartNatural(JsonElement value)
    {
        Need(value.ValueKind==JsonValueKind.Number && value.GetRawText().All(char.IsAsciiDigit));
        return value.GetInt32();
    }
    private static long RestartLong(JsonElement value)
    {
        Need(value.ValueKind==JsonValueKind.Number && value.GetRawText().All(char.IsAsciiDigit));
        return value.GetInt64();
    }

    private static T ParseRestart<T>(byte[] raw, int limit) where T : class
    {
        Need(raw.Length is >= 2 && raw.Length<=limit && raw[^1]==(byte)'\n' &&
            Array.IndexOf(raw,(byte)'\n')==raw.Length-1 &&
            raw.All(b=>b==(byte)'\n' || b is >=32 and <=126));
        using var parsed=JsonDocument.Parse(raw,new JsonDocumentOptions{MaxDepth=8,AllowDuplicateProperties=false});
        var typed=parsed.RootElement.Deserialize<T>(QuoteReplayReader.Json);
        if(typed is null || !raw.AsSpan().SequenceEqual(Wire(typed)))throw new InvalidDataException();
        return typed;
    }

    private static RestartIntent ReadRestartIntent(RestartCaseDirectory at,string pin)
    {
        var r=ParseRestart<RestartIntent>(at.Read("intent.json",ReceiptLimit,pin),ReceiptLimit);
        Need(r.SchemaVersion==1 && r.Kind==IntentKind && r.ProtocolSha256==RestartProtocol &&
            RestartHex(r.Nonce,32) && (r.Mode is "ordinary" or "stopAfterCommit") && r.PriorSha256==RecoveryR5 &&
            RestartHex(r.SourceTree,40) && RestartHex(r.HostSha256,64) && RestartHex(r.AuthoritySha256,64) &&
            RestartHex(r.GuardSha256,64) && r.Scope.Length==8);
        var expected=new[]{HydrationWire.Run,HydrationWire.Book,HydrationWire.Owner,HydrationWire.Source,
            HydrationWire.Instrument,First};
        Need(r.Scope.Take(6).Select(RestartText).SequenceEqual(expected) && RestartNatural(r.Scope[6])==1 &&
            RestartNatural(r.Scope[7])==5 && r.Ingress.SequenceEqual([HydrationWire.Run,Roles[2].Pin,Roles[3].Pin]));
        return r;
    }

    private static RestartPrepared ReadRestartPrepared(byte[] raw,RestartIntent intent,string intentPin)
    {
        var p=ParseRestart<RestartPrepared>(raw,ReceiptLimit);
        Need(p.SchemaVersion==1 && p.Kind==PreparedKind && p.IntentSha256==intentPin && p.Nonce==intent.Nonce &&
            p.PriorSha256==intent.PriorSha256 && RestartHex(p.NextSha256,64) && p.NextSha256!=p.PriorSha256 &&
            p.NextBytes is >=1 and <=Limit && p.NextGeneration==2 && p.NextRevision==8 && p.NextEpoch==Second &&
            RestartBoot(p.BootId) && p.Pid>0 && p.StartTicks>0 && p.HistoricalApply==0 && p.Native.Length==3);
        for(int i=0;i<p.Native.Length;i++)
        {
            var r=p.Native[i];
            Need(r is { Length:14 } && RestartNatural(r[0])==6+i);
            Need(RestartText(r[1]) is "fill" or "submit" or "confirmCancel");
            _=RestartText(r[2]); _=RestartText(r[3]);
            string outcome=RestartText(r[4]);
            Need(outcome is "accepted" or "duplicate");
            if(outcome=="duplicate")
                Need(RestartNullText(r[5])=="duplicateId" && RestartNatural(r[6]) is >=1 and <=5);
            else Need(r[5].ValueKind==JsonValueKind.Null && r[6].ValueKind==JsonValueKind.Null);
            int held=RestartNatural(r[7]), reserve=RestartNatural(r[8]);
            Need((long)held+reserve<=Cap);
            _=RestartNullText(r[9]); _=r[10].GetBoolean();
            Need(RestartNatural(r[11]) is >=1 and <=3 && RestartLong(r[12])>0 && RestartHex(RestartText(r[13]),64));
        }
        return p;
    }

    private static RecoveryBook InspectPreparedSuccessor(byte[] raw, RestartPrepared p)
    {
        Need(raw.Length==p.NextBytes && HashRestart(raw)==p.NextSha256);
        var saved=Decode(raw,2);
        var book=ProjectRecoveryBook(saved);
        Need(book.Generation==p.NextGeneration && book.Index==p.NextRevision && book.Epoch==p.NextEpoch &&
             book.Predecessor==p.PriorSha256 && book.Control==PaperEntryControl.Paused);
        for(int i=0;i<p.Native.Length;i++)
        {
            var row=p.Native[i];
            var a=saved.Actions[5+i];
            Need(a.Index==RestartNatural(row[0]) && a.Action.Type==RestartText(row[1]) &&
                a.Action.Id==RestartText(row[2]) && a.Action.OrderId==RestartText(row[3]) &&
                a.Outcome==RestartText(row[4]) && a.Reason==RestartNullText(row[5]) &&
                a.OriginalIndex==(row[6].ValueKind==JsonValueKind.Null ? null : RestartNatural(row[6])) &&
                a.Action.Line==RestartNatural(row[11]));
        }
        var tail=p.Native[^1];
        Need(RestartNatural(tail[7])==book.Held && RestartNatural(tail[8])==book.Reserve &&
            RestartNullText(tail[9])==book.Working && tail[10].GetBoolean()==book.Order.CancelPending &&
            RestartNatural(tail[11])==saved.Frontier.Line && RestartLong(tail[12])==saved.Frontier.Sequence &&
            RestartText(tail[13])==saved.Frontier.RawLfSha256);
        return book;
    }

    private static int RunRestartAttempt(string[] args)
    {
        try
        {
            Need(args.Length==5);
            string input=args[1], store=args[2];
            Canonical(input); Canonical(store); Canonical(args[3]);
            Need(Path.GetFileName(store)=="hydration-book" && Path.GetDirectoryName(store)==Path.GetDirectoryName(args[3]));
            using var at=new RestartCaseDirectory(args[3]);
            string pin=args[4];
            var intent=ReadRestartIntent(at,pin);
            // Only an actual isolated intended runtime and three physically
            // owned descriptor pipes can present this attempt.
            string host=Environment.ProcessPath ?? throw new InvalidDataException();
            string assembly=Assembly.GetExecutingAssembly().Location;
            _=PinnedSyntheticInput.Read(host,4*1024*1024,intent.HostSha256,"restart host");
            _=PinnedSyntheticInput.Read(assembly,1024*1024,intent.AuthoritySha256,"restart authority");
            for(int fd=0;fd<3;fd++)Need(RestartCaseDirectory.IsPipe(fd));
            int pid=Environment.ProcessId;
            string proc=File.ReadAllText("/proc/self/stat");
            var fields=proc[(proc.LastIndexOf(')')+2)..].Split(' ',StringSplitOptions.RemoveEmptyEntries);
            long started=long.Parse(fields[19],CultureInfo.InvariantCulture);
            string boot=File.ReadAllText("/proc/sys/kernel/random/boot_id").TrimEnd('\n');
            Need(RestartBoot(boot) && started>0);
            return Continue(input,store,intent.PriorSha256,conflict:false,new RestartAttempt(at,intent,pin,boot,pid,started));
        }
        catch(Exception e) when(RecoveryInputFault(e))
        {
            Console.Error.WriteLine("Synthetic paper restart attempt declined; outcome unavailable.");
            return 2;
        }
    }

    private static int CompleteRestartAttempt(RestartAttempt attempt,StateStore state,string prior,byte[] raw,
        int history,SeenLedger ledger,QuoteCut[] quotes)
    {
        var wireRows=ledger.Rows.Select(r=>
        {
            var q=quotes.Single(q=>q.Audit.Line==r.Audit.Line);
            return new object?[]{r.Index,r.Action.Type,r.Action.Id,r.Action.OrderId,r.Outcome,r.Reason,r.Original,r.Position,
                r.Working is { Side:"buy" } buy ? buy.Outstanding : 0,r.Working?.OrderId,r.Working?.CancelPending??false,
                q.Audit.Line,q.Audit.Quote.Sequence,q.RawPin};
        }).ToArray();
        var prepared=new RestartPrepared(1,PreparedKind,attempt.IntentPin,attempt.Intent.Nonce,prior,HashRestart(raw),
            raw.Length,2,8,Second,attempt.BootId,attempt.Pid,attempt.StartTicks,history,
            JsonSerializer.SerializeToElement(wireRows,QuoteReplayReader.Json).Deserialize<JsonElement[][]>()!);
        byte[] preparedBytes=Wire(prepared);
        _=InspectPreparedSuccessor(raw,ReadRestartPrepared(preparedBytes,attempt.Intent,attempt.IntentPin));
        string preparedPin=HashRestart(preparedBytes);
        long since=Stopwatch.GetTimestamp();
        WriteRestartBytes(Console.OpenStandardError(),preparedBytes);
        try
        {
            try
            {
                byte[] received=ReadRestartRelease(since);
                byte[] expected=Wire(new RestartRelease(1,ReleaseKind,attempt.IntentPin,preparedPin,attempt.Intent.Nonce));
                if(!received.AsSpan().SequenceEqual(expected))throw new RestartReleaseDeclined();
                var captured=attempt.Case.Read("prepared.json",ReceiptLimit,preparedPin);
                if(!captured.AsSpan().SequenceEqual(preparedBytes))throw new RestartReleaseDeclined();
            }
            catch(Exception e) when(RecoveryInputFault(e)) { throw new RestartReleaseDeclined(); }
            state.CommitIfExpected(prior,raw,()=>
            {
                if(Stopwatch.GetElapsedTime(since)>=ReleaseWindow)throw new RestartReleaseDeclined();
            });
        }
        catch(RestartReleaseDeclined)
        {
            Console.Error.WriteLine("Synthetic paper restart release declined.");
            return 1;
        }

        if(attempt.Intent.Mode=="stopAfterCommit")
        {
            WriteRestartBytes(Console.OpenStandardError(),Wire(new{schemaVersion=1,kind=StopKind,
                intentSha256=attempt.IntentPin,preparedSha256=preparedPin,nonce=attempt.Intent.Nonce,nextSha256=prepared.NextSha256}));
            _=Raise(19);
            throw new InvalidDataException();
        }
        WriteRestartBytes(Console.OpenStandardOutput(),Wire(OriginalRestartAck(attempt.IntentPin,preparedPin,prepared)));
        return 0;
    }

    private static RestartAck OriginalRestartAck(string intentPin,string preparedPin,RestartPrepared p) =>
        new(1,AckKind,intentPin,preparedPin,p.Nonce,p.PriorSha256,p.NextSha256,p.NextBytes);

    private static byte[] ReadRestartRelease(long since)
    {
        byte[] buffer=new byte[ReleaseLimit+1];
        using var observed=new MemoryStream(ReleaseLimit+1);
        while(true)
        {
            var remaining=ReleaseWindow-Stopwatch.GetElapsedTime(since);
            if(remaining<=TimeSpan.Zero)throw new RestartReleaseDeclined();
            int ms=(int)Math.Ceiling(remaining.TotalMilliseconds);
            var fd=new RestartPollFd{Fd=0,Events=1};
            int ready=PollRestart(ref fd,1,ms);
            if(ready<0 && Marshal.GetLastPInvokeError()==4)continue;
            if(ready!=1 || (fd.Returned&(1|16))==0 || (fd.Returned&(8|32))!=0)throw new RestartReleaseDeclined();
            nint bytes=ReadRestartFd(0,buffer,(nuint)(buffer.Length-observed.Length));
            if(bytes<0 && Marshal.GetLastPInvokeError()==4)continue;
            if(bytes<0)throw new RestartReleaseDeclined();
            if(bytes==0)return observed.ToArray();
            observed.Write(buffer,0,checked((int)bytes));
            if(observed.Length>ReleaseLimit)throw new RestartReleaseDeclined();
        }
    }

    private static bool ReadRestartAck(RestartCaseDirectory at,string externalPin,string intentPin,
        string preparedPin,RestartIntent intent,RestartPrepared prepared,byte[] preparedRaw)
    {
        try
        {
            Need(intent.Mode=="ordinary");
            var t=ParseRestart<RestartTerminal>(at.Read("terminal.json",ReceiptLimit,externalPin),ReceiptLimit);
            Need(t.SchemaVersion==1 && t.Kind==TerminalKind && t.IntentSha256==intentPin && t.PreparedSha256==preparedPin &&
                t.Nonce==prepared.Nonce && t.BootId==prepared.BootId && t.Pid==prepared.Pid && t.StartTicks==prepared.StartTicks &&
                t.WaitExit==0 && t.StdoutEof && t.StderrEof);
            Need(t.Stdout.Length==2 && t.Stderr.Length==2);
            byte[] outRaw=at.Read("original-stdout.bin",AckLimit,RestartText(t.Stdout[1]));
            byte[] errRaw=at.Read("original-stderr.bin",ReceiptLimit,RestartText(t.Stderr[1]));
            Need(outRaw.Length==RestartNatural(t.Stdout[0]) && errRaw.Length==RestartNatural(t.Stderr[0]) &&
                outRaw.AsSpan().SequenceEqual(Wire(OriginalRestartAck(intentPin,preparedPin,prepared))) &&
                errRaw.AsSpan().SequenceEqual(preparedRaw));
            return true;
        }
        catch(Exception e) when(RecoveryInputFault(e)) { return false; }
    }

    private static int RunRestartOutcome(string[] args)
    {
        try
        {
            Need(args.Length==6);
            Canonical(args[1]); Canonical(args[2]);
            Need(Path.GetFileName(args[1])=="hydration-book" && Path.GetFileName(args[2])=="restart-attempt" &&
                Path.GetDirectoryName(args[1])==Path.GetDirectoryName(args[2]) &&
                RestartHex(args[3],64) && (args[4]=="none" || RestartHex(args[4],64)) &&
                (args[5]=="none" || RestartHex(args[5],64)));
        }
        catch(Exception e) when(RecoveryInputFault(e))
        {
            Console.Error.WriteLine("Synthetic paper restart outcome request declined.");
            return 2;
        }

        var result=ReadRestartOutcome(args[1],args[2],args[3],args[4],args[5]);
        WriteRestartBytes(Console.OpenStandardOutput(),Encoding.UTF8.GetBytes(FormatRestartOutcome(result)));
        return 0;
    }

    private static RestartOutcome ReadRestartOutcome(string bookPath,string casePath,string intentPin,string preparedPin,string terminalPin)
    {
        var unavailable=new RestartOutcome(RestartBookState.Unavailable,null,RestartAckState.NotVerified);
        try
        {
            using var at=new RestartCaseDirectory(casePath);
            var intent=ReadRestartIntent(at,intentPin);
            if(preparedPin=="none")return unavailable;
            byte[] preparation=at.Read("prepared.json",ReceiptLimit,preparedPin);
            var prepared=ReadRestartPrepared(preparation,intent,intentPin);
            using var saved=new StateStore(bookPath,readOnly:true);
            byte[] raw=saved.ReadCurrentForRestartInspection();
            string digest=HashRestart(raw);
            if(digest==intent.PriorSha256)
            {
                var prior=ProjectRecoveryBook(Decode(raw,1));
                if(terminalPin!="none" && ReadRestartAck(at,terminalPin,intentPin,preparedPin,intent,prepared,preparation))
                    return unavailable;
                return new(RestartBookState.Prior,prior,RestartAckState.NotObserved);
            }
            if(digest!=prepared.NextSha256)return unavailable;
            var verified=InspectPreparedSuccessor(raw,prepared);
            var ack=terminalPin=="none" ? RestartAckState.NotObserved :
                ReadRestartAck(at,terminalPin,intentPin,preparedPin,intent,prepared,preparation) ?
                RestartAckState.Verified : RestartAckState.NotVerified;
            return new(RestartBookState.Successor,verified,ack);
        }
        catch(Exception e) when(RecoveryInputFault(e)){ return unavailable; }
    }

    private static string FormatRestartOutcome(RestartOutcome result)
    {
        static string F(FormattableString text)=>text.ToString(CultureInfo.InvariantCulture);
        var book=result.Book;
        string saved=result.State switch
        {
            RestartBookState.Prior when book is not null=>F($"Previous saved paper book still present at inspection; restart result unconfirmed (r{book.Index})."),
            RestartBookState.Successor when book is not null=>F($"New saved paper book verified at inspection (r{book.Index})."),
            _=>"Restart outcome unavailable."
        };
        string exposure="Unknown.";
        if(book is not null)
        {
            string disposition=book.Cancellation==RecoveryCancellation.Pending?"pending":"confirmed";
            exposure=F($"{book.Held} held, {book.Reserve} reserved; cancellation {disposition} for {book.Order.OrderId} ({book.CancelAction}); {book.FillCount} fills.") +
                (book.Cancellation==RecoveryCancellation.Confirmed && book.Held>0?" Position remains open.":"");
        }
        string control=book is null?"Unknown.":"Paused. Historical paper state, not live authority.";
        string ack=result.Ack switch
        {
            RestartAckState.Verified=>"Verified original receipt.",
            RestartAckState.NotObserved=>"Not observed.",
            _=>"Not verified."
        };
        return $"Paper restart outcome · synthetic rehearsal\nSaved book: {saved}\nPaper exposure: {exposure}\nEntry control: {control}\nOriginal acknowledgement: {ack}\n";
    }

    private static void WriteRestartBytes(Stream stream,byte[] raw)
    {
        stream.Write(raw);
        stream.Flush();
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct RestartPollFd
    {
        public int Fd;
        public short Events;
        public short Returned;
    }
    [DllImport("libc",EntryPoint="poll",SetLastError=true)]
    private static extern int PollRestart(ref RestartPollFd fds,nuint n,int timeoutMs);
    [DllImport("libc",EntryPoint="read",SetLastError=true)]
    private static extern nint ReadRestartFd(int fd,[Out] byte[] buffer,nuint count);
}
