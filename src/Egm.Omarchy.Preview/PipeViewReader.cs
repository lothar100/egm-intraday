using Egm.Omarchy.Preview;
using System.Text.Json;
using Egm.Snapshot;

// Single-caller finite validator. It never invokes a UI or accepts engine controls.
internal sealed class PipeViewReader
{
    private readonly Stream input;
    private readonly string? pinnedEpoch;
    private readonly bool strictRevisions;
    private SnapshotFrame? requiredPredecessor;
    internal SnapshotView View { get; }
    internal string Run { get; }
    internal string? EndReason { get; private set; }
    internal int Frames { get; private set; }
    internal int Applied { get; private set; }
    internal int Repeats { get; private set; }
    internal int Older { get; private set; }
    internal bool Complete => View.Current?.Snapshot.State.Complete ?? false;
    internal bool Success => Complete && EndReason == "endOfStream";
    internal DesktopProjection Projection => new(Run, Preview.Cursor(View), View.Current?.Snapshot.State);

    internal PipeViewReader(string run, Stream input, SnapshotView? view = null, string? pinnedEpoch = null,
        bool strictRevisions = false, SnapshotFrame? requiredPredecessor = null)
    {
        Run = run;
        this.input = input;
        this.pinnedEpoch = pinnedEpoch;
        this.strictRevisions = strictRevisions;
        this.requiredPredecessor = requiredPredecessor;
        View = view ?? new();
        View.Attach(run);
    }

    internal bool Next()
    {
        if (EndReason is not null) return false;
        try
        {
            if (Frames == SnapshotFraming.MaximumSnapshots)
                return End(input.ReadByte() == -1 ? "endOfStream" : "frameCountLimit");
            var ticket = View.Request();
            var (status, payload) = SnapshotFraming.Read(input);
            if (status != FrameReadStatus.Message)
                return End(JsonNamingPolicy.CamelCase.ConvertName(status.ToString()));
            ++Frames;
            if (pinnedEpoch is not null)
            {
                SnapshotFrame decoded;
                try { decoded = SnapshotCodec.Decode(payload!); }
                catch (Exception error) when (error is JsonException or InvalidDataException or InvalidOperationException)
                { return End("invalid"); }
                if (decoded.Snapshot.RunId != Run || decoded.Snapshot.Epoch != pinnedEpoch)
                    return End("resetRequired");
                if (requiredPredecessor is { } prior)
                {
                    // The new epoch alone cannot authorize changing or rolling back the
                    // displayed state. Compare the entire decoded value except its epoch.
                    if ((decoded.Snapshot with { Epoch = prior.Snapshot.Epoch }) != prior.Snapshot)
                        return End("restartContinuityMismatch");
                    requiredPredecessor = null;
                }
                if (strictRevisions && View.Current is { } current &&
                    current.Snapshot.Epoch == decoded.Snapshot.Epoch &&
                    decoded.Snapshot.Revision < current.Snapshot.Revision)
                    return End("olderRevision");
                // An identical cached snapshot is not proof the replacement reader has advanced.
                // Keep stale status until a strictly newer validated fixture frame.
                if (View.Stale && View.Current?.SnapshotSha256 == decoded.SnapshotSha256)
                {
                    ++Repeats;
                    return true;
                }
            }
            var result = View.Receive(ticket, payload);
            if (result == ReadDisposition.Applied) ++Applied;
            else if (result == ReadDisposition.Repeat) ++Repeats;
            else if (result == ReadDisposition.OlderRevision) ++Older;
            else return End(JsonNamingPolicy.CamelCase.ConvertName(result.ToString()));
            return true;
        }
        catch (Exception error) when (error is IOException or ObjectDisposedException)
        {
            return End("ioError");
        }
    }

    private bool End(string reason)
    {
        EndReason = reason;
        View.Disconnect();
        return false;
    }
}

internal sealed record NativeFeedUpdate(long Version, int Frames, bool ReadPending, string? EndReason,
    DesktopProjection Projection);

// Keeps exactly one immutable latest update. Only the consumer thread may touch GTK.
internal sealed class NativePipeFeed(string run, Stream input) : INativeFeed
{
    private readonly object gate = new();
    private readonly PipeViewReader reader = new(run, input);
    private NativeFeedUpdate latest = new(0, 0, false, null, new(run,
        new("noSnapshot", null, null, null, null), null));
    private bool started, stopped;

    public void Start()
    {
        lock (gate)
        {
            if (started || stopped) throw new InvalidOperationException("Native pipe feed already closed or started.");
            started = true;
        }
        new Thread(Pump) { IsBackground = true, Name = "EGM fixture pipe reader" }.Start();
    }

    public NativeFeedUpdate Latest
    {
        get { lock (gate) return latest; }
    }

    internal NativeFeedUpdate WaitForFirstThenReading(TimeSpan timeout)
    {
        long until = Environment.TickCount64 + checked((long)timeout.TotalMilliseconds);
        lock (gate)
        {
            while (!(latest.Frames > 0 && latest.ReadPending) && latest.EndReason is null)
            {
                long left = until - Environment.TickCount64;
                if (left <= 0 || !Monitor.Wait(gate, TimeSpan.FromMilliseconds(left)))
                    throw new InvalidDataException("Native pipe close check did not reach its second read.");
            }
            if (!(latest.Frames > 0 && latest.ReadPending))
                throw new InvalidDataException("Native pipe ended before the blocked-read check.");
            return latest;
        }
    }

    public void Stop()
    {
        lock (gate)
        {
            if (stopped) return;
            stopped = true;
            // A kernel stdin read can still be blocked. Never join it on the UI/main thread.
            // Once the event loop exits, the background thread cannot keep the preview alive.
            if (latest.EndReason is null)
                MarkStale("cancelled");
            Monitor.PulseAll(gate);
        }
    }

    private void Pump()
    {
        try { ReadWhileActive(); }
        catch (Exception)
        {
            lock (gate)
            {
                if (!stopped) MarkStale("readerFailure");
                Monitor.PulseAll(gate);
            }
        }
    }

    private void MarkStale(string reason)
    {
        var projection = latest.Projection;
        if (projection.State is not null)
            projection = projection with { Cursor = projection.Cursor with { Status = "staleLastKnown" } };
        latest = new(latest.Version + 1, latest.Frames, false, reason, projection);
    }

    private void ReadWhileActive()
    {
        while (true)
        {
            lock (gate)
            {
                if (stopped) return;
                latest = latest with { ReadPending = true };
                Monitor.PulseAll(gate);
            }
            bool more = reader.Next();
            lock (gate)
            {
                if (stopped) return; // Never publish a read returning after close.
                latest = new(latest.Version + 1, reader.Frames, false, reader.EndReason, reader.Projection);
                Monitor.PulseAll(gate);
            }
            if (!more) return;
        }
    }
}
