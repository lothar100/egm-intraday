using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Egm.Snapshot;

public sealed record SnapshotAction(int Index, long Line, string Id, string Type, string Outcome, string? Reason);
public sealed record PaperProjection(string QuoteSha256, string ScenarioSha256, bool Complete, int HeldUnits,
    int ContingentBuyUnits, int PotentialUnits, int MaxPotentialUnits, string? WorkingOrderId, SnapshotAction? LastAction);
public sealed record PaperSnapshot(int SchemaVersion, string RunId, string Epoch, int Revision, PaperProjection State);
public sealed record SnapshotFrame(PaperSnapshot Snapshot, string SnapshotSha256);

public static class SnapshotCodec
{
    public const int ByteLimit = 2048;
    public static JsonSerializerOptions Json { get; } = MakeOptions();

    private static JsonSerializerOptions MakeOptions()
    {
        var options = new JsonSerializerOptions
        {
            PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
            UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
            AllowDuplicateProperties = false,
            RespectRequiredConstructorParameters = true,
            RespectNullableAnnotations = true
        };
        options.MakeReadOnly(populateMissingResolver: true);
        return options;
    }

    public static string Hash(ReadOnlySpan<byte> bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
    public static bool IsDigest(string s) => s.Length == 64 && s.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f');
    public static bool IsId(string s) => s.Length is >= 1 and <= 64 &&
        s.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-' or '.');

    public static byte[] Encode(PaperSnapshot snapshot)
    {
        var body = JsonSerializer.SerializeToUtf8Bytes(snapshot, Json);
        return JsonSerializer.SerializeToUtf8Bytes(new SnapshotFrame(snapshot, Hash(body)), Json);
    }

    public static SnapshotFrame Decode(byte[] bytes)
    {
        if (bytes.Length is < 1 or > ByteLimit) throw new InvalidDataException("Snapshot frame size.");
        var frame = JsonSerializer.Deserialize<SnapshotFrame>(bytes, Json);
        if (frame is null) throw new InvalidDataException("Missing snapshot frame.");
        var p = frame.Snapshot;
        var s = p.State;
        if (p.SchemaVersion != 1 || !IsDigest(p.RunId) || !IsId(p.Epoch) || p.Revision is < 0 or > 1001 ||
            (p.Revision == 1001 && !s.Complete) ||
            !IsDigest(s.QuoteSha256) || !IsDigest(s.ScenarioSha256) ||
            !IsDigest(frame.SnapshotSha256) ||
            frame.SnapshotSha256 != Hash(JsonSerializer.SerializeToUtf8Bytes(p, Json)) ||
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

public enum ReadDisposition { Applied, Repeat, Superseded, OlderRevision, ResetRequired, Invalid, Offline }
public readonly record struct ReadTicket(long Generation, long Number);

public sealed class SnapshotView
{
    private string? expectedRun;
    private long generation;
    private long latestTicket;
    private bool active;
    private bool firstRead;
    public SnapshotFrame? Current { get; private set; }
    public bool Stale { get; private set; } = true;

    public void Attach(string run)
    {
        if (!SnapshotCodec.IsDigest(run)) throw new ArgumentException("Select an explicit run digest.");
        ++generation;
        expectedRun = run;
        active = true;
        firstRead = true;
        Stale = true;
    }

    public void Disconnect()
    {
        ++generation;
        active = false;
        Stale = true;
    }

    public ReadTicket Request()
    {
        if (!active) throw new InvalidOperationException("Attach before requesting a snapshot.");
        return new(generation, ++latestTicket);
    }

    public ReadDisposition Receive(ReadTicket ticket, byte[]? response)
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
