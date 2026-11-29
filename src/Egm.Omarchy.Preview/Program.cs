using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;
using Egm.Omarchy.Preview;

if (StrategyTimelineProjection.IsMode(args.FirstOrDefault()))
    return StrategyTimelineProjection.Run(args);

if (RecordedWatchlistPresentation.IsMode(args.FirstOrDefault()))
    return RecordedWatchlistPresentation.Run(args);

if (PaperOrderTelemetry.IsMode(args.FirstOrDefault()))
    return PaperOrderTelemetry.Run(args);

if (OrderedAdvisoryPresentation.IsMode(args.FirstOrDefault()))
    return OrderedAdvisoryPresentation.Run(args);

if (PaperHourMode.IsMode(args.FirstOrDefault()))
    return PaperHourMode.Run(args);

if (JointOperatorMode.IsMode(args.FirstOrDefault()))
    return JointOperatorMode.Run(args);

if (CurrentExplorerHistoryEntry.IsMode(args.FirstOrDefault()))
    return CurrentExplorerHistoryEntry.Run(args);

if (CurrentStreamAdvisoryEntry.IsMode(args.FirstOrDefault()))
    return CurrentStreamAdvisoryEntry.Run(args);

bool sameRunPlayback = args is ["--native-same-run-paper-playback-plan" or "--gtk-same-run-paper-playback", _]
    or ["--native-same-run-paper-playback-plan" or "--gtk-same-run-paper-playback", _, "--quote-clock-detail"];
if (!sameRunPlayback && args.FirstOrDefault() is "--native-same-run-paper-playback-plan" or "--gtk-same-run-paper-playback")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-same-run-paper-playback-plan|--gtk-same-run-paper-playback <receipt-report.json> [--quote-clock-detail]");
    return 2;
}
bool sameRunPaper = args is ["--native-same-run-paper-plan" or "--gtk-same-run-paper", _, _];
if (!sameRunPaper && args.FirstOrDefault() is "--native-same-run-paper-plan" or "--gtk-same-run-paper")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-same-run-paper-plan|--gtk-same-run-paper <receipt-report.json> <action-id>");
    return 2;
}
bool recordedProtection = args is ["--native-recorded-protection-plan" or "--gtk-recorded-protection", _, _];
if (!recordedProtection && args.FirstOrDefault() is "--native-recorded-protection-plan" or "--gtk-recorded-protection")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-recorded-protection-plan|--gtk-recorded-protection <receipt-report.json> <case-id>");
    return 2;
}
bool recordedPreflight = args is ["--native-recorded-preflight-plan" or "--gtk-recorded-preflight", _];
if (!recordedPreflight && args.FirstOrDefault() is "--native-recorded-preflight-plan" or "--gtk-recorded-preflight")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-recorded-preflight-plan|--gtk-recorded-preflight <receipt-report.json>");
    return 2;
}
bool syntheticDemo = args is ["--native-synthetic-demo-plan" or "--gtk-synthetic-demo", _, _, _, _, _];
if (!syntheticDemo && args.FirstOrDefault() is "--native-synthetic-demo-plan" or "--gtk-synthetic-demo")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-synthetic-demo-plan|--gtk-synthetic-demo <snapshots> <main-cap> <competing-cap> <forecast-report> <case-id>");
    return 2;
}
bool recordedForecast = args is ["--native-recorded-forecast-plan" or "--gtk-recorded-forecast", _, _];
if (!recordedForecast && args.FirstOrDefault() is "--native-recorded-forecast-plan" or "--gtk-recorded-forecast")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-recorded-forecast-plan|--gtk-recorded-forecast <receipt-report.json> <case-id>");
    return 2;
}
bool savedTransition = args is ["--native-saved-transition-plan" or "--gtk-saved-transition", _, _, _, _];
if (!savedTransition && args.FirstOrDefault() is "--native-saved-transition-plan" or "--gtk-saved-transition")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-saved-transition-plan|--gtk-saved-transition <run> <old-epoch> <successor-epoch> <old-digest> < committed-record");
    return 2;
}
bool archivedQuoteChart = args is ["--native-archived-quote-chart-plan" or "--gtk-archived-quote-chart",
    _, "--manifest-sha256", _, _, "--receipt-sha256", _];
if (!archivedQuoteChart && args.FirstOrDefault() is "--native-archived-quote-chart-plan" or "--gtk-archived-quote-chart")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-archived-quote-chart-plan|--gtk-archived-quote-chart <archive-dir> --manifest-sha256 <pin> <quote-receipt> --receipt-sha256 <pin>");
    return 2;
}
bool chartGtk = args is ["--gtk-recorded-quotes", _, _, "--sha256", _]
    or ["--gtk-recorded-quotes", _, _, "--sha256", _, "--clock", _, "--clock-sha256", _];
bool chartPlan = args is ["--native-recorded-quotes-plan", _, _, "--sha256", _]
    or ["--native-recorded-quotes-plan", _, _, "--sha256", _, "--clock", _, "--clock-sha256", _];
bool chartProbe = args is ["--gtk-recorded-quotes-probe"];
if (!chartGtk && !chartPlan && !chartProbe && args.FirstOrDefault() is
    "--gtk-recorded-quotes" or "--native-recorded-quotes-plan" or "--gtk-recorded-quotes-probe")
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-recorded-quotes-plan|--gtk-recorded-quotes <local-trace.json> <receipt.json> --sha256 <digest> [--clock <clock.json> --clock-sha256 <digest>]");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --gtk-recorded-quotes-probe");
    return 2;
}
bool gtkJev = args is ["--gtk", _, "--synthetic-jev"] or
    ["--gtk", _, "--synthetic-jev", "--rule-evidence", _, _] or
    ["--gtk", _, "--synthetic-jev", "--rule-evidence", _, _, "--rule-evidence", _, _];
bool jevPlan = args is ["--native-jev-playback-plan", _] or
    ["--native-jev-playback-plan", _, "--rule-evidence", _, _] or
    ["--native-jev-playback-plan", _, "--rule-evidence", _, _, "--rule-evidence", _, _];
bool jevProbe = args is ["--gtk-jev-probe"];
bool streamMode = args is ["--snapshot-stream", _];
bool recordMode = args is ["--historical-snapshot-record", _, _];
bool nativePlan = args is ["--native-plan", _];
bool nativeRun = args is ["--gtk", _];
bool nativeStream = args is ["--gtk-stream", _];
bool nativeStreamPlan = args is ["--native-stream-plan", _] or ["--native-stream-plan", _, "--close-check"];
bool gtkReattach = args is ["--gtk-local-reattach", _, _, _, _];
bool reattachPlan = args is ["--native-reattach-plan", _, _, _, _] or
    ["--native-reattach-plan", _, _, _, _, "--no-attach" or "--close-check" or "--release-check"];
bool gtkRestart = args is ["--gtk-local-restart", _, _, _, _, _, _];
bool restartPlan = args is ["--native-restart-plan", _, _, _, _, _, _] or
    ["--native-restart-plan", _, _, _, _, _, _, "--paced"];
bool restartMode = gtkRestart || restartPlan;
// Invalid shapes in the opt-in mode may have a protocol pipe wired to stdio.
// No usage or other diagnostic is emitted before that contract is verified.
if (args.Length > 0 && (args[0] is "--gtk-local-reattach" or "--native-reattach-plan" or "--gtk-local-restart" or "--native-restart-plan") &&
    !gtkReattach && !reattachPlan && !restartMode)
    return 1;
bool nativeProbe = args is ["--gtk-probe"] or ["--gtk-paper-archive-probe"];
bool paperRecap = args is ["--paper-recap", _, "--sha256", _];
bool wholeArchive = args is ["--paper-archive", _, "--manifest-sha256", _];
bool compareArchives = args is ["--compare-paper-archives" or "--native-paper-comparison-plan" or "--gtk-paper-comparison",
    _, "--baseline-manifest-sha256", _,
    _, "--candidate-manifest-sha256", _];
bool wholeArchivePlan = args is ["--native-paper-archive-plan", _, "--manifest-sha256", _];
bool wholeArchiveGtk = args is ["--gtk-paper-archive", _, "--manifest-sha256", _];
bool archiveNativePlan = args is ["--native-paper-recap-plan", _, "--sha256", _];
bool archiveGtk = args is ["--gtk-paper-recap", _, "--sha256", _];
if (!sameRunPlayback && !sameRunPaper && !recordedProtection && !recordedPreflight && !syntheticDemo && !recordedForecast && !savedTransition && !archivedQuoteChart && !chartGtk && !chartPlan && !chartProbe && !gtkJev && !jevPlan && !jevProbe && !recordMode && !gtkReattach && !reattachPlan && !restartMode && !streamMode && !nativePlan && !nativeRun && !nativeProbe && !nativeStream && !nativeStreamPlan && !paperRecap &&
    !archiveNativePlan && !archiveGtk && !wholeArchive && !compareArchives && !wholeArchivePlan && !wholeArchiveGtk &&
    (args is not [_] || args[0].StartsWith("--", StringComparison.Ordinal)))
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview <local-trace.json>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --historical-snapshot-record <selected-run-id> <pinned-epoch>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --snapshot-stream <selected-run-id>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --native-plan|--gtk <local-trace.json>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --gtk <local-trace.json> --synthetic-jev");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --native-jev-playback-plan <local-trace.json> | --gtk-jev-probe");
    Console.Error.WriteLine("       Optional for the two Jev playback modes: --rule-evidence <receipt.json> <sha256> (once or twice)");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --native-stream-plan|--gtk-stream <selected-run-id>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --gtk-local-reattach|--native-reattach-plan <selected-run-id> <pinned-epoch> <initial-read-fd> <replacement-read-fd>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --gtk-local-restart|--native-restart-plan <run-id> <old-epoch> <new-epoch> <old-snapshot-sha256> <initial-read-fd> <replacement-read-fd>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --gtk-probe|--gtk-paper-archive-probe");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --paper-recap <local-recap.json> --sha256 <expected-digest>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --paper-archive <local-archive-dir> --manifest-sha256 <expected-digest>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --compare-paper-archives|--native-paper-comparison-plan|--gtk-paper-comparison <baseline-dir> --baseline-manifest-sha256 <digest> <candidate-dir> --candidate-manifest-sha256 <digest>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --native-paper-archive-plan|--gtk-paper-archive <local-archive-dir> --manifest-sha256 <expected-digest>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --native-paper-recap-plan|--gtk-paper-recap <local-recap.json> --sha256 <expected-digest>");
    return args is ["--help"] ? 0 : 2;
}

try
{
    if (sameRunPlayback)
    {
        var plan = SameRunPaperPresentation.ReadPlayback(args[1], args.Length == 3);
        if (args[0] == "--gtk-same-run-paper-playback") return GtkDesktop.RunSameRunPlayback(plan);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (sameRunPaper)
    {
        var plan = SameRunPaperPresentation.Read(args[1], args[2]);
        if (args[0] == "--gtk-same-run-paper") return GtkDesktop.Run(plan.InitialWindows);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (recordedProtection)
    {
        var plan = RecordedProtectionPresentation.Read(args[1], args[2]);
        if (args[0] == "--gtk-recorded-protection") return GtkDesktop.Run(plan.InitialWindows);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (recordedPreflight)
    {
        var plan = RecordedPreflightPresentation.Read(args[1]);
        if (args[0] == "--gtk-recorded-preflight") return GtkDesktop.Run(plan.InitialWindows);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (syntheticDemo)
    {
        var plan = SyntheticDemoPresentation.Read(args[1], args[2], args[3], args[4], args[5], out var baseline, out var rules);
        if (args[0] == "--gtk-synthetic-demo") return GtkDesktop.RunJev(baseline, rules);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (recordedForecast)
    {
        var plan = RecordedForecastPresentation.Read(args[1], args[2]);
        if (args[0] == "--gtk-recorded-forecast") return GtkDesktop.Run(plan.InitialWindows);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (savedTransition)
    {
        using var input = Console.OpenStandardInput();
        var plan = SavedTransitionPresentation.Read(input, args[1], args[2], args[3], args[4]);
        if (args[0] == "--gtk-saved-transition") return GtkDesktop.Run(plan.InitialWindows);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (archivedQuoteChart)
    {
        var archive = ArchivedPaperTimeline.Read(args[1], args[3]);
        var receipt = RecordedQuotePresentation.ReadReceipt(args[4], args[6]);
        var plan = ArchivedQuoteChartPresentation.Build(archive, receipt, args[6]);
        if (args[0] == "--gtk-archived-quote-chart") return GtkDesktop.Run(plan.InitialWindows);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (chartProbe)
    {
        Preview.Emit(GtkDesktop.Probe(includeRecordedQuotes: true), Console.OpenStandardOutput());
        return 0;
    }
    if (chartGtk || chartPlan)
    {
        _ = Preview.ParseTrace(args[1], out var chartFixture);
        var plan = RecordedQuotePresentation.Load(NativePresentation.Build(chartFixture), args[2], args[4],
            args.Length == 9 ? args[6] : null, args.Length == 9 ? args[8] : null);
        if (chartGtk) return GtkDesktop.Run(plan);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (compareArchives)
    {
        var report = ArchivedPaperComparison.Load(args[1], args[3], args[4], args[6]);
        if (args[0] == "--compare-paper-archives")
            Preview.Emit(ArchivedPaperComparison.Present(report), Console.OpenStandardOutput());
        else
        {
            var plan = ArchivedPaperWindows.Build(report);
            if (args[0] == "--gtk-paper-comparison") return GtkDesktop.Run(plan.InitialWindows);
            Preview.Emit(plan, Console.OpenStandardOutput());
        }
        return 0;
    }
    if (wholeArchive || wholeArchivePlan || wholeArchiveGtk)
    {
        // Refuse incomplete or altered artifacts before the native branch can inspect a display.
        var archive = ArchivedPaperTimeline.Read(args[1], args[3]);
        if (wholeArchive)
            Preview.Emit(ArchivedPaperTimeline.Present(archive), Console.OpenStandardOutput());
        else
        {
            var plan = ArchivedPaperWindows.Build(archive);
            if (wholeArchiveGtk) return GtkDesktop.Run(plan.InitialWindows);
            Preview.Emit(plan, Console.OpenStandardOutput());
        }
        return 0;
    }
    if (paperRecap)
    {
        Preview.Emit(ArchivedPaperPresentation.Load(args[1], args[3]), Console.OpenStandardOutput());
        return 0;
    }
    if (archiveNativePlan || archiveGtk)
    {
        if (archiveGtk && !GtkDesktop.HasDisplayEnvironment())
        {
            Console.Error.WriteLine("Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.");
            return 3;
        }
        var plan = ArchivedPaperWindows.Build(ArchivedPaperPresentation.Read(args[1], args[3]), args[3]);
        if (archiveGtk) return GtkDesktop.Run(plan.InitialWindows);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    if (jevProbe)
    {
        Preview.Emit(GtkDesktop.Probe(includeJev: true), Console.OpenStandardOutput());
        return 0;
    }
    if (gtkJev || jevPlan)
    {
        if (gtkJev && !GtkDesktop.HasDisplayEnvironment())
        {
            Console.Error.WriteLine("Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.");
            return 3;
        }
        _ = Preview.ParseTrace(args[1], out var fixture);
        var plan = NativePresentation.Build(fixture);
        int evidenceStart = gtkJev ? 3 : 2;
        var recorded = args.Length == evidenceStart ? null : RecordedUnitCapPresentation.Load(
            Enumerable.Range(0, (args.Length - evidenceStart) / 3).Select(i =>
                (args[evidenceStart + 3 * i + 1], args[evidenceStart + 3 * i + 2])).ToArray());
        if (gtkJev) return GtkDesktop.RunJev(plan.InitialWindows, recorded);
        Preview.Emit(Preview.PlanJev(plan.InitialWindows, recorded), Console.OpenStandardOutput());
        return 0;
    }
    if (recordMode)
    {
        if (!SnapshotCodec.IsDigest(args[1]) || !SnapshotCodec.IsId(args[2])) return 1;
        // File/descriptor ownership belongs to the caller. This pure bounded decoder
        // neither opens a path nor treats a trusted local record as a current connection.
        var bytes = new byte[SnapshotCodec.ByteLimit + 1];
        using var input = Console.OpenStandardInput();
        int count = input.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        var record = SnapshotCodec.Decode(bytes[..count]);
        if (record.Snapshot.RunId != args[1] || record.Snapshot.Epoch != args[2] ||
            !bytes.AsSpan(0, count).SequenceEqual(SnapshotCodec.Encode(record.Snapshot)))
            return 1;
        Preview.Emit(record, Console.OpenStandardOutput());
        return 0;
    }
    if (streamMode) return Preview.ReadPipe(args[1], Console.OpenStandardInput(), Console.OpenStandardOutput());
    if (nativeStreamPlan) return Preview.ReadNativePlan(args[1], Console.OpenStandardInput(),
        Console.OpenStandardOutput(), args.Length == 3);
    if (nativeProbe)
    {
        Preview.Emit(GtkDesktop.Probe(includeScrollable: args[0] == "--gtk-paper-archive-probe"), Console.OpenStandardOutput());
        return 0;
    }
    if (gtkReattach || reattachPlan || restartMode)
    {
        int fdOffset = restartMode ? 5 : 3;
        if (!int.TryParse(args[fdOffset], NumberStyles.None, CultureInfo.InvariantCulture, out int initialFd) ||
            !int.TryParse(args[fdOffset + 1], NumberStyles.None, CultureInfo.InvariantCulture, out int replacementFd))
            return 1;
        NativeReattachFeed feed;
        try { feed = new(args[1], args[2], initialFd, replacementFd, restartMode ? new(args[3], args[4]) : null); }
        catch (Exception) { return 1; } // No stdio diagnostics before the input ownership contract is proven.
        using var ownedFeed = feed;
        if ((gtkReattach || gtkRestart) && !GtkDesktop.HasDisplayEnvironment())
        {
            Console.Error.WriteLine("Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.");
            return 3;
        }
        if (gtkReattach || gtkRestart) return GtkDesktop.Run(NativePresentation.Build(feed.Latest.Projection), feed);
        return restartPlan
            ? Preview.ReadRestartPlan(feed, args[3], Console.OpenStandardOutput(), args.Length == 8)
            : Preview.ReadReattachPlan(feed, Console.OpenStandardOutput(), args.Length == 6 ? args[5] : null);
    }
    if (nativeRun || nativePlan || nativeStream)
    {
        if ((nativeRun || nativeStream) && !GtkDesktop.HasDisplayEnvironment())
        {
            Console.Error.WriteLine("Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.");
            return 3;
        }
        if (nativeStream)
        {
            var feed = new NativePipeFeed(args[1], Console.OpenStandardInput());
            return GtkDesktop.Run(NativePresentation.Build(feed.Latest.Projection), feed);
        }
        _ = Preview.ParseTrace(args[1], out var presentation);
        var plan = NativePresentation.Build(presentation);
        if (nativeRun) return GtkDesktop.Run(plan);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    Preview.Write(args[0], Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or OverflowException
    or InvalidDataException or ArgumentException or InvalidOperationException or FormatException or KeyNotFoundException)
{
    Console.Error.WriteLine($"Headless preview failed: {error.Message}");
    return 1;
}

internal static class Preview
{
    private const int TraceByteLimit = 256 * 1024;
    internal static readonly string[] Roles = ["explorer", "paper", "detail", "liveDisabled"];
    internal static void Emit(object report, Stream stdout)
    {
        stdout.Write(JsonSerializer.SerializeToUtf8Bytes(report, SnapshotCodec.Json));
        stdout.WriteByte((byte)'\n');
    }

    internal static int ReadPipe(string run, Stream input, Stream stdout)
    {
        var reader = new PipeViewReader(run, input);
        while (reader.Next()) { }
        var report = new
        {
            schemaVersion = 1, kind = "omarchySnapshotPipe", source = "finiteLocalStdin", selectedRunId = run,
            endReason = reader.EndReason, completeBeforeEnd = reader.Complete, frames = reader.Frames,
            applied = reader.Applied, repeats = reader.Repeats, older = reader.Older, cursor = Cursor(reader.View),
            views = Project(reader.View, new HashSet<string>(Roles, StringComparer.Ordinal))
        };
        Emit(report, stdout);
        if (!reader.Success) Console.Error.WriteLine($"Snapshot stream lacked clean EOF after a completed state: {reader.EndReason}.");
        return reader.Success ? 0 : 1;
    }

    internal static int ReadNativePlan(string run, Stream input, Stream stdout, bool closeCheck)
    {
        if (closeCheck)
        {
            var feed = new NativePipeFeed(run, input);
            feed.Start();
            NativeFeedUpdate before;
            try { before = feed.WaitForFirstThenReading(TimeSpan.FromSeconds(5)); }
            finally { feed.Stop(); }
            var after = feed.Latest;
            Emit(new
            {
                schemaVersion = 1, kind = "nativePipeCancellationCheck", before, after,
                plan = NativePresentation.Build(after.Projection, after.EndReason)
            }, stdout);
            return after.EndReason == "cancelled" ? 0 : 1;
        }
        var reader = new PipeViewReader(run, input);
        var updates = new List<NativePlanStep> { new(reader.Frames, NativePresentation.Build(reader.Projection)) };
        while (reader.Next())
            updates.Add(new(reader.Frames, NativePresentation.Build(reader.Projection)));
        Emit(new
        {
            schemaVersion = 1, kind = "nativePipeWindowPlans", endReason = reader.EndReason,
            completeBeforeEnd = reader.Complete, updates, finalPlan = NativePresentation.Build(reader.Projection, reader.EndReason)
        }, stdout);
        return reader.Success ? 0 : 1;
    }

    // Drive the production feed and explicit reattachment action without GTK.
    // Reports are emitted at observable phases so the harness can pace the real pipes.
    internal static int ReadReattachPlan(NativeReattachFeed feed, Stream stdout, string? option)
    {
        void Report(string stage, NativeFeedUpdate value, bool? rejected = null)
        {
            Emit(new { stage, value, rejected, plan = NativePresentation.Build(value.Projection, value.EndReason) }, stdout);
            stdout.Flush();
        }

        feed.Start();
        var started = feed.WaitFor(u => u.ReadPending || u.EndReason is not null);
        Report("initial", started, started.EndReason is null ? !feed.TryReattach(out _, started.Version) : null);
        var ended = feed.WaitFor(u => u.EndReason is not null, idle: true);
        Report("firstEnd", ended);
        if (option == "--no-attach") return ended.EndReason == "endOfStream" ? 0 : 1;
        if (!feed.TryReattach(out var armed))
        {
            HoldForReleaseCheck();
            return 1;
        }
        Report("armed", armed!, !feed.TryReattach(out _));
        var progress = feed.WaitFor(u => u.EndReason is not null ||
            (u.ReadPending && u.Projection.Cursor.Status == "validatedSnapshot"));
        Report("replacement", progress);
        if (option == "--close-check" && progress.EndReason is null)
        {
            feed.Stop();
            var closed = feed.WaitFor(u => u.EndReason == "cancelled", idle: true);
            Report("closed", closed);
            return 0;
        }
        ended = feed.WaitFor(u => u.EndReason is not null, idle: true);
        Report("secondEnd", ended);
        HoldForReleaseCheck();
        return ended.EndReason == "endOfStream" &&
            ended.Projection.Cursor.Revision > armed!.Projection.Cursor.Revision ? 0 : 1;
        // The headless descriptor-release check observes kernel EPIPE while the
        // consumer process is still live, rather than after exit closes its descriptors.
        void HoldForReleaseCheck()
        {
            if (option == "--release-check") Thread.Sleep(TimeSpan.FromSeconds(4));
        }
    }

    internal static object PlanJev(NativeWindow[] baseline, RecordedUnitCapSection? recordedRule)
    {
        var state = JevPlayback.Initial;
        return new
        {
            schemaVersion = 1, kind = "omarchySyntheticJevPlaybackPlan", tickMs = JevPlayback.TickMs, initialWindows = state.WithWindow(baseline, recordedRule),
            updates = new long[] { 0, 799, 800, 700, 5000, 5000, 5799, 5800, 6600, 7400, 8199, 8200, 10000 }.Select(t =>
            {
                state = state.Step(t);
                var windows = state.WithWindow(baseline, recordedRule);
                return new { elapsedMs = t, reopenedJev = JevPlayback.Select(windows, JevPlayback.Role), windows };
            }).ToArray()
        };
    }

    internal static int ReadRestartPlan(NativeReattachFeed feed, string successorEpoch, Stream stdout, bool paced)
    {
        void Report(string stage, NativeFeedUpdate value, bool? refused = null, bool? observedComplete = null)
        {
            Emit(new { stage, value, refused, observedComplete, authorityOutcome = "notObserved",
                plan = NativePresentation.Build(value.Projection, value.EndReason) }, stdout);
            stdout.Flush();
        }

        bool Successor(NativeFeedUpdate value) => value.Projection.Cursor.Epoch == successorEpoch;
        feed.Start();
        var waiting = feed.WaitFor(u => u.ReadPending || u.EndReason is not null);
        Report("initial", waiting, waiting.EndReason is null ? !feed.TryReattach(out _, waiting.Version) : null);
        var old = feed.WaitFor(u => u.EndReason is not null, idle: true);
        Report("predecessorEnd", old);
        if (!feed.TryReattach(out var armed))
        {
            Report("notArmed", old, true, false);
            return 1;
        }
        Report("armed", armed!, !feed.TryReattach(out _));
        int oldRevision = old.Projection.Cursor.Revision!.Value;

        if (paced)
        {
            // The harness leaves both writers idle at the frame boundaries to
            // observe the actual immutable mailbox and the same four view models.
            var continuity = feed.WaitFor(u => u.EndReason is not null || (Successor(u) && u.ReadPending));
            Report("continuity", continuity);
            var advancement = feed.WaitFor(u => u.EndReason is not null ||
                (Successor(u) && u.ReadPending && u.Projection.Cursor.Revision > oldRevision));
            Report("advancement", advancement);
        }
        var terminal = feed.WaitFor(u => u.EndReason is not null, idle: true);
        bool complete = Successor(terminal) && terminal.EndReason == "endOfStream" &&
                        terminal.Projection.State is { Complete: true };
        Report("terminal", terminal, observedComplete: complete);
        // Viewer verification cannot observe the writer's exit status or risk receipt.
        return complete ? 0 : 1;
    }

    private sealed record NativePlanStep(int FramesRead, NativeWindowPlan Plan);

    internal static void Write(string path, Stream stdout) => Emit(ParseTrace(path, out _), stdout);

    internal static object ParseTrace(string path, out DesktopProjection presentation)
    {
        var bytes = new byte[TraceByteLimit + 1];
        using var file = File.OpenRead(path);
        int n = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (n > TraceByteLimit) throw new InvalidDataException("previewTraceByteLimit exceeded.");
        var doc = JsonSerializer.Deserialize<Trace>(bytes.AsSpan(0, n), SnapshotCodec.Json);
        if (doc is not { SchemaVersion: 1, Events.ValueKind: JsonValueKind.Array } ||
            doc.Events.GetArrayLength() is < 1 or > 64)
            throw new InvalidDataException("Expected preview trace schemaVersion 1 and 1 to 64 events.");

        var connection = new SnapshotView();
        var tickets = new Dictionary<string, ReadTicket>(StringComparer.Ordinal);
        var usedLabels = new HashSet<string>(StringComparer.Ordinal);
        var open = new HashSet<string>(Roles, StringComparer.Ordinal);
        var steps = new List<object>();
        int index = 0;
        string? selectedRun = null;
        foreach (var input in doc.Events.EnumerateArray())
        {
            ++index;
            try
            {
                string kind = input.GetProperty("kind").GetString() ?? throw new InvalidDataException("Missing event kind.");
                if (selectedRun is null && kind != "attach") throw new InvalidDataException("First event must select a run with attach.");
                string disposition;
                switch (kind)
                {
                    case "attach":
                        var attach = Read<Attach>(input);
                        connection.Attach(attach.RunId);
                        selectedRun = attach.RunId;
                        disposition = "awaitingSnapshot";
                        break;
                    case "disconnect":
                        Read<Simple>(input);
                        connection.Disconnect();
                        disposition = "disconnected";
                        break;
                    case "request":
                        var request = Read<Label>(input);
                        if (!SnapshotCodec.IsId(request.Id) || !usedLabels.Add(request.Id))
                            throw new InvalidDataException("Expected a unique bounded request label.");
                        tickets.Add(request.Id, connection.Request());
                        disposition = "requested";
                        break;
                    case "deliver":
                        var deliver = Read<Delivery>(input);
                        var payload = Convert.FromBase64String(deliver.FrameBase64);
                        if (Convert.ToBase64String(payload) != deliver.FrameBase64)
                            throw new InvalidDataException("Expected canonical standard base64.");
                        disposition = Name(connection.Receive(Take(deliver.Id), payload));
                        break;
                    case "offline":
                        var offline = Read<Label>(input);
                        disposition = Name(connection.Receive(Take(offline.Id), null));
                        break;
                    case "openView":
                    case "closeView":
                        var pane = Read<Pane>(input);
                        if (!Roles.Contains(pane.Role)) throw new InvalidDataException("Unknown view role.");
                        bool changed = kind == "openView" ? open.Add(pane.Role) : open.Remove(pane.Role);
                        disposition = changed ? kind : "unchangedView";
                        break;
                    default:
                        throw new InvalidDataException("Unknown preview trace event.");
                }
                steps.Add(new { index, kind, disposition, selectedRunId = selectedRun, cursor = Cursor(connection),
                    visible = Roles.Where(open.Contains).ToArray() });
            }
            catch (Exception error) when (error is JsonException or InvalidDataException or InvalidOperationException
                or ArgumentException or FormatException or KeyNotFoundException)
            {
                throw new InvalidDataException($"Preview event {index}: {error.Message}", error);
            }
        }

        presentation = new(selectedRun!, Cursor(connection), connection.Current?.Snapshot.State);
        return new
        {
            schemaVersion = 1, kind = "omarchyHeadlessPreview", source = "offlineTrace",
            buttonsAvailable = false, selectedRunId = selectedRun, traceSha256 = SnapshotCodec.Hash(bytes.AsSpan(0, n)),
            steps, views = Project(connection, open)
        };
        ReadTicket Take(string label) => tickets.Remove(label, out var ticket) ? ticket :
            throw new InvalidDataException("Delivery does not match a pending request label.");
    }

    private static T Read<T>(JsonElement element) where T : class =>
        element.Deserialize<T>(SnapshotCodec.Json) ?? throw new InvalidDataException("Expected event object.");

    private static string Name(ReadDisposition outcome) => JsonNamingPolicy.CamelCase.ConvertName(outcome.ToString());
    private static string Status(SnapshotView view) => view.Current is null ? "noSnapshot" :
        view.Stale ? "staleLastKnown" : "validatedSnapshot";

    internal static PresentedCursor Cursor(SnapshotView view) => new(
        Status(view), view.Current?.Snapshot.RunId, view.Current?.Snapshot.Epoch,
        view.Current?.Snapshot.Revision, view.Current?.SnapshotSha256);

    private static object[] Project(SnapshotView view, HashSet<string> open)
    {
        var s = view.Current?.Snapshot.State;
        return
        [
            new { role = "explorer", open = open.Contains("explorer"), cursor = Cursor(view),
                data = s is null ? null : new { s.QuoteSha256, s.ScenarioSha256, runMode = "paper" } },
            new { role = "paper", open = open.Contains("paper"), cursor = Cursor(view),
                data = s is null ? null : new { s.HeldUnits, s.ContingentBuyUnits, s.PotentialUnits,
                    s.MaxPotentialUnits, s.WorkingOrderId, s.Complete } },
            new { role = "detail", open = open.Contains("detail"), cursor = Cursor(view),
                data = s is null ? null : new { s.LastAction } },
            new { role = "liveDisabled", open = open.Contains("liveDisabled"), status = "unavailable", controls = false }
        ];
    }

    private sealed record Trace(int SchemaVersion, JsonElement Events);
    private sealed record Attach(string Kind, string RunId);
    private sealed record Simple(string Kind);
    private sealed record Label(string Kind, string Id);
    private sealed record Delivery(string Kind, string Id, string FrameBase64);
    private sealed record Pane(string Kind, string Role);
}
