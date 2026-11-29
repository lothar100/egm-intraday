using System.Collections.Immutable;
using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record CurrentStreamForecastIdentity(string Task, string Basis, string Origin, string Artifact, int HorizonTicks);

internal sealed record CurrentStreamAdvisoryRow(SnapshotFrame After, string FrozenStrategy, string QuoteEvidence,
    string Body, RecordedForecastData Forecast, RecordedNativeRule Rule, CurrentStreamForecastIdentity Identity);

// Native GTK layout only. The existing headless Body and recorded evidence fields are unchanged.
internal sealed record CurrentStreamDetail(string Summary, string TechnicalBody);

internal sealed class CurrentStreamAdvisory(ImmutableArray<CurrentStreamAdvisoryRow> rows, string protocol)
{
    internal NativeWindowPlan Build(NativeFeedUpdate update) => Build(update.Projection, update.EndReason, historical: false);

    internal NativeWindowPlan BuildReview(DesktopProjection selection)
    {
        if (protocol != JointOperatorMode.Protocol || selection.Cursor.Status != "selectedHistoricalFixture")
            throw new InvalidOperationException("Expected a verified historical Joint selection.");
        return Build(selection, null, historical: true);
    }

    private NativeWindowPlan Build(DesktopProjection model, string? streamEnd, bool historical)
    {
        var ordinary = NativePresentation.Build(model, streamEnd);
        var cursor = model.Cursor;
        CurrentStreamAdvisoryRow? witness = null;
        if (streamEnd is null && cursor.Status == (historical ? "selectedHistoricalFixture" : "validatedSnapshot") &&
            model.State is { Complete: false } state)
        {
            witness = rows.SingleOrDefault(row =>
                row.After.SnapshotSha256 == cursor.SnapshotSha256 &&
                row.After.Snapshot.RunId == cursor.RunId && row.After.Snapshot.RunId == model.SelectedRunId &&
                row.After.Snapshot.Epoch == cursor.Epoch && row.After.Snapshot.Revision == cursor.Revision &&
                row.After.Snapshot.State == state);
        }

        string scope = (historical ? "SELECTED HISTORICAL PAPER CUT · SYNTHETIC FIXTURE EVIDENCE ONLY\n" :
            "CURRENT LOCAL PAPER CURSOR · SYNTHETIC FIXTURE EVIDENCE ONLY\n") +
            "Not live Jev or market odds; no provider calls or trading controls. The authored forecast did not affect the paper engine.";
        var joined = ordinary.InitialWindows.Select(window =>
        {
            if (window.Role != "detail") return window;
            if (witness is null)
            {
                string unbound = window.Body + "\n\n" + scope + (historical
                    ? "\nNo advisory or hard-rule bars bound to this recorded cut."
                    : "\nNo advisory or hard-rule bars bound to this confirmed cursor.");
                return window with { Body = unbound, StreamDetail = new(Summary(null), unbound) };
            }
            var body = window.Body + "\n\n" + scope +
                "\nFrozen synthetic strategy: " + witness.FrozenStrategy + "\n\n" +
                witness.Body + "\n\n" + witness.QuoteEvidence;
            if (witness.Rule.Percent is null)
                body += "\n\n" + witness.Rule.Heading + " · " + witness.Rule.Disposition + ": " + witness.Rule.Explanation;
            return window with
            {
                Body = body, RecordedForecast = witness.Forecast, RecordedNativeRule = witness.Rule,
                StreamDetail = new(Summary(witness), TechnicalBody(body, witness))
            };
        }).ToArray();
        return ordinary with { InitialWindows = joined };

        string Summary(CurrentStreamAdvisoryRow? bound)
        {
            const string mode = "Offline synthetic paper";
            var at = cursor.Revision is int rev ? FormattableString.Invariant($" · r{rev}") : "";
            if (historical)
                return "Recorded Joint review · read only" + at + "\n" +
                    (model.State is { Complete: true } ? "Recorded replay complete · no bars"
                        : model.State?.LastAction is null ? "Recorded start · no bars" : Evidence(bound));
            if (cursor.Status == "staleLastKnown")
                return mode + "\nStale" + at + " · no current bars";
            if (streamEnd is not null)
                return mode + "\nInput ended · no verified snapshot";
            if (cursor.Status != "validatedSnapshot")
                return mode + "\nWaiting for a verified snapshot";
            if (model.State is { Complete: true })
                return mode + "\nReplay complete" + at + " · no current bars";
            var action = model.State?.LastAction is { } last
                ? FormattableString.Invariant($" · action {last.Index}") : "";
            return mode + "\nCurrent" + at + action + "\n" + Evidence(bound);
        }

        static string Evidence(CurrentStreamAdvisoryRow? bound) => bound switch
            {
                null => "No bound advisory or rule",
                { Forecast.AbstainReason: "lateReceipt" } => "Forecast withheld: late receipt",
                { Forecast.Rows.Length: 0 } => "Forecast withheld",
                { Rule.Percent: null } => "Authored forecast · rule not evaluated",
                _ => "Authored forecast · binary paper rule"
            };
    }

    private string TechnicalBody(string body, CurrentStreamAdvisoryRow bound)
    {
        var forecast = bound.Forecast;
        string outcomes = forecast.Rows.Length > 0
            ? string.Join("\n", forecast.Rows.Select(row => $"{row.Label}: {row.BarText}"))
            : "Unavailable: " + (forecast.AbstainReason == "lateReceipt" ? "late receipt" : "authored forecast withheld");
        string age = forecast.SourceAgeTicks is long tick
            ? FormattableString.Invariant($"Authored source age: {tick} fixture UTC ticks.") : "Authored source age unavailable.";
        var rule = bound.Rule;
        string binary = rule.Percent is int percent
            ? FormattableString.Invariant($"{rule.Heading} · {rule.Disposition}: {percent}% (binary verdict, not a probability).\n{rule.Explanation}")
            : "Binary paper rule: no percentage; see the not-evaluated reason above.";
        var identity = bound.Identity;
        return $"{body}\n\nForecast protocol: {protocol}. Authored artifact: {identity.Artifact}.\n" +
            $"Forecast task: {identity.Task}; outcome basis: {identity.Basis}.\n" +
            FormattableString.Invariant($"Horizon: {identity.HorizonTicks} fixture UTC ticks from the authored observer receipt ({identity.Origin}).\n") +
            $"{age} Authored example; no calibration measured.\n" +
            $"Authored outcome percentages\n{outcomes}\n\n{binary}";
    }
}

internal static class CurrentStreamAdvisoryEntry
{
    internal static bool IsMode(string? mode) => mode is "--gtk-local-advisory-reattach" or "--native-advisory-reattach-plan"
        or "--gtk-local-advisory-restart" or "--native-advisory-restart-plan";

    internal static int Run(string[] args)
    {
        bool restart = args[0] is "--gtk-local-advisory-restart" or "--native-advisory-restart-plan";
        bool native = args[0] is "--gtk-local-advisory-reattach" or "--gtk-local-advisory-restart";
        int fdAt = restart ? 5 : 3;
        if (args.Length != fdAt + 3 ||
            !int.TryParse(args[fdAt], NumberStyles.None, CultureInfo.InvariantCulture, out int first) ||
            !int.TryParse(args[fdAt + 1], NumberStyles.None, CultureInfo.InvariantCulture, out int second))
            return 1;

        // Like the original pipe modes, do not emit anything before safe FD ownership is proven.
        NativeReattachFeed feed;
        try { feed = new(args[1], args[2], first, second, restart ? new(args[3], args[4]) : null); }
        catch (Exception) { return 1; }
        using var owned = feed;
        try
        {
            var advisory = SameRunPaperPresentation.ReadCurrentStream(args[^1]);
            return native
                ? GtkDesktop.Run(advisory.Build(feed.Latest), feed, advisory)
                : Observe(feed, advisory.Build, Console.OpenStandardOutput());
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
            or InvalidOperationException or ArgumentException or OverflowException or FormatException or KeyNotFoundException)
        {
            Console.Error.WriteLine("Local stream advisory could not be verified. No engine controls exist.");
            return 1;
        }
    }

    internal static int Observe(NativeReattachFeed feed, Func<NativeFeedUpdate, NativeWindowPlan> project, Stream output)
    {
        void Emit(string stage, NativeFeedUpdate captured)
        {
            global::Preview.Emit(new { stage, value = captured, plan = project(captured) }, output);
            output.Flush();
        }

        var state = feed.Latest;
        Emit("initial", state);
        feed.Start();
        state = Attachment(state);
        if (!feed.TryReattach(out var armed, state.Version))
            return 1;
        Emit("armed", armed!);
        state = Attachment(armed!);
        return state.EndReason == "endOfStream" ? 0 : 1;

        NativeFeedUpdate Attachment(NativeFeedUpdate last)
        {
            // Only latest immutable mailbox values are observable. This never materializes a backlog.
            while (last.EndReason is null)
            {
                last = feed.WaitFor(update => update.Version > last.Version);
                Emit(last.EndReason is null ? "update" : "end", last);
            }
            // The terminal record is published only after workerIdle, including descriptor disposal.
            return feed.WaitFor(value => value.EndReason is not null, idle: true);
        }
    }
}
