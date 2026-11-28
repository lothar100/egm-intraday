using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

// Completed historical trace only. No observation is passed into the paper processor.
internal static class SyntheticSameRunPaper
{
    internal const string Protocol = "same-run-paper-forecast-v1";
    private const string QuotesSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioSha = "a29ba1aa4271aaebb5f40e36660bef0039128bbf0d4c5563218b0a92ab78742e";
    private const string PolicySha = "10fe325bf4c39b5db732108924d1c5f8e26d7a9aec0c0d3efc5c83fdcb4d5673";
    private const string ReceiptsSha = "9045f1b7754db69c699d41ae1335aedbe864e73aa0cdc5e253e90fb82d45511e";
    private const int Age = 250;
    private const int Cap = 4;
    private const int N = 3;
    private const int Line = 2;
    private const string Clock = "authored-utc-tick-cuts-on-synthetic-tape-receipt-axis-v1";
    private const string Strategy = "fixed-buy-candidates-v1";
    private const string BuildContract = "incremental-risk-v1-fixture-response-v1";
    private sealed record Capture(long ObserverReceivedOffset, string RawPayload);
    private sealed record Case(string ActionId, string RequestId, long InputCutoffOffset, long RequestOffset,
        long DeadlineOffset, long ApplicationOffset, Capture? Capture);
    private sealed record Sample(string Name, string ActionId, Capture? Capture);
    private sealed record Fixture(int SchemaVersion, string Protocol, Case[] Cases, Sample[] Samples);
    private sealed record QuoteWitness(long Line, long Sequence, string Source, string Instrument, QuoteKind Kind,
        MarketStatus MarketStatus, QuoteResult Result, long EventTick, long ReceivedTick,
        int BidCents, int AskCents, string LineSha256);
    private sealed record InputContext(string Protocol, string Clock, string StrategyRevision, string BuildContract,
        string RequestId, string PriorSnapshotSha256, string PolicySha256, int ActionIndex, PaperAction Action,
        QuoteWitness Quote, long InputCutoffTick, long RequestTick, long DeadlineTick, long ApplicationCutTick,
        string Task, string Basis, string Origin, string Prompt, string Artifact, int HorizonTicks);
    private sealed record Row(InputContext Input, string InputSha256, SnapshotFrame Prior, SnapshotFrame After,
        PaperUnitCapRow PaperRule, ProbabilityReceiptRehearsal.Result Forecast);

    internal static void Write(string quotes, string scenarioFile, string policyFile, string fixtureFile,
        string sampleName, Stream output)
    {
        var (scenario, policy) = RiskRehearsal.LoadPinned(quotes, scenarioFile, policyFile);
        if (scenario.QuoteSha256 != QuotesSha || scenario.ScenarioSha256 != ScenarioSha ||
            policy.PolicySha256 != PolicySha || policy.MaxPotentialUnits != Cap || scenario.Actions.Length != N)
            throw new InvalidDataException("Expected the exact independent synthetic same-run quote, scenario and policy pins.");

        var fixture = ReadFixture(fixtureFile, scenario.Actions);
        var selected = sampleName == "recorded" ? null :
            fixture.Samples.SingleOrDefault(x => x.Name == sampleName)
                ?? throw new InvalidDataException("Select one exact sealed same-run sample.");
        // Independent read of the same already captured tape (no file reopen): prove the authored
        // sub-cuts fit after this real quote receipt and before the next physical observation.
        var nearby = new QuoteReplayReader(Age).Read(scenario.Quotes).Take(Line + 1).ToArray();
        if (nearby.Length != Line + 1 || nearby[Line - 1] is not { EntryDataReady: true } expected ||
            expected.Quote.Source != "synthetic" || expected.Quote.Instrument != "DEMO")
            throw new InvalidDataException("The sealed paper scenario needs its exact Ready observation.");
        long source = expected.Quote.ReceivedAtUtc.UtcTicks;
        long nextSource = nearby[Line].Quote.ReceivedAtUtc.UtcTicks;

        using var engine = new IncrementalRiskAuthority(scenario, policy, Age);
        var rows = new List<Row>(N);
        for (int i = 0; i < N; i++)
        {
            // Capture the original native frame before advancing even when the candidate shares a quote.
            var before = Frame(engine);
            if (engine.Advance(out var result) != EngineStep.ActionPublished || result is not { } evaluation)
                throw new InvalidDataException("Expected a committed native paper action.");
            var after = Frame(engine);
            var c = fixture.Cases[i];
            var a = evaluation.Action;
            if (a != scenario.Actions[i] || a.Id != c.ActionId || a is not { Type: "submit", Side: "buy", Units: int units } ||
                evaluation.Audit != expected || engine.LastQuoteLine != Line || evaluation.Index != i + 1 ||
                before.Snapshot.Revision != i || after.Snapshot.Revision != i + 1 ||
                after.Snapshot.State.LastAction is not { } action ||
                action.Id != a.Id || action.Outcome != evaluation.Outcome || action.Reason != evaluation.Reason ||
                after.Snapshot.State.HeldUnits != evaluation.HeldAfter ||
                after.Snapshot.State.ContingentBuyUnits != evaluation.ReservedBuyAfter ||
                after.Snapshot.RunId != before.Snapshot.RunId || after.Snapshot.Epoch != before.Snapshot.Epoch)
                throw new InvalidDataException("Native action and its before/after cursor did not match.");
            long inputCut = checked(source + c.InputCutoffOffset);
            long request = checked(source + c.RequestOffset);
            long deadline = checked(source + c.DeadlineOffset);
            long apply = checked(source + c.ApplicationOffset);
            if (!(source < inputCut && inputCut < request && request < deadline && deadline <= apply && apply < nextSource) ||
                (i > 0 && rows[^1].Input.ApplicationCutTick >= inputCut))
                throw new InvalidDataException("The authored input, receipt and application cuts are not ordered.");

            var q = evaluation.Audit.Quote;
            var quote = new QuoteWitness(Line, q.Sequence, q.Source, q.Instrument, q.Kind, q.MarketStatus,
                evaluation.Audit.Result, q.EventAtUtc.UtcTicks, q.ReceivedAtUtc.UtcTicks,
                Cents(q.Bid), Cents(q.Ask), SnapshotCodec.Hash(Encoding.UTF8.GetBytes(scenario.Quotes[Line - 1])));
            var context = new InputContext(Protocol, Clock, Strategy, BuildContract, c.RequestId, before.SnapshotSha256,
                PolicySha, i + 1, a, quote, inputCut, request, deadline, apply,
                ProbabilityReceiptRehearsal.SameRunTask, ProbabilityReceiptRehearsal.SameRunBasis,
                ProbabilityReceiptRehearsal.SameRunOrigin, ProbabilityReceiptRehearsal.SameRunPrompt,
                ProbabilityReceiptRehearsal.SameRunArtifact, ProbabilityReceiptRehearsal.SameRunHorizon);
            var inputSha = SnapshotCodec.Hash(JsonSerializer.SerializeToUtf8Bytes(context, QuoteReplayReader.Json));
            var capture = selected is not null && selected.ActionId == a.Id ? selected.Capture : c.Capture;
            long? received = capture is { } packet ? checked(source + packet.ObserverReceivedOffset) : null;
            // Validate retrospectively against the original independently authored cut, without changing native execution.
            var forecast = ProbabilityReceiptRehearsal.CheckSameRun(c.RequestId, inputSha, source, request,
                deadline, apply, received, capture?.RawPayload);
            var rule = new PaperUnitCapRow(evaluation.Index, Line, q.Sequence, a.Id, a.OrderId,
                units, evaluation.Outcome, evaluation.Reason, evaluation.UnitCap, evaluation.HeldAfter,
                evaluation.ReservedBuyAfter, evaluation.Filled);
            if (evaluation.UnitCap is { } cap && (cap.HeldBefore != before.Snapshot.State.HeldUnits ||
                cap.ReservedBuyBefore != before.Snapshot.State.ContingentBuyUnits))
                throw new InvalidDataException("Recorded hard rule did not read the same prior paper frame.");
            rows.Add(new(context, inputSha, before, after, rule, forecast));
        }
        if (engine.Advance(out var completion) != EngineStep.Completed || completion is not null ||
            engine.FinalRiskReportSha256 is not { } riskSha ||
            engine.Advance(out var terminal) != EngineStep.Terminal || terminal is not null)
            throw new InvalidDataException("The finite native paper run did not complete.");
        var final = Frame(engine);
        // Validate the actual captured verdicts with the existing native receipt contract; no bars computed here.
        _ = PaperUnitCapReceiptCodec.Encode(new(1, PaperUnitCapReceiptCodec.Kind, QuotesSha, ScenarioSha, PolicySha,
            Age, Cap, riskSha, N, rows.Select(x => x.PaperRule).ToArray()));
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticSameRunPaperEvidence", syntheticOnly = true, paperOnly = true,
            controlsAvailable = false, forecastInfluencedPaper = false, protocol = Protocol,
            quoteSha256 = QuotesSha, scenarioSha256 = ScenarioSha, policySha256 = PolicySha,
            engine.Current.RunId, engine.Current.Epoch, finalRiskReportSha256 = riskSha, final,
            candidates = rows
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static SnapshotFrame Frame(IncrementalRiskAuthority engine) =>
        SnapshotCodec.Decode(engine.Read() ?? throw new InvalidDataException("Native frame was not available."));

    private static Fixture ReadFixture(string path, PaperAction[] actions)
    {
        var bytes = PaperScenario.ReadBounded(path, "sameRunFixtureByteLimit", 24 << 10);
        if (SnapshotCodec.Hash(bytes) != ReceiptsSha)
            throw new InvalidDataException("Expected the exact sealed synthetic same-run receipt fixture.");
        var f = JsonSerializer.Deserialize<Fixture>(bytes, QuoteReplayReader.Json);
        if (f is not { SchemaVersion: 1, Protocol: Protocol, Cases.Length: N, Samples.Length: > 0 and <= 12 } ||
            !f.Cases.Select(x => x.ActionId).SequenceEqual(actions.Select(x => x.Id)) ||
            f.Cases.Select(x => x.RequestId).Distinct(StringComparer.Ordinal).Count() != N ||
            f.Samples.Select(x => x.Name).Distinct(StringComparer.Ordinal).Count() != f.Samples.Length ||
            f.Samples.Any(x => x.Name == "recorded" || !SnapshotCodec.IsId(x.Name) || !actions.Any(a => a.Id == x.ActionId)) ||
            f.Cases.Select(x => x.Capture).Concat(f.Samples.Select(x => x.Capture))
                .Any(x => x is { ObserverReceivedOffset: < 0 or > 1000 }))
            throw new InvalidDataException("Unexpected exact same-run fixture shape.");
        return f;
    }

    private static int Cents(decimal price)
    {
        decimal cents = checked(price * 100m);
        if (cents <= 0 || decimal.Truncate(cents) != cents)
            throw new InvalidDataException("Fixture quote must have an exact positive price in cents.");
        return checked((int)cents);
    }
}
