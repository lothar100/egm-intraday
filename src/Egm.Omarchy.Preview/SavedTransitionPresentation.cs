using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record SavedTransition(SnapshotFrame Prior, SnapshotFrame? Restored, SnapshotFrame Latest);
internal sealed record SavedSnapshotIdentity(string Epoch, int Revision, string SnapshotSha256);
internal sealed record SavedTransitionWindowPlan(int SchemaVersion, string Kind, string Status, string SelectedRunId,
    string RequestedSuccessorEpoch, SavedSnapshotIdentity Prior, SavedSnapshotIdentity? Restored, SavedSnapshotIdentity Displayed,
    string ReplayInputStatus, bool AuthorityOutcomeObserved, bool ControlsAvailable, NativeWindow[] InitialWindows);

internal static class SavedTransitionPresentation
{
    private const int ByteLimit = 3 * SnapshotCodec.ByteLimit + 160;
    private const int CutRevision = 4;
    private const string EnvelopeKind = "persistedEpochTransition";

    internal static SavedTransitionWindowPlan Read(Stream input, string run, string oldEpoch, string successorEpoch, string priorSha)
    {
        if (!SnapshotCodec.IsDigest(run) || !SnapshotCodec.IsId(oldEpoch) || !SnapshotCodec.IsId(successorEpoch) ||
            oldEpoch == successorEpoch || !SnapshotCodec.IsDigest(priorSha))
            throw new InvalidDataException("Saved transition requires exact run, distinct epoch and predecessor SHA-256 pins.");
        var bytes = new byte[ByteLimit + 1];
        int count = input.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (count is < 1 or > ByteLimit) throw new InvalidDataException("Saved transition record byte limit.");
        return Present(Decode(bytes[..count], run, oldEpoch, successorEpoch, priorSha), successorEpoch);
    }

    private static SavedTransition Decode(byte[] raw, string run, string oldEpoch, string successorEpoch, string priorSha)
    {
        using var document = JsonDocument.Parse(raw, new JsonDocumentOptions { AllowDuplicateProperties = false, MaxDepth = 16 });
        var root = document.RootElement;
        if (root.ValueKind != JsonValueKind.Object)
            throw new InvalidDataException("Expected a saved transition record object.");
        if (!root.TryGetProperty("kind", out _))
        {
            var prior = DecodePrior(raw);
            return new(prior, null, prior);
        }

        if (root.EnumerateObject().Count() != 5 || root.GetProperty("schemaVersion").GetInt32() != 1 ||
            root.GetProperty("kind").GetString() != EnvelopeKind)
            throw new InvalidDataException("Invalid saved transition envelope schema.");
        var previous = DecodePrior(Bytes("old"));
        byte[] restoredBytes = Bytes("restored"), latestBytes = Bytes("latest");
        var restored = DecodeFrame(restoredBytes, run, successorEpoch);
        var latest = DecodeFrame(latestBytes, run, successorEpoch);
        if ((restored.Snapshot with { Epoch = oldEpoch }) != previous.Snapshot)
            throw new InvalidDataException("Saved restored anchor must equal the whole predecessor except epoch.");

        // Use the existing same-epoch revision/provenance validation on this one
        // captured historical pair. There is no feed, authority or connection.
        var watermark = new SnapshotView();
        watermark.Attach(run);
        if (watermark.Receive(watermark.Request(), restoredBytes) != ReadDisposition.Applied ||
            watermark.Receive(watermark.Request(), latestBytes) is not (ReadDisposition.Applied or ReadDisposition.Repeat))
            throw new InvalidDataException("Saved successor violates the restored watermark.");
        byte[] canonical = JsonSerializer.SerializeToUtf8Bytes(
            new { schemaVersion = 1, kind = EnvelopeKind, old = previous, restored, latest }, SnapshotCodec.Json);
        if (!raw.AsSpan().SequenceEqual(canonical)) throw new InvalidDataException("Noncanonical saved transition envelope.");
        return new(previous, restored, latest);

        byte[] Bytes(string field) => Encoding.UTF8.GetBytes(root.GetProperty(field).GetRawText());
        SnapshotFrame DecodePrior(byte[] source)
        {
            var frame = DecodeFrame(source, run, oldEpoch);
            if (frame.Snapshot.Revision != CutRevision || frame.Snapshot.State.Complete || frame.SnapshotSha256 != priorSha)
                throw new InvalidDataException("Saved transition predecessor is not the pinned incomplete cut 4.");
            return frame;
        }
    }

    private static SnapshotFrame DecodeFrame(byte[] bytes, string run, string epoch)
    {
        var frame = SnapshotCodec.Decode(bytes);
        if (frame.Snapshot.RunId != run || frame.Snapshot.Epoch != epoch ||
            !bytes.AsSpan().SequenceEqual(SnapshotCodec.Encode(frame.Snapshot)))
            throw new InvalidDataException("Saved transition frame is noncanonical or does not match its run and epoch pins.");
        return frame;
    }

    private static SavedTransitionWindowPlan Present(SavedTransition record, string requested)
    {
        var latest = record.Latest.Snapshot;
        var cursor = new PresentedCursor("validatedSnapshot", latest.RunId, latest.Epoch, latest.Revision,
            record.Latest.SnapshotSha256);
        var baseline = NativePresentation.Build(new(latest.RunId, cursor, latest.State));
        bool priorOnly = record.Restored is null;
        string capturedStatus = priorOnly
            ? $"Prior only. Successor epoch {requested} was requested, not observed."
            : $"Restored successor epoch {latest.Epoch} is recorded.";
        string replayInput = latest.State.Complete ? "complete" : "open";
        string badge = latest.State.Complete ? "COMPLETE" : "OPEN (not marked complete)";
        string heading = $"SAVED PAPER RESTART · HISTORICAL ONLY\n{capturedStatus}\n" +
            $"Replay input at saved revision: {badge}. Authority exit and current availability are not observed.\n\n";
        static SavedSnapshotIdentity Identity(SnapshotFrame frame) =>
            new(frame.Snapshot.Epoch, frame.Snapshot.Revision, frame.SnapshotSha256);
        var windows = baseline.InitialWindows.Select(window => window with
        {
            Title = window.Title.Replace("OFFLINE", "SAVED", StringComparison.Ordinal),
            Width = 760,
            Height = window.Role == "liveDisabled" ? 330 : 475,
            Body = heading + window.Body
        }).ToArray();

        return new(1, "omarchySavedTransitionWindowPlan", priorOnly ? "priorOnly" : "historical",
            latest.RunId, requested, Identity(record.Prior), record.Restored is { } restored ? Identity(restored) : null,
            Identity(record.Latest), replayInput, false, false, windows);
    }
}
