using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

internal sealed class SyntheticFencedPaperRefusal(string message) : IOException(message);

// Cooperative one-host, one-step synthetic assay. The latest file records
// the fence and exact native historical head, not operational paper balances.
internal static class SyntheticFencedPaper
{
    private const int Cut = 4, Age = 250;
    internal const string OriginEpoch = "incremental-fixture-epoch";
    internal const string SuccessorEpoch = "fenced-paper-fixture-epoch-2";
    private const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioSha = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee";
    private const string PolicySha = "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057";
    private const string CheckpointSha = "cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e";
    private const string HeadKind = "syntheticFencedPaperHead";
    private const string Ready = "readyForSingleFixtureStep";
    private const string Indeterminate = "stepIndeterminate";
    private const string Applied = "singleFixtureStepCommitted";
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 10 };

    private sealed record Head(int SchemaVersion, string Kind, int Generation, string Status,
        string CheckpointReceiptSha256, SnapshotFrame Frame);
    private sealed record Expected(int Generation, string RunId, string Epoch, int Revision, string SnapshotSha256);
    private sealed record NativeStep(int ActionIndex, string ActionId, string OrderId, long QuoteLine, long QuoteSequence,
        int FilledUnits, decimal UnitPrice, int HeldUnits, int ReservedBuyUnits);

    // This is an observation seam for the separate offline test host, not a
    // CLI or runtime authorization source. Public callers cannot install it.
    internal static void Execute(string mode, string[] args, Stream output, Action<string>? observe = null)
    {
        int positional = mode switch
        {
            "seed" => 6,
            "inspect" or "step" => 11,
            "claim" => 12,
            _ => -1
        };
        if (args.Length != positional)
            throw Refuse("invalid fixed synthetic fence operation");
        var expected = mode == "seed" ? null : ParseExpectation(args.AsSpan(6));
        if (mode == "claim" && args[^1] != SuccessorEpoch)
            throw Refuse("expected the sole explicitly selected successor fixture epoch");

        using var authority = Prepare(args[1], args[2], args[3], args[4], args[5]);
        var nativeR4 = Frame(authority);
        // Historical four-action reconstruction is complete, but the pending
        // native step has neither been invoked nor authorized yet.
        if (mode == "step") observe?.Invoke("preparedBeforeFence");

        Head head;
        byte[] persisted;
        NativeStep? step = null;
        using (var store = new FencedPaperStore(args[0], seed: mode == "seed", readOnly: mode == "inspect"))
        {
            if (mode == "seed")
            {
                head = new(1, HeadKind, 1, Ready, CheckpointSha, nativeR4);
                persisted = Encode(head);
                store.Commit(persisted, seed: true);
            }
            else
            {
                persisted = store.Read();
                head = Read(persisted, nativeR4);
                if (Tuple(head) != expected)
                    throw Refuse("stale generation, run, epoch, revision or exact native snapshot digest");
                if (mode != "inspect")
                {
                    if (head.Status != Ready || head.Frame.Snapshot.Revision != Cut)
                        throw Refuse("paper head is not eligible for another fixture step or claim");
                    if (mode == "claim")
                    {
                        if (head.Generation != 1)
                            throw Refuse("only the explicit generation-one to generation-two claim is supported");
                        authority.RebindEpoch(SuccessorEpoch);
                        var successor = Frame(authority);
                        if ((successor.Snapshot with { Epoch = OriginEpoch }) != nativeR4.Snapshot)
                            throw Refuse("native successor did not preserve the exact recovered predecessor");
                        head = head with { Generation = 2, Frame = successor };
                        persisted = Encode(head);
                        store.Commit(persisted);
                    }
                    else
                    {
                        if (head.Generation == 2)
                            authority.RebindEpoch(SuccessorEpoch);
                        if (Frame(authority) != head.Frame)
                            throw Refuse("active native predecessor did not match the checked generation");
                        // Persist fail-closed state before calling native work.
                        // If interrupted after this, no existing operation can
                        // make the store clean or run the step again.
                        store.Commit(Encode(head with { Status = Indeterminate }));
                        store.VerifyLock();
                        observe?.Invoke("beforeNativeAdvance");
                        if (authority.Advance(out var applied) != EngineStep.ActionPublished || applied is not { } action)
                            throw Refuse("one native fixture step did not complete; the head remains indeterminate");
                        observe?.Invoke("afterNativeAdvance");
                        var after = Frame(authority);
                        step = CheckApplied(head.Frame, after, action);
                        head = head with { Status = Applied, Frame = after };
                        persisted = Encode(head);
                        store.Commit(persisted);
                    }
                }
            }
        }

        // Receipt is prepared only after the exact operation and publication
        // succeeded. No interprocess/paper authorization is implied by stdout.
        var result = new
        {
            schemaVersion = 1, kind = "syntheticFencedPaperReceipt", operation = mode,
            head.Generation, head.Status, head.CheckpointReceiptSha256, head.Frame,
            committedHeadSha256 = SnapshotCodec.Hash(persisted),
            nativeStep = step, recoveryRequired = head.Status == Indeterminate,
            historicalOnly = true, syntheticOnly = true, controlsAvailable = false, tradingAuthority = false,
            automaticRecovery = false
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(result, Json));
        output.WriteByte((byte)'\n');
    }

    private static IncrementalRiskAuthority Prepare(string q, string s, string p, string c, string checkpointPin)
    {
        if (checkpointPin != CheckpointSha)
            throw Refuse("expected the separately retained exact native fixture checkpoint pin");
        var checkpoint = PinnedSyntheticInput.Read(c, 4096, checkpointPin, "paper fence checkpoint");
        var scenario = PaperScenario.DecodeCaptured(
            PinnedSyntheticInput.Read(q, 5105, QuoteSha, "paper fence quote input"),
            PinnedSyntheticInput.Read(s, 4096, ScenarioSha, "paper fence scenario input"));
        var policy = RiskPolicy.DecodeCaptured(PinnedSyntheticInput.Read(p, 4096, PolicySha, "paper fence policy input"));
        if (scenario.QuoteSha256 != QuoteSha || scenario.ScenarioSha256 != ScenarioSha ||
            policy.QuoteSha256 != QuoteSha || policy.ScenarioSha256 != ScenarioSha || policy.MaxPotentialUnits != 4)
            throw Refuse("native fixture inputs did not match their exact independent pins");
        var authority = new IncrementalRiskAuthority(scenario, policy, Age);
        try
        {
            for (int i = 0; i < Cut; i++)
                if (authority.Advance() != EngineStep.ActionPublished)
                    throw Refuse("native historical checkpoint prefix could not be reproduced");
            var frame = Frame(authority);
            var snapshot = frame.Snapshot;
            var state = snapshot.State;
            if (snapshot.Revision != Cut || snapshot.Epoch != OriginEpoch || state is not
                { Complete: false, HeldUnits: 2, ContingentBuyUnits: 2, PotentialUnits: 4, WorkingOrderId: "B",
                  LastAction: { Index: 4, Line: 4, Id: "C2", Type: "requestCancel", Outcome: "accepted" } } ||
                authority.LastQuoteLine != 4)
                throw Refuse("native recovered checkpoint was not the exact cancel-pending fixture");
            byte[] canonical = EngineCheckpoint.EncodeReceipt(snapshot.RunId, Cut, authority.LastQuoteLine,
                snapshot.Epoch, frame.SnapshotSha256);
            if (checkpoint.Length != canonical.Length + 1 || checkpoint[^1] != (byte)'\n' ||
                !checkpoint.AsSpan(0, canonical.Length).SequenceEqual(canonical))
                throw Refuse("retained checkpoint did not match the actual native reconstruction");
            return authority;
        }
        catch { authority.Dispose(); throw; }
    }

    private static Head Read(byte[] raw, SnapshotFrame r4)
    {
        using var doc = JsonDocument.Parse(raw, new JsonDocumentOptions { AllowDuplicateProperties = false, MaxDepth = 10 });
        var root = doc.RootElement;
        if (JsonSerializer.Deserialize<Head>(raw, Json) is not
            { SchemaVersion: 1, Kind: HeadKind, Generation: 1 or 2, CheckpointReceiptSha256: CheckpointSha } head ||
            !raw.AsSpan().SequenceEqual(Encode(head)))
            throw Refuse("committed head is not the exact canonical fenced paper record");
        var native = SnapshotCodec.Decode(System.Text.Encoding.UTF8.GetBytes(root.GetProperty("frame").GetRawText()));
        if (native != head.Frame)
            throw Refuse("committed paper frame does not match its verified wire");
        string epoch = head.Generation == 1 ? OriginEpoch : SuccessorEpoch;
        var prior = r4.Snapshot with { Epoch = epoch };
        var expected = head.Status switch
        {
            Ready or Indeterminate => prior,
            Applied => FixtureR5(prior),
            _ => throw Refuse("unrecognized or unavailable paper fence outcome")
        };
        if (native.Snapshot != expected)
            throw Refuse("committed paper head is not the exact expected fixture state");
        return head;
    }

    private static PaperSnapshot FixtureR5(PaperSnapshot prior) => prior with
    {
        Revision = Cut + 1,
        State = prior.State with
        {
            HeldUnits = 3, ContingentBuyUnits = 1, PotentialUnits = 4,
            LastAction = new(Cut + 1, 7, "F2", "fill", "accepted", null)
        }
    };

    private static NativeStep CheckApplied(SnapshotFrame r4, SnapshotFrame after, EvaluatedPaperAction step)
    {
        if (step.Index != Cut + 1 || step.Action is not
            { Line: 7, Type: "fill", Id: "F2", OrderId: "B", Side: null, Units: 1 } ||
            step.Audit is not { Line: 7, EntryDataReady: true, Quote.Sequence: 5, Quote.Ask: 100.05m } ||
            step is not { Filled: true, Outcome: "accepted", Reason: null, HeldAfter: 3, ReservedBuyAfter: 1, UnitCap: null } ||
            after.Snapshot != FixtureR5(r4.Snapshot))
            throw Refuse("applied native paper result was not the one exact expected F2 transition");
        return new(step.Index, step.Action.Id, step.Action.OrderId, step.Audit.Line, step.Audit.Quote.Sequence,
            step.Action.Units!.Value, step.Audit.Quote.Ask, step.HeldAfter, step.ReservedBuyAfter);
    }

    private static Expected ParseExpectation(ReadOnlySpan<string> args)
    {
        if (args[0] is not ("1" or "2") || !SnapshotCodec.IsDigest(args[1]) ||
            !SnapshotCodec.IsId(args[2]) || args[3] is not ("4" or "5") || !SnapshotCodec.IsDigest(args[4]))
            throw Refuse("expected the exact generation, run, epoch, revision and independent snapshot pin");
        return new(int.Parse(args[0], CultureInfo.InvariantCulture), args[1], args[2],
            int.Parse(args[3], CultureInfo.InvariantCulture), args[4]);
    }

    private static Expected Tuple(Head head) => new(head.Generation, head.Frame.Snapshot.RunId,
        head.Frame.Snapshot.Epoch, head.Frame.Snapshot.Revision, head.Frame.SnapshotSha256);
    private static SnapshotFrame Frame(IncrementalRiskAuthority native) => SnapshotCodec.Decode(native.Read()
        ?? throw Refuse("native fixture had no readable frame"));
    private static byte[] Encode(Head head) => [.. JsonSerializer.SerializeToUtf8Bytes(head, Json), (byte)'\n'];
    private static SyntheticFencedPaperRefusal Refuse(string reason) => new(reason);
}
