using System.Collections.Immutable;
using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

// The only producer is an already owned, validated, read-only native feed.
// This private fixture role has no broker, model, order or external transport surface.
internal sealed record ShadowBinding(
    string Owner, string Attachment, int Generation, string Run, string Epoch, int Revision,
    string SnapshotSha256, string Strategy, string StrategySha256, string RequestId, long IssueTick, long DeadlineTick);

internal sealed class ShadowTicket(ShadowBinding binding, string sha256)
{
    internal ShadowBinding Binding { get; } = binding;
    internal string Sha256 { get; } = sha256;
}

internal sealed record ShadowView(
    NativeWindowPlan Native, NativeWindow Detail, string Status, ImmutableArray<RecordedForecastRow> Rows,
    int ReceiptConsumptions, int InnerDecodes, long AuthoredObserverTick, long NativeVersion);

internal sealed class ShadowAdvisoryMailbox
{
    private const string OwnerTag = "fixture-owner";
    private const string Initial = "initial-owned", Replacement = "replacement-owned";
    private const string Strategy = "fixed-buy-candidates-v1";
    private const string StrategySha256 = "1617f039e364212f5c298a086ef7e642ccd995988dd87f2a83a3bfab697fd455";
    private const string Domain = "egm-private-shadow-advisory-ticket-v1";
    private const string NoCursor = "noVerifiedCursor", NoRequest = "noRequest", Waiting = "awaitingResult";
    private const string Showing = "observedSyntheticWeights", Expired = "expired", Rejected = "rejectedMalformed";
    private const string Detached = "viewDetached", Complete = "paperComplete", Ended = "inputEnded";
    private const int MaxBody = 256, MaxTickets = 16, LastFixtureTick = 40;

    private static readonly (string Key, string Label)[] Outcomes =
        [("targetFirst", "Target first"), ("stopFirst", "Stop first"), ("neitherByCutoff", "Neither by cutoff")];

    private readonly NativeReattachFeed owner;
    private readonly CurrentStreamAdvisory verifiedRules;
    private readonly object gate = new();
    // Only consumed/issued request names; retained bounded even after supersession.
    private readonly HashSet<string> issued = new(StringComparer.Ordinal);

    private NativeFeedUpdate last;
    private string attachment = Initial;
    private int generation, receipts, decodes;
    private long time;
    private bool detached, consumed;
    private string status = NoCursor;
    private ShadowTicket? turn;
    private ImmutableArray<RecordedForecastRow> rows = [];

    internal ShadowAdvisoryMailbox(NativeReattachFeed owner, CurrentStreamAdvisory verifiedRules)
    {
        this.owner = owner;
        this.verifiedRules = verifiedRules;
        last = owner.Latest;
        if (last.Version != 0 || last.EndReason is not null || last.Projection.State is not null)
            throw new InvalidOperationException("Expected a not-yet-attached private read-only native owner.");
    }

    internal void OpenInitial(long tick)
    {
        lock (gate)
        {
            if (generation != 0 || !CanTime(tick))
                throw new InvalidOperationException("Invalid private initial attachment.");
            owner.Start();
            generation = 1;
            time = tick;
            AcceptOwner(owner.Latest);
        }
    }

    internal bool ArmReplacement(long tick)
    {
        lock (gate)
        {
            if (generation != 1 || !CanTime(tick) || last.EndReason != "endOfStream" ||
                !owner.TryReattach(out var fresh, last.Version) || fresh is null)
                return false;
            attachment = Replacement;
            generation = 2;
            detached = false;
            Clear();
            time = tick;
            last = fresh;
            status = StatusFor(last);
            return true;
        }
    }

    internal void ObserveNative(long tick)
    {
        lock (gate)
        {
            if (generation == 0 || !CanTime(tick))
                throw new InvalidOperationException("Invalid private native observation clock.");
            time = tick;
            AcceptOwner(owner.Latest);
            Expire();
        }
    }

    internal void ObserveClock(long tick)
    {
        lock (gate)
        {
            if (generation == 0 || !CanTime(tick)) return;
            time = tick;
            AcceptOwner(owner.Latest);
            Expire();
        }
    }

    internal void DetachView(long tick)
    {
        lock (gate)
        {
            if (generation == 0 || detached || !CanTime(tick)) return;
            time = tick;
            detached = true;
            Clear();
            last = owner.Latest;
            status = StatusFor(last);
        }
    }

    internal ShadowTicket? Issue(string request, long tick, long deadline)
    {
        lock (gate)
        {
            if (generation == 0 || !CanTime(tick) || deadline <= tick || deadline > LastFixtureTick ||
                !SnapshotCodec.IsId(request) || issued.Count == MaxTickets || issued.Contains(request) ||
                !SameCursor(last, owner.Latest) || status != NoRequest || !Verified(last))
                return null;
            var c = last.Projection.Cursor;
            var b = new ShadowBinding(OwnerTag, attachment, generation, c.RunId!, c.Epoch!, c.Revision!.Value,
                c.SnapshotSha256!, Strategy, StrategySha256, request, tick, deadline);
            var ticket = new ShadowTicket(b, HashBinding(b));
            issued.Add(request);
            time = tick;
            consumed = false;
            turn = ticket;
            status = Waiting;
            return ticket;
        }
    }

    internal void Offer(ShadowTicket? grant, ShadowBinding claimed, long observedTick, byte[] body)
    {
        lock (gate)
        {
            // Never inspect, fingerprint, parse or charge arbitrary response bytes
            // for obsolete/mismatched/used capabilities, or accept their clock.
            if (grant is null || !ReferenceEquals(grant, turn) || consumed || claimed != grant.Binding ||
                status != Waiting || !CanTime(observedTick) || observedTick <= grant.Binding.IssueTick ||
                !SameCursor(last, owner.Latest) || !Verified(last))
                return;
            time = observedTick;
            if (Expire()) return;
            consumed = true;
            receipts = checked(receipts + 1);
            var values = ImmutableArray<RecordedForecastRow>.Empty;
            if (body is { Length: >= 1 and <= MaxBody })
            {
                decodes = checked(decodes + 1);
                values = Decode(body.AsSpan().ToArray(), grant.Sha256);
            }
            // A real worker may have changed cursor during this bounded decode.
            // Such an obsolete result is never attached to the newer view.
            var current = owner.Latest;
            if (!SameCursor(last, current))
            {
                AcceptOwner(current);
                return;
            }
            rows = values;
            status = rows.IsEmpty ? Rejected : Showing;
        }
    }

    internal ShadowView Read()
    {
        lock (gate)
        {
            var actual = owner.Latest;
            var same = SameCursor(last, actual);
            var state = same ? status : StatusFor(actual);
            var visible = same && state == Showing ? rows : ImmutableArray<RecordedForecastRow>.Empty;
            var native = NativePresentation.Build(actual.Projection, actual.EndReason);
            var exterior = native.InitialWindows.Single(w => w.Role == "detail");
            var rule = verifiedRules.Build(actual).InitialWindows.Single(w => w.Role == "detail").RecordedNativeRule;
            string explanation = Message(state);
            string technical = exterior.Body + "\n\n" + explanation;
            if (!visible.IsEmpty)
                technical += "\n" + string.Join("\n", visible.Select(w => $"{w.Label}: {w.BarText}"));
            // Leave existing Body/forecast fields and native windows alone.
            // RecordedForecastData would require a source-availability tick
            // that this fixture deliberately does not measure.
            var detail = exterior with { RecordedNativeRule = rule, StreamDetail = new(explanation, technical) };
            return new(native, detail, state, visible, receipts, decodes, time, actual.Version);
        }
    }

    private bool CanTime(long tick) => tick >= time && tick <= LastFixtureTick;
    private static bool Verified(NativeFeedUpdate value)
    {
        var (run, cursor, state) = value.Projection;
        return value.EndReason is null && cursor.Status == "validatedSnapshot" &&
            state is { Complete: false } && cursor.RunId == run &&
            cursor.Epoch is not null && cursor.Revision is >= 0 &&
            cursor.SnapshotSha256 is { } digest && SnapshotCodec.IsDigest(digest);
    }

    private static bool SameCursor(NativeFeedUpdate a, NativeFeedUpdate b) =>
        a.EndReason == b.EndReason && a.Projection == b.Projection;

    private void AcceptOwner(NativeFeedUpdate latest)
    {
        if (!SameCursor(last, latest))
        {
            Clear();
            status = StatusFor(latest);
        }
        last = latest;
    }

    private string StatusFor(NativeFeedUpdate latest) =>
        latest.EndReason is not null ? Ended : detached ? Detached :
        latest.Projection.Cursor.Status != "validatedSnapshot" ? NoCursor :
        latest.Projection.State is { Complete: true } ? Complete :
        Verified(latest) ? NoRequest : NoCursor;

    private bool Expire()
    {
        if (turn is not { } ticket || time < ticket.Binding.DeadlineTick) return false;
        Clear();
        status = Expired;
        return true;
    }

    private void Clear() { turn = null; consumed = false; rows = []; }

    private static string HashBinding(ShadowBinding b) => SnapshotCodec.Hash(Encoding.ASCII.GetBytes(
        FormattableString.Invariant($"{Domain}\n{b.Owner}\n{b.Attachment}\n{b.Generation}\n{b.Run}\n{b.Epoch}\n{b.Revision}\n{b.SnapshotSha256}\n{b.Strategy}\n{b.StrategySha256}\n{b.RequestId}\n{b.IssueTick}\n{b.DeadlineTick}\n")));

    private static ImmutableArray<RecordedForecastRow> Decode(byte[] raw, string expected)
    {
        if (raw.Length < 2 || raw[^1] != 10 || raw[^2] != (byte)'}') return [];
        var data = raw.AsSpan(0, raw.Length - 1);
        foreach (byte b in data)
            if (b is < 0x20 or > 0x7e) return [];
        try
        {
            var r = new Utf8JsonReader(data, new JsonReaderOptions { MaxDepth = 4 });
            if (!Read(ref r, JsonTokenType.StartObject) ||
                !Member(ref r, "schemaVersion"u8) || !Read(ref r, JsonTokenType.Number) ||
                !r.ValueSpan.SequenceEqual("1"u8) ||
                !Member(ref r, "shape"u8) || !Text(ref r, "syntheticReadOnlyShadowWeights"u8) ||
                !Member(ref r, "ticketSha256"u8) || !Text(ref r, Encoding.ASCII.GetBytes(expected)) ||
                !Member(ref r, "weightsPpm"u8) || !Read(ref r, JsonTokenType.StartArray))
                return [];
            Span<int> ppm = stackalloc int[3];
            int sum = 0;
            for (int i = 0; i < ppm.Length; i++)
            {
                if (!Read(ref r, JsonTokenType.Number) || !Digits(r.ValueSpan) ||
                    !r.TryGetInt32(out int value) || value is < 0 or > 1_000_000) return [];
                ppm[i] = value;
                sum += value;
            }
            if (sum != 1_000_000 || !Read(ref r, JsonTokenType.EndArray) ||
                !Read(ref r, JsonTokenType.EndObject) || r.Read()) return [];
            var ready = ImmutableArray.CreateBuilder<RecordedForecastRow>(3);
            for (int i = 0; i < ppm.Length; i++)
            {
                decimal percent = ppm[i] / 10_000m;
                ready.Add(new(Outcomes[i].Key, Outcomes[i].Label, ppm[i], percent,
                    percent.ToString("0.####", CultureInfo.InvariantCulture) + "%", ppm[i] / 1_000_000.0));
            }
            return ready.MoveToImmutable();
        }
        catch (JsonException) { return []; }
    }

    private static bool Digits(ReadOnlySpan<byte> value)
    {
        if (value.IsEmpty) return false;
        foreach (byte c in value) if (c is < (byte)'0' or > (byte)'9') return false;
        return true;
    }

    private static bool Read(ref Utf8JsonReader r, JsonTokenType type) => r.Read() && r.TokenType == type;
    private static bool Member(ref Utf8JsonReader r, ReadOnlySpan<byte> name) =>
        Read(ref r, JsonTokenType.PropertyName) && !r.ValueIsEscaped && r.ValueSpan.SequenceEqual(name);
    private static bool Text(ref Utf8JsonReader r, ReadOnlySpan<byte> value) =>
        Read(ref r, JsonTokenType.String) && !r.ValueIsEscaped && r.ValueSpan.SequenceEqual(value);

    private static string Message(string status) => status switch
    {
        NoCursor => "Shadow advisory waiting for a confirmed paper snapshot.",
        NoRequest => "No shadow advisory requested for this paper snapshot.",
        Waiting => "Waiting for a matching shadow advisory receipt.",
        Showing => "Synthetic shadow weights only. No Jev or provider call; not used for orders.",
        Expired => "Shadow advisory window expired. No current percentages.",
        Rejected => "Matching shadow advisory receipt was rejected. No current percentages.",
        Detached => "Shadow advisory view detached. No current percentages.",
        Complete => "Paper recording complete. No current shadow advisory percentages.",
        Ended => "Native fixture input ended. No current shadow advisory percentages.",
        _ => throw new InvalidOperationException("Unknown private shadow advisory state.")
    };
}
