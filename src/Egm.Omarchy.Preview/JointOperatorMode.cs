using System.Collections.Immutable;
using System.Globalization;

namespace Egm.Omarchy.Preview;

internal static class JointOperatorMode
{
    internal const string Protocol = "joint-paper-forecast-v1";
    internal const string RunId = "5d4ada4faa64891fffa54e8caecb80ed29bb5f181f6e7c9778066a24ecba9204";
    internal const string ScenarioSha = "421b4c80eb1708213b6bad0e34a4322842baaef8c16c9e9cb96102b6597c166c";
    internal const string PolicySha = "ec215b80f280ac1cb6e2656176cc8eab5bd09d9cc5f31b5b3fab97bc38cb7a7f";
    internal const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    internal const string RiskSha = "66712625b03c1d060b0bf83fa1d3194b7a7bc1d5cc53a6c7d5a9a9d14f6ce4f8";
    internal const string FrameSha = "5c61047ae1141ad8280def9555ff251b95a6e42578ba7da2291caafd71159b31";
    internal const int FrameBytes = 3175;
    internal const string ReportSha = "3532c4a0d8a2b8002da309daa4c57be4547fe8d4aa87d095b719cda61bbaf3f8";
    internal const int ReportBytes = 11432;
    private static readonly string[] RawLinePins = ["c097010b085719fbefcbd98971d28a58db345ff4b6351012eff2071b5e89f808", "7011c5f36b581aa702e00ad6a0a01d68c799803fa081938e670ac808e564ee44", "6f3b64640744a788aa9557382e0d207c15f9f5ed97fa768f094d7bb54ead8a6f"];
    private static ReadOnlySpan<int> Lines => [2, 3, 7];

    internal static int ExpectedLine(int index) => Lines[index];
    internal static string ExpectedLineSha(int index) => RawLinePins[index];

    internal static bool IsMode(string? mode) => mode is "--native-joint-paper-plan" or "--gtk-joint-paper"
        or "--native-joint-review-plan" or "--gtk-joint-review";

    internal static NativeWindowPlan Build(CurrentExplorerHistory history, CurrentStreamAdvisory advisory, NativeFeedUpdate update)
    {
        // Both role projections receive exactly this one immutable observation.
        // Neither may read a second Latest nor wait on chart/forecast evidence.
        var chart = history.Build(update);
        var detail = advisory.Build(update);
        return Combine(chart, detail);
    }

    private static NativeWindowPlan Combine(NativeWindowPlan chart, NativeWindowPlan detail)
    {
        if (chart.Cursor != detail.Cursor || chart.SelectedRunId != detail.SelectedRunId)
            throw new InvalidOperationException("The two views must describe one selected paper cut.");
        var explorer = chart.InitialWindows.Single(window => window.Role == "explorer");
        return detail with { InitialWindows = detail.InitialWindows.Select(
            window => window.Role == "explorer" ? explorer : window).ToArray() };
    }

    internal static int Run(string[] args)
    {
        if (args[0] is "--native-joint-review-plan" or "--gtk-joint-review")
            return RunReview(args);
        if (args.Length != 7 ||
            !int.TryParse(args[1], NumberStyles.None, CultureInfo.InvariantCulture, out int first) ||
            !int.TryParse(args[2], NumberStyles.None, CultureInfo.InvariantCulture, out int spare))
            return 1;
        NativeReattachFeed feed;
        try { feed = new(RunId, CurrentExplorerHistory.Epoch, first, spare); }
        catch (Exception) { return 1; }
        using var owned = feed;
        try
        {
            var history = CurrentExplorerHistory.Capture(args[3], args[4], args[5], joint: true);
            var advisory = SameRunPaperPresentation.ReadJointStream(args[6], history);
            return args[0] == "--gtk-joint-paper"
                ? GtkDesktop.RunJointOperator(history, advisory, feed)
                : CurrentStreamAdvisoryEntry.Observe(feed, update => Build(history, advisory, update), Console.OpenStandardOutput());
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or System.Text.Json.JsonException
            or InvalidDataException or InvalidOperationException or ArgumentException or OverflowException or FormatException
            or KeyNotFoundException)
        {
            Console.Error.WriteLine("Joint synthetic paper evidence could not be verified or presented. No trading controls.");
            return 1;
        }
    }
    private static int RunReview(string[] args)
    {
        if (args.Length != 5) return 1;
        try
        {
            var history = CurrentExplorerHistory.Capture(args[1], args[2], args[3], joint: true);
            var advisory = SameRunPaperPresentation.ReadJointStream(args[4], history);
            var plans = history.ReviewSelections().Select(value =>
            {
                var (selection, explorer) = value;
                var combined = Combine(explorer, advisory.BuildReview(selection));
                string caption = FormattableString.Invariant($"Recorded Joint review · read only · r{selection.Cursor.Revision}");
                return combined with
                {
                    InitialWindows = combined.InitialWindows.Select(window => window with
                    {
                        Body = $"{caption}\n\n{window.Body}",
                        StreamDetail = window.StreamDetail is { } viewport
                            ? viewport with { TechnicalBody = $"{caption}\n\n{viewport.TechnicalBody}" } : null
                    }).ToArray()
                };
            }).ToImmutableArray();
            if (args[0] == "--gtk-joint-review")
                return GtkDesktop.RunJointReview(plans);
            global::Preview.Emit(new
            {
                schemaVersion = 1, kind = "omarchyJointHistoricalReview", historicalOnly = true, controlsAvailable = false,
                initialRevision = 0, revisions = plans.Select((plan, i) => new
                {
                    revision = i, previousRevision = i > 0 ? (int?)i - 1 : null,
                    nextRevision = i + 1 < plans.Length ? (int?)i + 1 : null, plan
                }).ToArray()
            }, Console.OpenStandardOutput());
            return 0;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or System.Text.Json.JsonException
            or InvalidDataException or InvalidOperationException or ArgumentException or OverflowException or FormatException
            or KeyNotFoundException)
        {
            Console.Error.WriteLine("Historical Joint review could not verify or present the sealed fixture. No trading controls.");
            return 1;
        }
    }

}
