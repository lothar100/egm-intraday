using System.Buffers.Binary;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using Egm.ChartObservations;

internal sealed class QuoteOwner
{
    internal const string Basis = "v1MarketMakerSpreadIncluded";
    internal const string Pair = "BTC-USD";
    internal const string Version = "v1";
    internal const string Origin = "controlledSynthetic";
    internal static bool Hex(string text, int length) =>
        text.Length == length && text.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f');
    internal static string Hash(byte[] b) => Convert.ToHexStringLower(SHA256.HashData(b));
    internal static void Need(bool ok, string detail)
    {
        if (!ok) throw new InvalidDataException(detail);
    }

    internal sealed record Quote(string BodySha256, string Bid, string Ask);
    internal sealed record Accepted(Quote Value, long LocalAcceptedAtTick)
    {
        public string Provenance => Origin;
        public string? SourceAge => null;
    }

    internal sealed class Ticket(object domain, int generation, string mode, string nonce, long deadline)
    {
        internal object Domain { get; } = domain;
        internal int Generation { get; } = generation;
        internal string Mode { get; } = mode;
        internal string Nonce { get; } = nonce;
        internal long Deadline { get; } = deadline;
    }

    private readonly object domain = new();
    private readonly string source;
    private readonly string childPath;
    private readonly string childPin;
    private readonly string[] modulePins;
    private const string Python = "/usr/bin/python3.13";
    private const string PythonPin = "889c603f0d17cb54060951bcf4c4f9b8c9ebd9e52b392c70209bbb9755d797d9";
    private Ticket? active;
    private OwnedChild? bound;
    private int generation;
    private long clock;
    internal Accepted? Current { get; private set; }
    internal Accepted? Historical { get; private set; }
    internal Ticket? Pending => active;
    internal int FramesChecked { get; private set; }
    internal int Decoded { get; private set; }

    internal QuoteOwner(string root, string[] pins)
    {
        source = root;
        childPath = Path.Combine(root, "tests/owned_quote_handoff/controlled_child.py");
        (childPin, modulePins) = (pins[0], pins[1..]);
        Need(pins.Length == 4 && pins.All(s => Hex(s, 64)), "producer role pins");
    }

    internal void SetClock(long tick)
    {
        Need(tick >= clock, "owner clock regressed");
        clock = tick;
    }

    internal Ticket Begin(string mode, string nonce, long deadline)
    {
        Need(active is null && deadline > clock && Hex(nonce, 32), "admit quote ticket");
        return active = new(domain, generation, mode, nonce, deadline);
    }

    internal Ticket Replace(string nonce, long deadline)
    {
        active = null;
        bound = null;
        ++generation;
        (Current, Historical) = (null, null);
        return Begin("reserved", nonce, deadline);
    }

    internal void RetireWithoutChild(Ticket ticket)
    {
        Need(ReferenceEquals(active, ticket) && bound is null && ticket.Mode == "reserved", "stale reservation");
        active = null;
    }

    internal OwnedChild Start(Ticket ticket)
    {
        Need(ReferenceEquals(active, ticket) && bound is null && clock < ticket.Deadline &&
             ticket.Mode is "complete" or "none" or "superseded" or "deadline" or "unclean" or "structural",
             "unowned child");
        Need(Hash(File.ReadAllBytes(Python)) == PythonPin && Hash(File.ReadAllBytes(childPath)) == childPin,
             "physical producer changed");
        string[] modules = ["ops/_owned_quote_handoff.py", "ops/robinhood_quote_pilot.py", "ops/inspect_robinhood_quote_fixture.py"];
        for (int i = 0; i < modules.Length; ++i)
        {
            string path = Path.Combine(source, modules[i]);
            Need(new FileInfo(path).LinkTarget is null && Hash(File.ReadAllBytes(path)) == modulePins[i],
                 "physical parser/encoder changed");
        }
        return bound = new OwnedChild(ticket, Python, childPath);
    }

    internal string Finish(OwnedChild result)
    {
        var ticket = result.Identity;
        if (!ReferenceEquals(active, ticket) || !ReferenceEquals(ticket.Domain, domain) ||
            ticket.Generation != generation || !ReferenceEquals(bound, result))
            return "superseded";
        if (!result.Terminal) return "pending";
        active = null;
        bound = null;
        if (!result.Clean) return Lose("unclean");
        if (clock >= ticket.Deadline) return Lose("expired");
        try
        {
            ++FramesChecked;
            Quote? quote = Frame(result.Stdout.Bytes(), ticket.Nonce);
            ++Decoded;
            if (quote is null) return Lose("none");
            Historical = Current ?? Historical;
            Current = new(quote, clock);
            return "quote";
        }
        catch (InvalidDataException) { return Lose("malformed"); }
    }

    private string Lose(string reason)
    {
        Historical = Current ?? Historical;
        Current = null;
        return reason;
    }

    internal static Quote? Frame(byte[] frame, string nonce)
    {
        Need(frame.Length is >= 8 and <= 512 && frame.AsSpan(0, 5).SequenceEqual("EGPQ1"u8) &&
             BinaryPrimitives.ReadUInt16BigEndian(frame.AsSpan(5)) == frame.Length - 7, "frame length");
        ReadOnlySpan<byte> body = frame.AsSpan(7);
        Need(body[^1] == 10, "frame delimiter");
        foreach (byte c in body[..^1]) Need(c is >= 33 and <= 126, "wire ASCII");
        string[] fields = Encoding.ASCII.GetString(body[..^1]).Split('|');
        Need(fields.Length is 5 or 8 &&
             fields[1] == Version && fields[2] == Pair && fields[3] == Basis &&
             Hex(fields[4], 32) && fields[4] == nonce, "frame scope");
        if (fields[0] == "N" && fields.Length == 5) return null;
        Need(fields[0] == "P" && fields.Length == 8 && Hex(fields[5], 64), "frame result");
        decimal bid = ObservedPriceSeries.PriceValue(fields[6]), ask = ObservedPriceSeries.PriceValue(fields[7]);
        Need(bid <= ask, "crossed display prices");
        return new(fields[5], fields[6], fields[7]);
    }
}

internal sealed class OwnedChild : IDisposable
{
    internal sealed class BoundedRead(Stream stream, int cap)
    {
        private readonly byte[] bytes = new byte[cap + 1];
        private int n, eof;
        internal int Count => Volatile.Read(ref n);
        internal bool Eof => Volatile.Read(ref eof) == 1;
        internal bool Overflow => Count > cap;
        internal byte[] Bytes() => bytes[..Count];

        internal async Task Pump()
        {
            int local = 0;
            while (local != bytes.Length)
            {
                int k = await stream.ReadAsync(bytes.AsMemory(local)).ConfigureAwait(false);
                if (k == 0)
                {
                    Volatile.Write(ref eof, 1);
                    return;
                }
                local += k;
                Volatile.Write(ref n, local);
            }
        }
    }

    private readonly long start = Stopwatch.GetTimestamp();
    private readonly Process child;
    private readonly Task stdoutPump, stderrPump, wait;
    private readonly string[] pipes;
    private readonly string ticks;
    private bool stopped;
    internal QuoteOwner.Ticket Identity { get; }
    internal BoundedRead Stdout { get; }
    internal BoundedRead Stderr { get; }
    internal bool WaitObserved => wait.IsCompletedSuccessfully;
    internal int? Status => WaitObserved ? child.ExitCode : null;
    internal bool Alive => !child.HasExited;
    // Failed gathers become terminal only after explicitly stopping/reaping this owner.
    internal bool Terminal => (Stdout.Eof && Stderr.Eof && WaitObserved) || stopped;
    internal bool Clean => !stopped && Terminal && Status == 0 && !Stdout.Overflow && Stderr.Count == 0;

    internal OwnedChild(QuoteOwner.Ticket ticket, string python, string script)
    {
        Identity = ticket;
        var plan = new ProcessStartInfo(python)
        {
            UseShellExecute = false, RedirectStandardInput = true, RedirectStandardOutput = true,
            RedirectStandardError = true, WorkingDirectory = Path.GetDirectoryName(script)!
        };
        foreach (string arg in new[] { "-I", "-B", script, ticket.Mode, ticket.Nonce }) plan.ArgumentList.Add(arg);
        plan.Environment.Clear();
        plan.Environment["LANG"] = "C";
        plan.Environment["LC_ALL"] = "C";
        plan.Environment["TZ"] = "UTC";
        child = Process.Start(plan) ?? throw new InvalidDataException("owned process start");
        try
        {
            // Only the handshake child is known blocked before these reads. Burst
            // children may exit immediately; use the parents' independently owned
            // redirected descriptors, not a late external PID lookup.
            var ins = Handle(child.StandardInput.BaseStream);
            var outs = Handle(child.StandardOutput.BaseStream);
            var errs = Handle(child.StandardError.BaseStream);
            pipes = [Link(ins), Link(outs), Link(errs)];
            QuoteOwner.Need(pipes.Distinct(StringComparer.Ordinal).Count() == 3, "owned pipe identities");
            ticks = start.ToString(System.Globalization.CultureInfo.InvariantCulture);
            Stdout = new(child.StandardOutput.BaseStream, 512);
            Stderr = new(child.StandardError.BaseStream, 0);
            stdoutPump = Stdout.Pump();
            stderrPump = Stderr.Pump();
            wait = child.WaitForExitAsync();
        }
        catch
        {
            StopOnlyChild();
            child.Dispose();
            throw;
        }
    }

    private static System.Runtime.InteropServices.SafeHandle? Handle(Stream s) => s switch
    {
        FileStream file => file.SafeFileHandle,
        System.IO.Pipes.PipeStream pipe => pipe.SafePipeHandle,
        _ => null
    };

    private static string Link(System.Runtime.InteropServices.SafeHandle? fd)
    {
        string? name = fd is null || fd.IsClosed ? null : new FileInfo("/proc/self/fd/" + fd.DangerousGetHandle()).LinkTarget;
        QuoteOwner.Need(name is not null && name.StartsWith("pipe:[", StringComparison.Ordinal) && name.EndsWith(']'), "anonymous owned pipe");
        return name!;
    }

    internal void Until(Func<bool> condition)
    {
        while (!condition())
        {
            QuoteOwner.Need(Stopwatch.GetElapsedTime(start).TotalSeconds < 4 ||
                (Stopwatch.GetElapsedTime(start).TotalSeconds < 6 && stopped), "owned quote deadline");
            QuoteOwner.Need(!stdoutPump.IsFaulted && !stderrPump.IsFaulted && !wait.IsFaulted, "owned stream failed");
            Thread.Sleep(1);
        }
        QuoteOwner.Need(Stopwatch.GetElapsedTime(start).TotalSeconds < (stopped ? 6 : 4), "owned quote deadline");
    }

    internal void Send(byte b)
    {
        child.StandardInput.BaseStream.WriteByte(b);
        child.StandardInput.BaseStream.Flush();
    }

    internal void EndInput() => child.StandardInput.Close();

    internal void Gather()
    {
        try
        {
            Until(() => Terminal || Stdout.Overflow || Stderr.Overflow);
            if (Stdout.Overflow || Stderr.Overflow) StopOnlyChild();
        }
        catch (InvalidDataException) { StopOnlyChild(); }
    }

    private void StopOnlyChild()
    {
        stopped = true;
        if (!child.HasExited)
        {
            try { child.Kill(entireProcessTree: false); }
            catch (InvalidOperationException) when (child.HasExited) { }
        }
        QuoteOwner.Need(child.WaitForExit(2000), "could not reap owned process");
    }

    internal object Physical() => new
    {
        sameProcessId = child.Id, ownerStartTick = ticks, pipes, stdoutBytes = Stdout.Count, stderrBytes = Stderr.Count,
        stdoutEof = Stdout.Eof, stderrEof = Stderr.Eof, waitObserved = WaitObserved, exit = Status,
        stdoutSha256 = QuoteOwner.Hash(Stdout.Bytes()), stderrSha256 = QuoteOwner.Hash(Stderr.Bytes()),
        stdout = Convert.ToBase64String(Stdout.Bytes()), stderr = Convert.ToBase64String(Stderr.Bytes()), stopped
    };

    public void Dispose()
    {
        if (!child.HasExited) StopOnlyChild();
        child.Dispose();
    }
}
