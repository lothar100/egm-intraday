using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record SyntheticDemoSource(string Kind, string Sha256, string Provenance);
internal sealed record SyntheticDemoPlan(int SchemaVersion, string Kind, bool SyntheticOnly, bool ControlsAvailable,
    string EvidenceRelationship, SyntheticDemoSource[] Sources, int CompletePaperStreamRevision,
    PresentedCursor SelectedHistoricalPaperCursor, string ForecastCaseId, int JevPlaybackStepMs,
    NativeWindow[] InitialWindows);

internal static class SyntheticDemoPresentation
{
    private const int PipeBytes = 8163;
    private const string PipeSha = "2aab145d33e5a82506faa40d9c122f6424658696369f7320783f911903e49fae";
    private const string Run = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747";
    private const string Epoch = "incremental-fixture-epoch";
    private const int Terminal = 12;
    private const int Selected = 4;
    private const string MainCapSha = "709bfe7a98649c0f1a170513a99685ed5a33c9bd703d99e1904306695e5dc2fb";
    private const string CompetingCapSha = "936a2700ec1a290bbbc25804fae2bba863e973b5197948c72955ca28dcf83ec8";

    internal static SyntheticDemoPlan Read(string pipe, string mainCap, string competingCap, string forecast, string forecastCase,
        out NativeWindow[] baseline, out RecordedUnitCapSection rules)
    {
        if (forecastCase is not ("equal-tops" or "late-at"))
            throw new InvalidDataException("Select a fixed synthetic demo forecast example.");
        // No model is exposed or GTK invoked until all independent validators return.
        var paper = ReadHistoricalPaper(pipe);
        rules = RecordedUnitCapPresentation.Load([(mainCap, MainCapSha), (competingCap, CompetingCapSha)]);
        var forecastPlan = RecordedForecastPresentation.Read(forecast, forecastCase);
        var paperWindows = NativePresentation.Build(paper).InitialWindows;
        baseline = [.. paperWindows, .. forecastPlan.InitialWindows];
        return new(1, "omarchyOfflineSyntheticDemo", true, false,
            "Independent examples; no shared clock, joined decision or current authority.",
            [
                new("completedPaperSnapshotPipe", PipeSha, "Fixed historical paper observation from a complete finite replay."),
                new("recordedPaperUnitCapMain", MainCapSha, "Completed paper simulator receipt; binary predicate outcomes."),
                new("recordedPaperUnitCapCompeting", CompetingCapSha, "Separate completed paper simulator receipt; includes not-evaluated actions."),
                new("recordedProbabilityReceiptReport", forecastPlan.ReportSha256, "Independent forecast receipt as-of case; no clock or verdict join.")
            ],
            Terminal, paper.Cursor, forecastPlan.CaseId, JevPlayback.TickMs, JevPlayback.Initial.WithWindow(baseline, rules));
    }

    private static DesktopProjection ReadHistoricalPaper(string path)
    {
        var bytes = new byte[PipeBytes + 1];
        using var file = File.OpenRead(path);
        int count = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (count != PipeBytes || SnapshotCodec.Hash(bytes.AsSpan(0, count)) != PipeSha)
            throw new InvalidDataException("Expected the exact complete synthetic demo snapshot pipe.");

        using var captured = new MemoryStream(bytes, 0, count, writable: false);
        var view = new SnapshotView();
        view.Attach(Run);
        SnapshotFrame? selected = null;
        for (int revision = 0; revision <= Terminal; ++revision)
        {
            var (status, raw) = SnapshotFraming.Read(captured);
            if (status != FrameReadStatus.Message || raw is null)
                throw new InvalidDataException("Incomplete synthetic demo snapshot framing.");
            var frame = SnapshotCodec.Decode(raw);
            if (frame.Snapshot is not { RunId: Run, Epoch: Epoch } ||
                frame.Snapshot.Revision != revision || frame.Snapshot.State.Complete != (revision == Terminal) ||
                !raw.AsSpan().SequenceEqual(SnapshotCodec.Encode(frame.Snapshot)) ||
                view.Receive(view.Request(), raw) != ReadDisposition.Applied)
                throw new InvalidDataException("Unexpected order or identity in the synthetic demo snapshot pipe.");
            if (revision == Selected) selected = frame;
        }
        if (SnapshotFraming.Read(captured).Status != FrameReadStatus.EndOfStream || selected is null)
            throw new InvalidDataException("Unexpected trailing synthetic demo snapshots.");
        return new(Run, new("selectedHistoricalFixture", Run, Epoch, Selected, selected.SnapshotSha256),
            selected.Snapshot.State);
    }
}
