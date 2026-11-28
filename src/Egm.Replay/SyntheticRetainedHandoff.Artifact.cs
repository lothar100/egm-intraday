using System.Collections.Immutable;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

internal static partial class SyntheticRetainedHandoff
{
    private const string ArtifactKind = "syntheticHistoricalRetainedArtifact";
    private const string NativeRun = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747";
    private const string NativeEpoch = "incremental-fixture-epoch";
    private sealed record HistoryArtifact(int SchemaVersion, string Kind, bool SyntheticOnly, SnapshotFrame Floor,
        Receipt History, ImmutableArray<Delta> Records);

    internal static void CaptureArtifact(string quotes, string scenarioFile, string policyFile, int head, Stream output)
    {
        var (scenario, policy) = RiskRehearsal.LoadPinned(quotes, scenarioFile, policyFile);
        Require(head is 5 or 6 && scenario.QuoteSha256 == QuoteSha && scenario.ScenarioSha256 == ScenarioSha &&
            policy.PolicySha256 == PolicySha, "Expected the exact sealed inputs and head 5 or 6.");
        using var source = new Window(scenario, policy);
        source.AdvanceTo(4);
        var floor = source.GetSnapshot();
        source.AdvanceTo(head);
        var replay = source.Subscribe(floor.Cursor);
        Require(replay.Receipt.Watermark?.Revision == head && replay.Records.Length == head - 4,
            "Capture did not retain the complete requested history.");
        EmitArtifact(new HistoryArtifact(1, ArtifactKind, true, floor.Frame, replay.Receipt, replay.Records), output);
    }

    // This method has no fixture paths, quote parser, native producer, or advance operation.
    internal static void InspectArtifact(string path, int expectedHead, string independentHistorySha, Stream output)
    {
        Require(expectedHead is 5 or 6 && SnapshotCodec.IsDigest(independentHistorySha),
            "Supply the independently retained ordered history pin and exact head.");
        byte[] bytes = PaperScenario.ReadBounded(path, "retainedArtifactByteLimit", 16 << 10);
        var a = JsonSerializer.Deserialize<HistoryArtifact>(bytes, QuoteReplayReader.Json);
        Require(a is not null && a.SchemaVersion == 1 && a.Kind == ArtifactKind && a.SyntheticOnly,
            "Not a synthetic historical retained artifact.");
        var artifact = a!;
        if (artifact.Floor is null || artifact.History is null ||
            artifact.Records.IsDefault || artifact.Records.Any(d => d is null) ||
            artifact.History.OrderedTargets.IsDefault || artifact.History.OrderedTargets.Any(c => c is null))
            throw new InvalidDataException("Invalid typed historical retained members.");
        var canonical = JsonSerializer.SerializeToUtf8Bytes(artifact, QuoteReplayReader.Json);
        Require(bytes.Length == canonical.Length + 1 && bytes[^1] == (byte)'\n' &&
            bytes.AsSpan(0, canonical.Length).SequenceEqual(canonical),
            "Expected exact canonical historical retained artifact bytes.");
        var pin = SnapshotCodec.Hash(JsonSerializer.SerializeToUtf8Bytes(artifact.History, QuoteReplayReader.Json));
        Require(pin == independentHistorySha, "Ordered native history does not match the independent pin.");
        var floor = Decode(SnapshotCodec.Encode(artifact.Floor.Snapshot));
        var r = artifact.History;
        Require(floor.Frame == artifact.Floor && floor.Cursor == r.Anchor && r.Status == "available" && r.Reason is null &&
            floor.Cursor is { RunId: NativeRun, Epoch: NativeEpoch, Revision: 4 } &&
            floor.Frame.Snapshot.State is { Complete: false, QuoteSha256: QuoteSha, ScenarioSha256: ScenarioSha } &&
            r.Watermark is not null && r.Watermark.Revision == expectedHead && artifact.Records.Length == expectedHead - 4,
            "Historical retained scope, floor or head is not the selected exact cursor.");
        var observer = NewAttached(floor);
        var proof = observer.Receive(new(r, artifact.Records));
        Require(proof.Status == "batchApplied" && proof.Applied == expectedHead - 4 &&
            proof.Projection.Current is not null, "Historical retained chain failed complete verification.");
        var all = new List<SnapshotFrame>(artifact.Records.Length + 1) { floor.Frame };
        var scratch = floor;
        foreach (var update in artifact.Records)
        {
            scratch = Apply(scratch, update);
            all.Add(scratch.Frame);
        }
        Require(scratch.Frame == proof.Projection.Current, "Complete scratch history and final state disagree.");
        EmitArtifact(new
        {
            schemaVersion = 1, kind = "syntheticHistoricalRetainedArtifactInspection", syntheticOnly = true,
            historicalOnly = true, current = false, controlsAvailable = false, nativeReplayed = false,
            historySha256 = pin, floor = r.Anchor, head = r.Watermark, history = all
        }, output);
    }

    private static void EmitArtifact(object report, Stream output)
    {
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }
}
