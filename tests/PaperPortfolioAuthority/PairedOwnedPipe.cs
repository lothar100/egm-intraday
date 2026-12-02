using System.Buffers.Binary;
using System.Diagnostics;
using System.Security.Cryptography;

internal static partial class PortfolioAuthority
{
    private const int PipeHeader=8, PipeStdoutMax=PipeHeader+MaxState, PipeStderrMax=64;
    private static ReadOnlySpan<byte> PipeMagic=>"EGPS1"u8;

    private static byte[] FrameSaved(SavedReply reply)
    {
        byte[]? body=reply.CopyRaw();
        byte[] framed=new byte[PipeHeader+(body?.Length??0)];
        PipeMagic.CopyTo(framed);
        if(body is not null)
        {
            framed[5]=1;
            BinaryPrimitives.WriteUInt16BigEndian(framed.AsSpan(6),checked((ushort)body.Length));
            body.CopyTo(framed,PipeHeader);
        }
        return framed;
    }
    private static SavedReply? UnframeSaved(byte[] frame)
    {
        if(frame.Length is <PipeHeader or >PipeStdoutMax || !frame.AsSpan(0,5).SequenceEqual(PipeMagic))return null;
        int n=BinaryPrimitives.ReadUInt16BigEndian(frame.AsSpan(6));
        if(frame.Length!=PipeHeader+n)return null;
        return frame[5] switch
        {
            0 when n==0=>SavedReply.Unavailable,
            1 when n is >=2 and <=MaxState=>SavedReply.Full(frame[PipeHeader..]),
            _=>null
        };
    }

    private sealed class BoundedPipe(Stream stream, int cap)
    {
        private readonly byte[] bytes=new byte[cap+1];
        private int count, eof;
        internal int Count=>Volatile.Read(ref count);
        internal bool Eof=>Volatile.Read(ref eof)==1;
        internal bool Overflow=>Count>cap;
        internal byte[] Snapshot()=>bytes[..Count];
        internal async Task Pump()
        {
            int n=0;
            do
            {
                int read=await stream.ReadAsync(bytes.AsMemory(n,bytes.Length-n)).ConfigureAwait(false);
                if(read==0){Volatile.Write(ref eof,1);return;}
                n+=read;
                Volatile.Write(ref count,n);
            }while(n<bytes.Length);
        }
    }

    private sealed class OwnedPipes : IDisposable
    {
        private readonly Task outputPump,errorPump,wait;
        private readonly Process child;
        private readonly BoundedPipe stdout,stderr;
        private bool stopped, disposed;
        private readonly long started=Stopwatch.GetTimestamp();
        internal OwnedPipes(ProcessStartInfo start)
        {
            child=Process.Start(start)??throw new Refusal("pipeStart");
            try
            {
                string prefix=$"/proc/{child.Id}";
                string stat=File.ReadAllText(prefix+"/stat");
                string[] fields=stat[(stat.LastIndexOf(')')+2)..].Split(' ');
                Ticks=long.Parse(fields[19],System.Globalization.CultureInfo.InvariantCulture);
                InPipe=Link(prefix,0);OutPipe=Link(prefix,1);ErrPipe=Link(prefix,2);
                Need(new[]{InPipe,OutPipe,ErrPipe}.Distinct(StringComparer.Ordinal).Count()==3,"pipeIdentity");
                stdout=new(child.StandardOutput.BaseStream,PipeStdoutMax);
                stderr=new(child.StandardError.BaseStream,PipeStderrMax);
                outputPump=stdout.Pump();errorPump=stderr.Pump();wait=child.WaitForExitAsync();
                Arguments=[start.FileName,..start.ArgumentList];
            }
            catch
            {
                if(!child.HasExited)child.Kill(entireProcessTree:false);
                _=child.WaitForExit(3000);
                child.Dispose();
                throw;
            }
        }

        private static string Link(string prefix,int fd)
        {
            string? link=new FileInfo(prefix+$"/fd/{fd}").LinkTarget;
            Need(link is not null && link.StartsWith("pipe:[",StringComparison.Ordinal) && link.EndsWith(']'),"pipeIdentity");
            return link!;
        }

        internal string[] Arguments {get;}
        internal int Pid=>child.Id;
        internal long Ticks {get;}
        internal string InPipe {get;}
        internal string OutPipe {get;}
        internal string ErrPipe {get;}
        internal int StdoutCount=>stdout.Count;
        internal int StderrCount=>stderr.Count;
        internal bool StdoutEof=>stdout.Eof;
        internal bool StderrEof=>stderr.Eof;
        internal bool Overflow=>stdout.Overflow||stderr.Overflow;
        internal bool Alive=>!child.HasExited;
        internal bool WaitObserved=>wait.IsCompletedSuccessfully;
        internal int? ActualExit=>WaitObserved?child.ExitCode:null;
        internal int RemainingLifetime(int ms)=>Math.Max(0,ms-(int)Math.Ceiling(Stopwatch.GetElapsedTime(started).TotalMilliseconds));
        internal bool Complete=>StdoutEof&&StderrEof&&WaitObserved&&!stopped;
        internal byte[] OutBytes()=>stdout.Snapshot();
        internal byte[] ErrorBytes()=>stderr.Snapshot();
        internal void Send(byte control)
        {
            var stream=child.StandardInput.BaseStream;
            stream.WriteByte(control);
            stream.Flush();
        }
        internal void CloseInput()=>child.StandardInput.Close();
        internal void Until(Func<bool> condition,int ms)
        {
            var start=Stopwatch.GetTimestamp();
            while(!condition())
            {
                Need(!outputPump.IsFaulted&&!errorPump.IsFaulted&&!wait.IsFaulted,"pipeRead");
                Need(Stopwatch.GetElapsedTime(start).TotalMilliseconds<ms,"pipeDeadline");
                Thread.Sleep(1);
            }
        }
        internal bool Gather(int milliseconds)
        {
            try { Until(()=>Complete||Overflow,milliseconds); }
            catch(Refusal) { return false; }
            return Complete&&!Overflow;
        }
        internal void StopOwned()
        {
            stopped=true;
            if(!child.HasExited)
            {
                try { child.Kill(entireProcessTree:false); }
                catch(InvalidOperationException) when(child.HasExited) { }
            }
            Need(child.WaitForExit(3000),"ownedPipeReap");
            Until(()=>WaitObserved&&(StdoutEof||stdout.Overflow)&&(StderrEof||stderr.Overflow),3000);
        }
        internal object Witness=>new{pid=Pid,startTicks=Ticks,argv=Arguments,startedMonotonic=started,
            elapsedMillis=Stopwatch.GetElapsedTime(started).TotalMilliseconds,stdinPipe=InPipe,stdoutPipe=OutPipe,
            stderrPipe=ErrPipe,stdoutEof=StdoutEof,stderrEof=StderrEof,waitObserved=WaitObserved,
            exit=ActualExit,ownedStopped=stopped,stdoutBytes=StdoutCount,stderrBytes=StderrCount,
            stdoutSha256=H(OutBytes()),stderrSha256=H(ErrorBytes()),stdout=Convert.ToBase64String(OutBytes()),
            stderr=Convert.ToBase64String(ErrorBytes())};

        public void Dispose()
        {
            if(disposed)return;
            disposed=true;
            if(!child.HasExited)StopOwned();
            child.Dispose();
        }
    }

    private static ProcessStartInfo ExactPipeStart(string host, params string[] args)
    {
        PathCheck(host);
        var p=new ProcessStartInfo(host){UseShellExecute=false,RedirectStandardInput=true,
            RedirectStandardOutput=true,RedirectStandardError=true,CreateNoWindow=true};
        p.Environment.Clear();
        p.Environment.Add("LANG","C");p.Environment.Add("LC_ALL","C");p.Environment.Add("TZ","UTC");
        p.Environment.Add("DOTNET_CLI_TELEMETRY_OPTOUT","1");p.Environment.Add("DOTNET_NOLOGO","1");
        foreach(string name in new[]{"HOME","TMPDIR"})
        {
            string value=Environment.GetEnvironmentVariable(name)??throw new Refusal("pipeEnvironment");
            PathCheck(value);p.Environment.Add(name,value);
        }
        foreach(string arg in args)p.ArgumentList.Add(arg);
        return p;
    }
    private static string PinPhysicalProgram(string path,string expected)
    {
        PathCheck(path);
        using var read=File.OpenRead(path);
        Need(Convert.ToHexStringLower(SHA256.HashData(read))==expected,"pipeProgramPin");
        return path;
    }
    private static OwnedPipes LaunchOneRead(string metadata,string store)
    {
        PathCheck(metadata); _=StorePath(store);
        string host=Environment.ProcessPath??throw new Refusal("pipeHost");
        string dll=typeof(PortfolioAuthority).Assembly.Location;
        PathCheck(dll);
        const string pin="634efbf2414144d140d6f59d167342c8b3b53b4c34346ed786dd0470ddc9a3cb";
        return new(ExactPipeStart(PinPhysicalProgram(host,pin),dll,"emit-paired-saved-once",metadata,store));
    }
    private static int EmitPairedOnce(string metadata,string store)
    {
        var e=LoadEnrollment(metadata);
        var stats=new SavedReadCounts();
        var r=ReadCurrentSaved(StorePath(store),e,stats);
        byte[] frame=FrameSaved(r);
        var output=Console.OpenStandardOutput();
        output.Write(frame);
        output.Flush();
        return 0;
    }
    private static string ResolveOwned(SavedClient client,SavedTicket request,OwnedPipes owned,int budget)
    {
        if(!owned.Gather(budget))
        {
            _=client.RevokeExactPending(request);
            owned.StopOwned();
            return owned.Overflow?"OutputLimitRevoked":"UnknownRevoked";
        }
        return DeliverOwned(client,request,owned);
    }
    private static string DeliverOwned(SavedClient client,SavedTicket request,OwnedPipes owned)
    {
        if(!owned.Complete||owned.Overflow)return "Pending";
        if(!client.Owns(request))return "NoOp";
        var r=owned.ActualExit==0&&owned.StderrCount==0?UnframeSaved(owned.OutBytes()):null;
        byte[]? image=r?.CopyRaw();
        client.Deliver(request,r??SavedReply.Unavailable);
        if(image is null)return "Unavailable";
        return client.Local.State=="verifiedAsOf"?$"FullC{client.Local.Pair!.Cut}":"InvalidImage";
    }
    private static object PipeLocal(SavedClient c)=>new{c.Local.State,c.Local.Reason,pair=c.Local.Pair?.Wire};
    private static int ClientPairedOnce(string metadata,string store)
    {
        var cnt=new SavedReadCounts();
        var c=new SavedClient(LoadEnrollment(metadata),cnt);
        Need(c.Attach(Epoch));
        var ticket=c.Issue();
        object prior=PipeLocal(c);
        using var child=LaunchOneRead(metadata,store);
        child.CloseInput();
        string outcome=ResolveOwned(c,ticket,child,child.RemainingLifetime(5000));
        Emit(new{kind="pairedSavedPipeClient",initial=prior,value=PipeLocal(c),outcome,
            bytes=cnt.Bytes,typed=cnt.Typed,consume=cnt.Consume,child=child.Witness});
        return c.Local.State=="verifiedAsOf"?0:1;
    }
}
