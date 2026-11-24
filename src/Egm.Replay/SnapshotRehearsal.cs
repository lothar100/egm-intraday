using Egm.Snapshot;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal static class SnapshotRehearsal
{
    internal static void Write(string quotes, string scenario, string policy, int age, Stream output)
    {
        using var replay = new MemoryStream();
        RiskRehearsal.Run(quotes, scenario, policy, age, new QuoteReplayReader(age), replay);
        byte[] report = replay.ToArray();
        var authority = new PaperSnapshotAuthority(report, "fixture-epoch-1");
        string[] roles = ["explorer", "paper", "detail", "liveDisabled"];
        var views = roles.Select(_ => new SnapshotView()).ToArray();
        var checks = new List<string>();
        byte[] initial = authority.Read();
        foreach (var view in views)
        {
            view.Attach(authority.RunId);
            Observe(view, authority.Read(), ReadDisposition.Applied);
        }
        var initialDigests = views.Select(v => v.Current!.SnapshotSha256).ToArray();
        Verify(initialDigests.All(s => s == initialDigests[0]) && initial.AsSpan().SequenceEqual(authority.Read()) &&
               authority.Current.Revision == 0, "fourReadersShareOneReadOnlyState");

        Verify(authority.Advance(), "authorityAdvance");
        byte[] prior = authority.Read();
        var old = views[0].Request();
        var newer = views[0].Request();
        Observe(views[0], prior, newer, ReadDisposition.Applied);
        Observe(views[0], null, old, ReadDisposition.Superseded);
        Observe(views[0], prior, ReadDisposition.Repeat);
        Observe(views[0], initial, ReadDisposition.OlderRevision);
        Verify(!views[0].Stale && views[0].Current!.Snapshot.Revision == 1, "olderCallbacksAndRevisionsCannotRollBack");

        var pendingBeforeDisconnect = views[0].Request();
        foreach (var view in views) view.Disconnect();
        Verify(views.All(v => v.Stale && v.Current is not null), "keepStaleLastKnownOnDisconnect");
        while (authority.Advance()) { }
        var final = SnapshotCodec.Decode(authority.Read());
        Verify(final.Snapshot.State.Complete, "authorityCompletesWithZeroClients");

        views[0].Attach(authority.RunId);
        Observe(views[0], authority.Read(), views[0].Current!.Snapshot.Revision == final.Snapshot.Revision
            ? ReadDisposition.Repeat : ReadDisposition.Applied);
        Observe(views[0], null, pendingBeforeDisconnect, ReadDisposition.Superseded);
        Observe(views[0], prior, pendingBeforeDisconnect, ReadDisposition.Superseded);
        Verify(views[0].Current == final && !views[0].Stale, "reconnectLoadsLatestAndDropsOldGeneration");

        var next = new PaperSnapshotAuthority(report, "fixture-epoch-2");
        Observe(views[0], next.Read(), ReadDisposition.ResetRequired);
        Verify(views[0].Current == final && views[0].Stale, "epochChangeRequiresExplicitAttach");
        views[0].Attach(authority.RunId);
        Observe(views[0], next.Read(), ReadDisposition.Applied);
        Verify(views[0].Current!.Snapshot.Revision == 0 && !views[0].Stale, "explicitEpochResetReinitializesRevision");

        var previous = next.Current;
        // Everything below travels through the same codec and ticket path as the good snapshots.
        string otherRun = previous.RunId == new string('a', 64) ? new string('b', 64) : new string('a', 64);
        Reject(next, SnapshotCodec.Encode(previous with { RunId = otherRun }), ReadDisposition.ResetRequired);
        checks.Add("wrongRunCannotReplaceSelection");
        int alternateCap = previous.State.MaxPotentialUnits == int.MaxValue ? 1 : previous.State.MaxPotentialUnits + 1;
        Reject(next, SnapshotCodec.Encode(previous with { State = previous.State with { MaxPotentialUnits = alternateCap } }),
            ReadDisposition.Invalid);
        checks.Add("sameRunCannotChangeFrozenInputs");
        if (final.Snapshot.State.LastAction is { } a)
        {
            var changed = a with { Id = a.Id == "conflicting" ? "different" : "conflicting" };
            Reject(authority, SnapshotCodec.Encode(final.Snapshot with
            { State = final.Snapshot.State with { LastAction = changed } }), ReadDisposition.Invalid);
            checks.Add("sameRevisionConflictingDigestRejected");
        }
        Reject(next, SnapshotCodec.Encode(previous with { State = previous.State with { HeldUnits = 1 } }),
            ReadDisposition.Invalid);
        Reject(next, SnapshotCodec.Encode(previous with { Revision = 1, State = previous.State with
            { Complete = true, HeldUnits = 1, PotentialUnits = 1 } }), ReadDisposition.Invalid);
        checks.Add("validDigestCannotHideInvalidExposure");
        while (next.Current.Revision < final.Snapshot.Revision - 1) next.Advance();
        var last = next.Current;
        var falseCompletion = last with { Revision = last.Revision + 1, State = last.State with
        { Complete = true, HeldUnits = 1, ContingentBuyUnits = 0, PotentialUnits = 1, WorkingOrderId = null } };
        if (last.State.HeldUnits == 1 && last.State.ContingentBuyUnits == 0 &&
            last.State.PotentialUnits == 1 && last.State.WorkingOrderId is null)
            falseCompletion = falseCompletion with { State = falseCompletion.State with { HeldUnits = 0, PotentialUnits = 0 } };
        Reject(next, SnapshotCodec.Encode(falseCompletion), ReadDisposition.Invalid);
        checks.Add("consecutiveCompletionCannotChangeExposure");
        Reject(next, Replace(next.Read(), "\"schemaVersion\":1", "\"schemaVersion\":1,\"schemaVersion\":1"),
            ReadDisposition.Invalid);
        byte[] genesis = new PaperSnapshotAuthority(report, "fixture-epoch-2").Read();
        Reject(next, Replace(genesis, "\"heldUnits\":0", "\"heldUnits\":0,\"extra\":true"),
            ReadDisposition.Invalid);
        Reject(next, new byte[SnapshotCodec.ByteLimit + 1], ReadDisposition.Invalid);
        Reject(next, [0xff], ReadDisposition.Invalid);
        Reject(next, Replace(genesis, "\"heldUnits\":0", "\"heldUnits\":1"), ReadDisposition.Invalid);
        checks.Add("strictBoundedWireValidation");
        Reject(next, null, ReadDisposition.Offline);
        checks.Add("currentReadFailureMarksStale");

        var result = new
        {
            schemaVersion = 1, kind = "syntheticSnapshotRehearsal", bridge = "inProcessByteLoopback",
            paperOnly = true, controlsAvailable = false, roles, checks, initialSnapshotSha256 = initialDigests[0],
            finishedWithoutReaders = final,
            reconnectAfterEpochReset = views[0].Current
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(result, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');

        void Verify(bool condition, string name)
        {
            if (!condition) throw new InvalidDataException($"Snapshot rehearsal failed: {name}.");
            checks.Add(name);
        }
    }

    private static byte[] Replace(byte[] bytes, string from, string to) =>
        Encoding.UTF8.GetBytes(Encoding.UTF8.GetString(bytes).Replace(from, to, StringComparison.Ordinal));

    private static void Reject(PaperSnapshotAuthority a, byte[]? frame, ReadDisposition expected)
    {
        var view = new SnapshotView();
        view.Attach(a.RunId);
        Observe(view, a.Read(), ReadDisposition.Applied);
        var prior = view.Current;
        Observe(view, frame, expected);
        if (view.Current != prior || !view.Stale)
            throw new InvalidDataException("Invalid snapshot replaced last-known state.");
    }

    private static void Observe(SnapshotView view, byte[]? frame, ReadDisposition expected) =>
        Observe(view, frame, view.Request(), expected);

    private static void Observe(SnapshotView view, byte[]? frame, ReadTicket ticket, ReadDisposition expected)
    {
        var actual = view.Receive(ticket, frame);
        if (actual != expected)
            throw new InvalidDataException($"Snapshot rehearsal expected {expected}, observed {actual}.");
    }
}
