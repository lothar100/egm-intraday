using System.Text.Json.Serialization;

namespace Egm.Omarchy.Preview;

internal sealed record JevRow(string Id, string Label, int? Percent, string Result, string? Reason)
{
    public string Text => Reason is null ? $"{Label}: {Result}" : $"{Label}: {Result}. {Reason}";
    public string BarText => Percent is { } value ? FormattableString.Invariant($"{value}%") : "";
    public double? BarFraction => Percent is { } value ? value / 100.0 : null;
    public bool BarVisible => Percent.HasValue;
}

internal sealed record JevWindowData(string Status, int? Sequence, string? RecordedAtUtc,
    string? TopProposalId, string OverallDemoResult, JevRow[] OptionWeights, JevRow[] DemoHardRules,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] RecordedUnitCapSection? RecordedPaperRule = null)
{
    public string OptionHeading => Status == "historical" ? "SYNTHETIC OPTION WEIGHTS (LAST RECORDED)" : "SYNTHETIC OPTION WEIGHTS";
    public string RuleHeading => Status == "historical" ? "DEMO HARD RULES (LAST RECORDED)" : "DEMO HARD RULES (BINARY)";
}

// A closed, local example. The option percentages are authored fixture weights, not
// model inference, calibrated probabilities, market odds, risk thresholds, or commands.
internal readonly record struct JevPlayback(int Position, long LastStepMs)
{
    internal const int TickMs = 800;
    internal const string Role = "jev";
    internal static JevPlayback Initial => new(-1, 0);

    private readonly record struct Decision(int Sequence, string RecordedAtUtc, int Wait, int Exit, int Observe,
        int ReceiptTicksFromDemoDeadline, int DemoUnits);

    private static readonly Decision[] Events =
    [
        new(1, "2026-01-05T14:30:01.0000000Z", 35, 50, 15, -1, 2),
        new(2, "2026-01-05T14:30:02.0000000Z", 20, 70, 10, 1, 1),
        new(3, "2026-01-05T14:30:03.0000000Z", 15, 20, 65, 0, 3),
        new(4, "2026-01-05T14:30:04.0000000Z", 45, 45, 10, -1, 1),
        new(5, "2026-01-05T14:30:05.0000000Z", 70, 10, 20, 0, 1)
    ];

    internal JevPlayback Step(long elapsedMs)
    {
        // A delayed UI callback can change at most one event. A backwards or early
        // timestamp does not change the cursor or shorten the next full tick.
        if (Position >= Events.Length || elapsedMs < LastStepMs || elapsedMs - LastStepMs < TickMs)
            return this;
        return new(Position + 1, elapsedMs);
    }

    internal static NativeWindow Select(NativeWindow[] specs, string role) => specs.Single(x => x.Role == role);

    internal NativeWindow[] WithWindow(NativeWindow[] baseline, RecordedUnitCapSection? recordedRule = null) =>
        [.. baseline, Present(recordedRule)];

    internal NativeWindow Present(RecordedUnitCapSection? recordedRule)
    {
        JevWindowData data;
        if (Position < 0)
        {
            data = new("waitingForFixture", null, null, null, "Not evaluated",
                Weights(null, null, null), Rules(null, selected: false));
        }
        else
        {
            var sample = Events[Math.Min(Position, Events.Length - 1)];
            bool ended = Position >= Events.Length;
            var weights = Weights(sample.Wait, sample.Exit, sample.Observe);
            if (weights.Sum(x => x.Percent) != 100 || weights.Any(x => x.Percent is < 0 or > 100))
                throw new InvalidOperationException("Invalid embedded demo weights.");
            int? max = weights.Max(x => x.Percent);
            var leaders = weights.Where(x => x.Percent == max).ToArray();
            string? selected = leaders.Length == 1 ? leaders[0].Id : null;
            var rules = Rules(sample, selected is not null);
            string overall = rules.Any(x => x.Percent == 0) ? "Blocked" :
                rules.All(x => x.Percent == 100) ? "Passed demo checks" : "Not evaluated";
            data = new(ended ? "historical" : "playingFixture", sample.Sequence, sample.RecordedAtUtc,
                selected, overall, weights, rules);
        }

        data = data with { RecordedPaperRule = recordedRule };
        string timing = data.Status switch
        {
            "waitingForFixture" => recordedRule is null ? "Waiting for first synthetic event. No decision or rule verdict is available."
                : "Waiting for first synthetic event. No demo decision or demo rule verdict is available.",
            "historical" => recordedRule is null ? "Playback ended. Last recorded demo event is historical; no current rule verdict."
                : "Playback ended. Last recorded demo event is historical; no current demo rule verdict.",
            _ => "Playing a recorded synthetic event, not live input."
        };
        string identity = data.Sequence is { } number
            ? FormattableString.Invariant($"\nEvent {number}, recorded {data.RecordedAtUtc}") : "";
        string top = data.TopProposalId is { } winner
            ? data.OptionWeights.Single(x => x.Id == winner).Label
            : data.Sequence is null ? "None yet" : "None (tied weights; no fallback)";
        string result = (data.Status == "historical" ? "Recorded demo result: " : "Overall demo result: ") +
            data.OverallDemoResult;
        string body = $"Synthetic Jev playback. Option weights are not probabilities. Nothing executed.\n{timing}{identity}\n" +
            $"Top proposal: {top}\n{result}\nDemo checks do not change paper-engine rules or authorize trades.";
        return new(Role, "EGM | Jev | SYNTHETIC", recordedRule is null ? 720 : 820, recordedRule is null ? 620 : 840,
            body, MenuLabel: "Jev (synthetic)", Jev: data);
    }

    private static JevRow[] Weights(int? wait, int? exit, int? observe) =>
        [Weight("wait", "Wait", wait), Weight("proposeExit", "Propose exit", exit), Weight("observe", "Observe", observe)];

    private static JevRow Weight(string id, string label, int? value) =>
        new(id, label, value, value is { } number ? FormattableString.Invariant($"{number}%") : "No sample", null);

    private static JevRow[] Rules(Decision? sample, bool selected)
    {
        if (!selected || sample is not { } record)
        {
            string why = sample is null ? "No synthetic event yet" : "No unique top proposal";
            return
            [
                new("quoteEligibility", "Demo quote eligibility", null, "Not evaluated", why),
                new("sizeCap", "Demo size cap", null, "Not evaluated", why)
            ];
        }
        bool quote = record.ReceiptTicksFromDemoDeadline <= 0;
        bool size = record.DemoUnits <= 2;
        return
        [
            new("quoteEligibility", "Demo quote eligibility", quote ? 100 : 0, quote ? "Pass" : "Block",
                quote ? "Recorded receipt meets the inclusive demo deadline" : "Recorded receipt is after the demo deadline"),
            new("sizeCap", "Demo size cap", size ? 100 : 0, size ? "Pass" : "Block",
                FormattableString.Invariant($"Recorded example size {record.DemoUnits}, demo cap 2"))
        ];
    }
}
