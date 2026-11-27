using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal interface INativeFeed
{
    NativeFeedUpdate Latest { get; }
    void Start();
    void Stop();
}

internal sealed record RestartAttachment(string SuccessorEpoch, string PredecessorDigest);

internal sealed class NativeReattachFeed : INativeFeed, IDisposable
{
    private readonly object gate = new();
    private readonly SnapshotView cursor = new();
    private readonly CancellationTokenSource cancellation = new();
    private readonly string run, epoch;
    private readonly RestartAttachment? restart;
    private LocalReattachPipe? initial, replacement;
    private NativeFeedUpdate latest;
    private int generation;
    private bool stopped, workerActive;

    internal NativeReattachFeed(string run, string epoch, int initialFd, int replacementFd, RestartAttachment? restart = null)
    {
        if (!SnapshotCodec.IsDigest(run) || !SnapshotCodec.IsId(epoch))
            throw new InvalidDataException("Select a pinned run digest and authority epoch.");
        if (restart is not null &&
            (!SnapshotCodec.IsId(restart.SuccessorEpoch) || restart.SuccessorEpoch == epoch ||
             !SnapshotCodec.IsDigest(restart.PredecessorDigest)))
            throw new InvalidDataException("Select a distinct successor epoch and the trusted predecessor snapshot digest.");
        this.restart = restart;
        this.run = run;
        this.epoch = epoch;
        (initial, replacement) = LocalReattachPipe.Open(initialFd, replacementFd, cancellation.Token);
        latest = new(0, 0, false, null, new(run, new("noSnapshot", null, null, null, null), null));
    }

    internal string ReattachLabel => restart is null ? "Reattach read-only input" : "Attach pinned restart";

    public NativeFeedUpdate Latest { get { lock (gate) return latest; } }

    public void Start()
    {
        LocalReattachPipe stream;
        int ticket;
        lock (gate)
        {
            if (stopped || initial is null) throw new InvalidOperationException("Initial attachment cannot be restarted.");
            stream = initial;
            initial = null;
            ticket = PrepareWorker();
        }
        Launch(stream, ticket);
    }

    internal bool TryReattach(out NativeFeedUpdate? armed, long? expectedVersion = null)
    {
        LocalReattachPipe stream;
        int ticket;
        lock (gate)
        {
            armed = null;
            if ((expectedVersion is not null && expectedVersion != latest.Version) || stopped || workerActive || generation != 1 || replacement is null ||
                latest.EndReason != "endOfStream" || !UsablePredecessor(cursor.Current))
                return false;
            stream = replacement;
            replacement = null;
            // A separate update makes the action visible even before the first new byte.
            // Neither pressing a menu item nor seeing an old frame clears stale status.
            latest = new(latest.Version + 1, 0, false, null, latest.Projection);
            armed = latest;
            ticket = PrepareWorker();
        }
        Launch(stream, ticket);
        return true;
    }

    private bool UsablePredecessor(SnapshotFrame? value) =>
        value is not null && (restart is null ||
            (value.Snapshot.Epoch == epoch && !value.Snapshot.State.Complete &&
             value.SnapshotSha256 == restart.PredecessorDigest));

    // Gate required. Only a terminal worker allows a second generation to be created.
    private int PrepareWorker()
    {
        workerActive = true;
        return ++generation;
    }

    private void Launch(LocalReattachPipe stream, int ticket)
    {
        try { new Thread(() => Pump(stream, ticket)) { IsBackground = true, Name = "EGM pinned local attachment" }.Start(); }
        catch
        {
            stream.Dispose();
            LocalReattachPipe? unusable = null;
            lock (gate)
            {
                if (!stopped && ticket == generation && ticket == 1)
                {
                    unusable = replacement;
                    replacement = null;
                }
            }
            unusable?.Dispose();
            lock (gate)
            {
                workerActive = false;
                if (!stopped && ticket == generation) PublishTerminal("readerFailure");
                Monitor.PulseAll(gate);
            }
            throw;
        }
    }

    public void Stop()
    {
        LocalReattachPipe? unstartedInitial, unused;
        lock (gate)
        {
            if (stopped) return;
            stopped = true;
            ++generation;
            unstartedInitial = initial;
            unused = replacement;
            initial = replacement = null;
            if (latest.EndReason is null) PublishTerminal("cancelled");
            Monitor.PulseAll(gate);
        }
        // No native join. The active read end still belongs to the worker; a bounded
        // poll and nonblocking read allow it to release its own descriptor on cancellation.
        cancellation.Cancel();
        unstartedInitial?.Dispose();
        unused?.Dispose();
    }

    public void Dispose() => Stop();

    internal NativeFeedUpdate WaitFor(Func<NativeFeedUpdate, bool> condition, bool idle = false)
    {
        long deadline = Environment.TickCount64 + 5000;
        lock (gate)
        {
            while (!condition(latest) || (idle && workerActive))
            {
                long left = deadline - Environment.TickCount64;
                if (left <= 0 || !Monitor.Wait(gate, TimeSpan.FromMilliseconds(left)))
                    throw new InvalidDataException("Timed out waiting for the bounded local attachment.");
            }
            return latest;
        }
    }

    private void PublishTerminal(string reason)
    {
        var v = latest.Projection;
        if (v.State is not null) v = v with { Cursor = v.Cursor with { Status = "staleLastKnown" } };
        latest = new(latest.Version + 1, latest.Frames, false, reason, v);
    }

    private void Pump(LocalReattachPipe stream, int ticket)
    {
        PipeViewReader? reader = null;
        string? failure = null;
        try
        {
            lock (gate)
            {
                if (stopped || ticket != generation) return;
                string selectedEpoch = ticket == 2 && restart is not null ? restart.SuccessorEpoch : epoch;
                SnapshotFrame? predecessor = ticket == 2 && restart is not null ? cursor.Current : null;
                reader = new PipeViewReader(run, stream, cursor, selectedEpoch, restart is not null, predecessor);
            }
            while (true)
            {
                lock (gate)
                {
                    if (stopped || ticket != generation) return;
                    latest = latest with { ReadPending = true };
                    Monitor.PulseAll(gate);
                }
                if (!reader.Next()) break;
                lock (gate)
                {
                    if (stopped || ticket != generation) return;
                    latest = new(latest.Version + 1, reader.Frames, false, null, reader.Projection);
                    Monitor.PulseAll(gate);
                }
            }
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
        catch (Exception) { failure = "readerFailure"; }
        finally
        {
            stream.Dispose();
            LocalReattachPipe? unusable = null;
            lock (gate)
            {
                if (!stopped && ticket == generation && ticket == 1 &&
                    (failure is not null || reader is null || reader.EndReason != "endOfStream" || !UsablePredecessor(cursor.Current)))
                {
                    unusable = replacement;
                    replacement = null;
                }
            }
            unusable?.Dispose();
            lock (gate)
            {
                workerActive = false;
                if (!stopped && ticket == generation)
                {
                    if (failure is not null || reader is null) PublishTerminal(failure ?? "readerFailure");
                    else latest = new(latest.Version + 1, reader.Frames, false, reader.EndReason, reader.Projection);
                }
                Monitor.PulseAll(gate);
            }
        }
    }
}
