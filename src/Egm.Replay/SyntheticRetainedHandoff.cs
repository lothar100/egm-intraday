using System.Collections.Immutable;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

// Opt-in finite fixture authority and receiver. No listener, credentials, commands, or durability.
internal static partial class SyntheticRetainedHandoff
{
    private const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioSha = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee";
    private const string PolicySha = "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057";
    private const string NextEpoch = "retained-handoff-next-epoch";
    private const int Retention = 3;

    private sealed record Cursor(string RunId, string Epoch, int Revision, string SnapshotSha256);
    private sealed record FullCapture(Cursor Cursor, SnapshotFrame Frame, ImmutableArray<byte> CanonicalBytes);
    private sealed record Delta(Cursor Previous, Cursor Next, bool Complete, int HeldUnits, int ContingentBuyUnits,
        int PotentialUnits, string? WorkingOrderId, SnapshotAction? LastAction);
    // The fixture retains this stamp vector from the actual source transaction separately
    // from the delivered payloads; it is not a signature, remote identity, or public API.
    private sealed record Receipt(string Status, string? Reason, Cursor Anchor, Cursor? Watermark,
        ImmutableArray<Cursor> OrderedTargets);
    private sealed record Transfer(Receipt Receipt, ImmutableArray<Delta> Records);
    private sealed record Projection(bool Stale, SnapshotFrame? Current, SnapshotFrame? LastKnown);
    private sealed record Observation(string Status, string? Reason, int Applied, Projection Projection);

    internal static void Write(string quotes, string scenarioFile, string policyFile, Stream output)
    {
        var (scenario, policy) = RiskRehearsal.LoadPinned(quotes, scenarioFile, policyFile);
        Require(scenario.QuoteSha256 == QuoteSha && scenario.ScenarioSha256 == ScenarioSha &&
            policy.PolicySha256 == PolicySha, "Expected the exact sealed synthetic handoff inputs.");
        using var source = new Window(scenario, policy);
        source.AdvanceTo(2);
        var pruned = source.GetSnapshot();
        source.AdvanceTo(3);
        var willBeFloor = source.GetSnapshot();
        source.AdvanceTo(4);
        var anchor = source.GetSnapshot();
        var reader = new Reader(anchor.Cursor.RunId);
        var first = reader.AttachFull(anchor, anchor.Cursor.Epoch);
        Require(first.Status == "snapshotAttached", "Initial immutable native snapshot was not attached.");

        // Advancing on another worker here guarantees native r5 commits after the full capture
        // and before Subscribe. There is no subscriber to receive it live and no wall-time test.
        Task.Run(() => source.AdvanceTo(5)).GetAwaiter().GetResult();
        var nativeFive = source.GetSnapshot();
        var firstReplay = source.Subscribe(anchor.Cursor);
        var beforeSubscribeResultConsumed = source.GetSnapshot();
        source.AdvanceTo(6);
        var nativeSix = source.GetSnapshot();
        var applyFirst = reader.Receive(firstReplay);
        var copied = firstReplay with { Records = [.. firstReplay.Records.Select(x => x with { })],
            Receipt = firstReplay.Receipt with { OrderedTargets = [.. firstReplay.Receipt.OrderedTargets] } };
        var retry = reader.Receive(copied);
        var nextReplay = source.Subscribe(nativeFive.Cursor);
        var applyNext = reader.Receive(nextReplay);
        var already = source.Subscribe(nativeSix.Cursor);
        var readCurrent = reader.Receive(already);
        Require(firstReplay.Receipt.Watermark == nativeFive.Cursor && firstReplay.Records.Length == 1 &&
            beforeSubscribeResultConsumed.Cursor == nativeFive.Cursor && applyFirst.Applied == 1 &&
            applyFirst.Projection.Current == nativeFive.Frame && nativeSix.Cursor.Revision == 6 &&
            retry.Status == "exactReplay" && retry.Applied == 0 && retry.Projection.Current == nativeFive.Frame &&
            applyNext.Applied == 1 && applyNext.Projection.Current == nativeSix.Frame &&
            readCurrent.Status == "alreadyAtWatermark" && readCurrent.Applied == 0,
            "Captured subscription was not a finite immutable source cut.");

        var floor = source.Subscribe(willBeFloor.Cursor);
        var floorReader = NewAttached(willBeFloor);
        var floorApplied = floorReader.Receive(floor);
        Require(floor.Records.Length == Retention && floorApplied.Projection.Current == nativeSix.Frame,
            "The exact oldest retained predecessor did not authorize a contiguous suffix.");
        var windowRefusals = new[]
        {
            Unavailable("pruned", pruned.Cursor, pruned, "retentionPruned"),
            Unavailable("future", anchor.Cursor with { Revision = 7 }, anchor, "futureCursor"),
            Unavailable("foreign-run", anchor.Cursor with { RunId = new string('a', 64) }, anchor, "foreignScope"),
            Unavailable("foreign-epoch", anchor.Cursor with { Epoch = "never-observed-epoch" }, anchor, "foreignScope"),
            Unavailable("oldest-wrong-digest", willBeFloor.Cursor with { SnapshotSha256 = new string('b', 64) },
                willBeFloor, "conflictingCursor"),
            Unavailable("current-wrong-digest", nativeSix.Cursor with { SnapshotSha256 = new string('b', 64) },
                nativeSix, "conflictingCursor")
        };

        var all = source.Subscribe(anchor.Cursor);
        Require(all.Records.Length == 2 && all.Records[0].Next == nativeFive.Cursor && all.Records[1].Next == nativeSix.Cursor,
            "Expected the authentic r4→r5→r6 receipt.");
        var x = all.Records[0];
        var y = all.Records[1];
        var bad = new (string Test, Transfer Wire)[]
        {
            ("r5-missing", all with { Records = [y] }),
            ("r6-truncated", all with { Records = [x] }),
            ("reordered", all with { Records = [y, x] }),
            ("duplicate-in-batch", all with { Records = [x, x, y] }),
            ("tail-wrong-parent", all with { Records = [x, y with { Previous = anchor.Cursor }] }),
            ("tail-changed-state", all with { Records = [x, y with { HeldUnits = 2, PotentialUnits = 2 }] }),
            ("tail-foreign-scope", all with { Records = [x, y with { Next = y.Next with { Epoch = "foreign-tail" } }] }),
            ("tail-rehashed-wrong-state", all with { Records = [x, RehashedWrongState(y, nativeSix)] }),
            ("false-watermark", all with { Receipt = all.Receipt with { Watermark = nativeFive.Cursor } }),
        };
        var payloadRefusals = bad.Select(test =>
        {
            var observer = NewAttached(anchor);
            var refusal = observer.Receive(test.Wire);
            var goodWithoutReset = observer.Receive(all);
            Require(refusal.Applied == 0 && refusal.Projection.Stale && refusal.Projection.Current is null &&
                refusal.Projection.LastKnown == anchor.Frame && goodWithoutReset.Reason == "fullSnapshotRequired" &&
                goodWithoutReset.Projection.LastKnown == anchor.Frame,
                "A malformed suffix became visible or a retry cleared reset-required.");
            return new { test.Test, refusal, goodWithoutReset };
        }).ToArray();

        var invalidPrefix = NewAttached(anchor);
        _ = invalidPrefix.Receive(bad[5].Wire); // real first delta, then corrupt final state
        var oldFull = invalidPrefix.AttachFull(anchor, anchor.Cursor.Epoch);
        var freshFull = invalidPrefix.AttachFull(nativeSix, nativeSix.Cursor.Epoch);
        source.AdvanceTo(7);
        var nativeSeven = source.GetSnapshot();
        var afterExplicitReset = invalidPrefix.Receive(source.Subscribe(nativeSix.Cursor));
        Require(oldFull.Reason == "fullSnapshotNotNewer" && oldFull.Projection.Stale &&
            freshFull.Status == "snapshotAttached" && freshFull.Projection.Current == nativeSix.Frame &&
            afterExplicitReset.Applied == 1 && afterExplicitReset.Projection.Current == nativeSeven.Frame,
            "Explicit full resnapshot did not fence the broken batch.");

        var epochReader = NewAttached(nativeSeven);
        source.Rebind(NextEpoch);
        var rebased = source.GetSnapshot();
        var oldEpoch = source.Subscribe(nativeSeven.Cursor);
        var oldEpochStatus = epochReader.Receive(oldEpoch);
        var mismatchedSelection = epochReader.AttachFull(rebased, nativeSeven.Cursor.Epoch);
        var newEpochAttach = epochReader.AttachFull(rebased, NextEpoch);
        var noNewEpochRecords = epochReader.Receive(source.Subscribe(rebased.Cursor));
        source.AdvanceTo(8);
        var nativeEight = source.GetSnapshot();
        var postEpoch = source.Subscribe(rebased.Cursor);
        var epochStep = epochReader.Receive(postEpoch);
        Require(oldEpoch.Records.IsEmpty && oldEpoch.Receipt.Reason == "foreignScope" &&
            oldEpochStatus.Applied == 0 && oldEpochStatus.Projection.LastKnown == nativeSeven.Frame &&
            mismatchedSelection.Reason == "fullSnapshotScopeMismatch" &&
            newEpochAttach.Status == "snapshotAttached" && noNewEpochRecords.Applied == 0 &&
            (rebased.Frame.Snapshot with { Epoch = nativeSeven.Cursor.Epoch }) == nativeSeven.Frame.Snapshot &&
            epochStep.Projection.Current == nativeEight.Frame && epochStep.Applied == 1,
            "Epoch change did not require a separately selected actual full snapshot.");

        var badFull = NewAttached(anchor).AttachFull(
            nativeSix with { CanonicalBytes = nativeSix.CanonicalBytes.RemoveAt(nativeSix.CanonicalBytes.Length - 1) },
            anchor.Cursor.Epoch);
        Require(badFull.Reason == "invalidFullSnapshot" && badFull.Projection.Stale &&
            badFull.Projection.LastKnown == anchor.Frame, "A corrupt full snapshot recovered a receiver.");

        source.AdvanceTo(9);
        var finalAnchor = source.GetSnapshot();
        source.AdvanceTo(12);
        var terminal = source.GetSnapshot();
        var finalSuffix = source.Subscribe(finalAnchor.Cursor);
        var terminalReader = NewAttached(finalAnchor);
        var finalApply = terminalReader.Receive(finalSuffix);
        Require(terminal.Frame.Snapshot.State.Complete && source.FinalRisk is not null &&
            finalApply.Applied == Retention && finalApply.Projection.Current == terminal.Frame,
            "Finite native replay did not reach its independent completion.");
        var report = new
        {
            schemaVersion = 1, kind = "syntheticRetainedHandoff", syntheticOnly = true, readOnly = true,
            listener = false, durableHistory = false, controlsAvailable = false, retentionTransitions = Retention,
            quoteSha256 = QuoteSha, scenarioSha256 = ScenarioSha, policySha256 = PolicySha,
            initial = new { anchor.Cursor, anchor.Frame },
            advanceBetweenCaptureAndSubscribe = nativeFive.Frame,
            sourceAfterFirstBatchWasCaptured = nativeSix.Frame,
            firstReplay, applyFirst, retry, nextReplay, applyNext, alreadyAtWatermark = new { already, readCurrent },
            exactFloor = new { floor, floorApplied }, windowRefusals, payloadRefusals,
            explicitResnapshot = new { oldFull, freshFull, afterExplicitReset, badFull },
            epochHandoff = new { oldEpoch, oldEpochStatus, mismatchedSelection, rebased = rebased.Frame,
                newEpochAttach, noNewEpochRecords, postEpoch, epochStep },
            completeSuffix = new { anchor = finalAnchor.Frame, finalSuffix, finalApply },
            terminal = terminal.Frame, finalRiskReportSha256 = source.FinalRisk
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');

        object Unavailable(string test, Cursor request, FullCapture original, string reason)
        {
            var transfer = source.Subscribe(request);
            var observer = NewAttached(original);
            var rejected = observer.Receive(transfer);
            Require(transfer.Receipt.Reason == reason && transfer.Receipt.Watermark is null &&
                transfer.Receipt.OrderedTargets.IsEmpty && transfer.Records.IsEmpty && rejected.Applied == 0 &&
                rejected.Projection.Stale && rejected.Projection.Current is null && rejected.Projection.LastKnown == original.Frame,
                "A rejected source cursor leaked retained records or current state.");
            return new { test, transfer, rejected };
        }
    }

    private static Delta RehashedWrongState(Delta original, FullCapture trueAfter)
    {
        var native = trueAfter.Frame.Snapshot;
        var changed = native with { State = native.State with { HeldUnits = 2, PotentialUnits = 2 } };
        var forged = Decode(SnapshotCodec.Encode(changed));
        return original with { Next = forged.Cursor, HeldUnits = 2, PotentialUnits = 2 };
    }

    private static Reader NewAttached(FullCapture anchor)
    {
        var r = new Reader(anchor.Cursor.RunId);
        Require(r.AttachFull(anchor, anchor.Cursor.Epoch).Status == "snapshotAttached", "Required known fixture anchor.");
        return r;
    }

    private static FullCapture Decode(byte[] bytes)
    {
        var native = SnapshotCodec.Decode(bytes);
        Require(bytes.AsSpan().SequenceEqual(SnapshotCodec.Encode(native.Snapshot)), "Expected canonical native snapshot bytes.");
        return new(new(native.Snapshot.RunId, native.Snapshot.Epoch, native.Snapshot.Revision, native.SnapshotSha256),
            native, [.. bytes]);
    }

    private static FullCapture Apply(FullCapture prior, Delta d)
    {
        var before = prior.Frame.Snapshot;
        if (d.Previous != prior.Cursor || before.State.Complete || d.Next.RunId != prior.Cursor.RunId ||
            d.Next.Epoch != prior.Cursor.Epoch || d.Next.Revision != prior.Cursor.Revision + 1)
            throw new InvalidDataException("Broken predecessor, scope or revision.");
        var state = before.State with
        {
            Complete = d.Complete, HeldUnits = d.HeldUnits, ContingentBuyUnits = d.ContingentBuyUnits,
            PotentialUnits = d.PotentialUnits, WorkingOrderId = d.WorkingOrderId, LastAction = d.LastAction
        };
        if (state.Complete && (state with { Complete = false }) != before.State)
            throw new InvalidDataException("Completed transition changed native state.");
        var proven = Decode(SnapshotCodec.Encode(before with { Revision = d.Next.Revision, State = state }));
        if (proven.Cursor != d.Next)
            throw new InvalidDataException("Transition bytes do not match the native target digest.");
        return proven;
    }

    private sealed class Window : IDisposable
    {
        private readonly object gate = new();
        private readonly IncrementalRiskAuthority native;
        private readonly Queue<Delta> history = new();
        private FullCapture current;

        internal Window(PaperScenario scenario, RiskPolicy policy)
        {
            native = new(scenario, policy, 250);
            current = ReadNative();
        }

        // current, its exact raw representation and its cursor are one lock-protected value.
        internal FullCapture GetSnapshot()
        {
            lock (gate) return current;
        }

        internal string? FinalRisk
        {
            get { lock (gate) return native.FinalRiskReportSha256; }
        }

        internal void AdvanceTo(int revision)
        {
            lock (gate)
            {
                Require(revision > current.Cursor.Revision && revision <= 12, "Non-forward fixture advance.");
                while (current.Cursor.Revision < revision)
                {
                    Require(native.Advance() is EngineStep.ActionPublished or EngineStep.Completed, "Native fixture did not advance.");
                    var after = ReadNative();
                    var s = after.Frame.Snapshot.State;
                    var delta = new Delta(current.Cursor, after.Cursor, s.Complete, s.HeldUnits,
                        s.ContingentBuyUnits, s.PotentialUnits, s.WorkingOrderId, s.LastAction);
                    Require(Apply(current, delta).CanonicalBytes.AsSpan().SequenceEqual(after.CanonicalBytes.AsSpan()),
                        "Derived update did not reconstruct the exact native bytes.");
                    history.Enqueue(delta);
                    if (history.Count > Retention) history.Dequeue();
                    current = after;
                }
            }
        }

        internal void Rebind(string epoch)
        {
            lock (gate)
            {
                native.RebindEpoch(epoch);
                current = ReadNative();
                history.Clear();
            }
        }

        internal Transfer Subscribe(Cursor anchor)
        {
            lock (gate)
            {
                Transfer Refuse(string reason) => new(new("resetRequired", reason, anchor, null, []), []);
                var until = current.Cursor;
                if (anchor.RunId != until.RunId || anchor.Epoch != until.Epoch)
                    return Refuse("foreignScope");
                if (anchor.Revision > until.Revision)
                    return Refuse("futureCursor");
                var oldest = history.TryPeek(out var h) ? h.Previous : until;
                if (anchor.Revision < oldest.Revision)
                    return Refuse("retentionPruned");
                var copied = history.Where(x => x.Previous.Revision >= anchor.Revision).ToImmutableArray();
                var actual = copied.IsEmpty ? until : copied[0].Previous;
                if (actual != anchor)
                    return Refuse("conflictingCursor");
                // Neither a lazy enumerator nor a mutable array escapes the same gate as the watermark.
                return new(new("available", null, anchor, until, [.. copied.Select(x => x.Next)]), copied);
            }
        }

        private FullCapture ReadNative() =>
            Decode(native.Read() ?? throw new InvalidDataException("Native fixture snapshot was unavailable."));

        public void Dispose()
        {
            lock (gate) native.Dispose();
        }
    }

    private sealed class Reader(string selectedRun)
    {
        private FullCapture? shown;
        private Transfer? accepted;
        private bool stale = true;

        internal Observation AttachFull(FullCapture capture, string explicitlySelectedEpoch)
        {
            FullCapture decoded;
            try { decoded = Decode([.. capture.CanonicalBytes]); }
            catch (Exception e) when (e is InvalidDataException or JsonException or InvalidOperationException)
            { return Refuse("invalidFullSnapshot"); }
            if (decoded.Cursor != capture.Cursor || decoded.Frame != capture.Frame ||
                decoded.Cursor.RunId != selectedRun || decoded.Cursor.Epoch != explicitlySelectedEpoch)
                return Refuse("fullSnapshotScopeMismatch");
            if (shown is { } old && old.Cursor.Epoch == decoded.Cursor.Epoch &&
                decoded.Cursor.Revision <= old.Cursor.Revision)
                return !stale && decoded.Cursor == old.Cursor
                    ? Observe("exactFullReplay", null, 0) : Refuse("fullSnapshotNotNewer");
            shown = decoded;
            stale = false;
            accepted = null;
            return Observe("snapshotAttached", null, 0);
        }

        internal Observation Receive(Transfer wire)
        {
            if (stale || shown is null) return Refuse("fullSnapshotRequired");
            if (wire.Receipt.Status != "available") return Refuse(wire.Receipt.Reason ?? "invalidReceipt");
            if (accepted is { } last && EqualTransfer(last, wire))
                return Observe("exactReplay", null, 0);
            var r = wire.Receipt;
            if (r.Anchor != shown.Cursor || r.Watermark is not { } until ||
                until.RunId != r.Anchor.RunId || until.Epoch != r.Anchor.Epoch ||
                until.Revision < r.Anchor.Revision || wire.Records.Length != until.Revision - r.Anchor.Revision ||
                wire.Records.Length != r.OrderedTargets.Length || wire.Records.Length > Retention)
                return Refuse("batchShapeMismatch");
            var scratch = shown;
            try
            {
                for (int i = 0; i < wire.Records.Length; i++)
                {
                    if (wire.Records[i].Next != r.OrderedTargets[i])
                        throw new InvalidDataException("Changed sealed native target stamp.");
                    scratch = Apply(scratch, wire.Records[i]);
                }
                if (scratch.Cursor != until)
                    throw new InvalidDataException("The payload tail did not reach the captured source watermark.");
            }
            catch (Exception e) when (e is InvalidDataException or JsonException or InvalidOperationException or OverflowException)
            {
                // A legal prefix is still not visible when a later item or the declared tail fails.
                return Refuse("unverifiedRetainedSuffix");
            }
            if (wire.Records.IsEmpty) return Observe("alreadyAtWatermark", null, 0);
            shown = scratch;
            accepted = wire;
            return Observe("batchApplied", null, wire.Records.Length);
        }

        private static bool EqualTransfer(Transfer a, Transfer b) =>
            a.Receipt.Status == b.Receipt.Status && a.Receipt.Reason == b.Receipt.Reason &&
            a.Receipt.Anchor == b.Receipt.Anchor && a.Receipt.Watermark == b.Receipt.Watermark &&
            a.Receipt.OrderedTargets.SequenceEqual(b.Receipt.OrderedTargets) && a.Records.SequenceEqual(b.Records);

        private Observation Refuse(string reason)
        {
            stale = true;
            return Observe("resetRequired", reason, 0);
        }

        private Observation Observe(string status, string? reason, int applied) =>
            new(status, reason, applied, new(stale, stale ? null : shown?.Frame, shown?.Frame));
    }

    private static void Require(bool condition, string reason)
    {
        if (!condition) throw new InvalidDataException(reason);
    }
}
