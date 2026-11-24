using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal sealed record SnapshotAction(int Index, long Line, string Id, string Type, string Outcome, string? Reason);
internal sealed record PaperProjection(string QuoteSha256, string ScenarioSha256, bool Complete, int HeldUnits,
    int ContingentBuyUnits, int PotentialUnits, int MaxPotentialUnits, string? WorkingOrderId, SnapshotAction? LastAction);
internal sealed record PaperSnapshot(int SchemaVersion, string RunId, string Epoch, int Revision, PaperProjection State);
internal sealed record SnapshotFrame(PaperSnapshot Snapshot, string SnapshotSha256);

internal static class SnapshotCodec
{
    internal const int ByteLimit = 2048;
    internal static string Hash(ReadOnlySpan<byte> bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
    internal static bool IsDigest(string s) => s.Length == 64 && s.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f');
    internal static bool IsId(string s) => s.Length is >= 1 and <= 64 &&
        s.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-' or '.');

    internal static byte[] Encode(PaperSnapshot snapshot)
    {
        var body = JsonSerializer.SerializeToUtf8Bytes(snapshot, QuoteReplayReader.Json);
        return JsonSerializer.SerializeToUtf8Bytes(new SnapshotFrame(snapshot, Hash(body)), QuoteReplayReader.Json);
    }

    internal static SnapshotFrame Decode(byte[] bytes)
    {
        if (bytes.Length is < 1 or > ByteLimit) throw new InvalidDataException("Snapshot frame size.");
        var frame = JsonSerializer.Deserialize<SnapshotFrame>(bytes, QuoteReplayReader.Json);
        if (frame is null) throw new InvalidDataException("Missing snapshot frame.");
        var p = frame.Snapshot;
        var s = p.State;
        if (p.SchemaVersion != 1 || !IsDigest(p.RunId) || !IsId(p.Epoch) || p.Revision is < 0 or > 1001 ||
            (p.Revision == 1001 && !s.Complete) ||
            !IsDigest(s.QuoteSha256) || !IsDigest(s.ScenarioSha256) ||
            !IsDigest(frame.SnapshotSha256) ||
            frame.SnapshotSha256 != Hash(JsonSerializer.SerializeToUtf8Bytes(p, QuoteReplayReader.Json)) ||
            s.MaxPotentialUnits <= 0 || s.HeldUnits < 0 || s.ContingentBuyUnits < 0 ||
            (long)s.HeldUnits + s.ContingentBuyUnits != s.PotentialUnits || s.PotentialUnits > s.MaxPotentialUnits ||
            (s.WorkingOrderId is null ? s.ContingentBuyUnits != 0 : s.PotentialUnits == 0 || !IsId(s.WorkingOrderId)))
            throw new InvalidDataException("Invalid snapshot identity, content digest or exposure.");

        var expectedIndex = Math.Max(0, p.Revision - (s.Complete ? 1 : 0));
        if ((s.LastAction is null) != (expectedIndex == 0) || (s.Complete && p.Revision == 0) ||
            (expectedIndex == 0 && (s.PotentialUnits != 0 || s.WorkingOrderId is not null)) ||
            (s.LastAction is { } a &&
                (a.Index != expectedIndex || a.Line is < 1 or > 1000 || !IsId(a.Id) ||
                 a.Type is not ("submit" or "fill" or "requestCancel" or "confirmCancel") ||
                 a.Outcome is not ("accepted" or "rejected" or "duplicate") ||
                 (a.Outcome == "accepted" ? a.Reason is not null : a.Reason is null || !IsId(a.Reason)))))
            throw new InvalidDataException("Invalid snapshot action or completion cursor.");
        return frame;
    }
}

internal sealed class PaperSnapshotAuthority
{
    private readonly PaperSnapshot[] frames;
    private int cursor;
    internal PaperSnapshot Current => frames[cursor];
    internal string RunId => Current.RunId;

    internal PaperSnapshotAuthority(byte[] completedRiskReport, string epoch)
    {
        if (!SnapshotCodec.IsId(epoch)) throw new InvalidDataException("Invalid authority epoch.");
        string run = SnapshotCodec.Hash(completedRiskReport);
        var lines = System.Text.Encoding.UTF8.GetString(completedRiskReport).Split('\n', StringSplitOptions.RemoveEmptyEntries);
        using var summaryDoc = JsonDocument.Parse(lines[^1]);
        var summary = summaryDoc.RootElement;
        string quotes = summary.GetProperty("quoteSha256").GetString()!;
        string scenario = summary.GetProperty("scenarioSha256").GetString()!;
        int cap = summary.GetProperty("maxPotentialUnits").GetInt32();
        // Generated directly by the bounded risk engine, never from an untrusted client-supplied report.
        frames = new PaperSnapshot[lines.Length + 1];
        PaperProjection s = new(quotes, scenario, false, 0, 0, 0, cap, null, null);
        frames[0] = new(1, run, epoch, 0, s);
        for (int i = 0; i < lines.Length; ++i)
        {
            using var row = JsonDocument.Parse(lines[i]);
            var r = row.RootElement;
            bool complete = i == lines.Length - 1;
            var action = complete ? s.LastAction : new SnapshotAction(r.GetProperty("index").GetInt32(),
                r.GetProperty("line").GetInt64(), r.GetProperty("id").GetString()!, r.GetProperty("type").GetString()!,
                r.GetProperty("outcome").GetString()!, r.GetProperty("reason").GetString());
            s = s with
            {
                Complete = complete, HeldUnits = r.GetProperty("heldUnits").GetInt32(),
                ContingentBuyUnits = r.GetProperty("contingentBuyUnits").GetInt32(),
                PotentialUnits = r.GetProperty("potentialUnits").GetInt32(),
                WorkingOrderId = r.GetProperty("workingOrderId").GetString(), LastAction = action
            };
            frames[i + 1] = new(1, run, epoch, i + 1, s);
        }
    }

    internal bool Advance()
    {
        if (cursor == frames.Length - 1) return false;
        ++cursor;
        return true;
    }

    // In-process byte loopback only. Reads never change canonical engine state.
    internal byte[] Read() => SnapshotCodec.Encode(Current);
}

internal enum ReadDisposition { Applied, Repeat, Superseded, OlderRevision, ResetRequired, Invalid, Offline }
internal readonly record struct ReadTicket(long Generation, long Number);

internal sealed class SnapshotView
{
    private string? expectedRun;
    private long generation;
    private long latestTicket;
    private bool active;
    private bool firstRead;
    internal SnapshotFrame? Current { get; private set; }
    internal bool Stale { get; private set; } = true;

    internal void Attach(string run)
    {
        if (!SnapshotCodec.IsDigest(run)) throw new ArgumentException("Select an explicit run digest.");
        ++generation;
        expectedRun = run;
        active = true;
        firstRead = true;
        Stale = true;
    }

    internal void Disconnect()
    {
        ++generation;
        active = false;
        Stale = true;
    }

    internal ReadTicket Request()
    {
        if (!active) throw new InvalidOperationException("Attach before requesting a snapshot.");
        return new(generation, ++latestTicket);
    }

    internal ReadDisposition Receive(ReadTicket ticket, byte[]? response)
    {
        if (!active || ticket.Generation != generation || ticket.Number != latestTicket)
            return ReadDisposition.Superseded;
        // Consume the ticket even if its response is a transport failure.
        ++latestTicket;
        if (response is null) return Fail(ReadDisposition.Offline);

        SnapshotFrame frame;
        try { frame = SnapshotCodec.Decode(response); }
        catch (Exception error) when (error is JsonException or InvalidDataException or InvalidOperationException)
        { return Fail(ReadDisposition.Invalid); }
        var value = frame.Snapshot;
        if (value.RunId != expectedRun) return Fail(ReadDisposition.ResetRequired);
        if (Current is { } current)
        {
            var existing = current.Snapshot;
            if (existing.RunId == value.RunId && (existing.State.QuoteSha256 != value.State.QuoteSha256 ||
                existing.State.ScenarioSha256 != value.State.ScenarioSha256 ||
                existing.State.MaxPotentialUnits != value.State.MaxPotentialUnits))
                return Fail(ReadDisposition.Invalid);
            if (existing.RunId != value.RunId || existing.Epoch != value.Epoch)
            {
                if (!firstRead) return Fail(ReadDisposition.ResetRequired);
            }
            else
            {
                if (value.Revision < existing.Revision) return ReadDisposition.OlderRevision;
                if (value.Revision == existing.Revision)
                {
                    if (current.SnapshotSha256 != frame.SnapshotSha256) return Fail(ReadDisposition.Invalid);
                    firstRead = false;
                    Stale = false;
                    return ReadDisposition.Repeat;
                }
                if (existing.State.Complete)
                    return Fail(ReadDisposition.Invalid);
                if (value.State.Complete && value.Revision == existing.Revision + 1 &&
                    (value.State with { Complete = false }) != existing.State)
                    return Fail(ReadDisposition.Invalid);
            }
        }
        Current = frame;
        firstRead = false;
        Stale = false;
        return ReadDisposition.Applied;
    }

    private ReadDisposition Fail(ReadDisposition disposition)
    {
        Disconnect();
        return disposition;
    }
}
