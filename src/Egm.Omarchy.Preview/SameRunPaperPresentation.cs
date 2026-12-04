using System.Collections.Immutable;
using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record SameRunPaperPlan(int SchemaVersion, string Kind, bool SyntheticOnly, bool ControlsAvailable,
    string ReportSha256, string ActionId, string RunId, string Epoch, int PriorRevision, string PriorSnapshotSha256,
    string ForecastInputSha256, NativeWindow[] InitialWindows);

internal sealed record SameRunPaperPlaybackFrame(int Step, bool EndOfRecording, string ActionId,
    int PriorRevision, string PriorSnapshotSha256, int AfterRevision, string AfterSnapshotSha256,
    string ForecastInputSha256, string ForecastEvidenceStatus, string? ForecastAbstainReason,
    string Body, ImmutableArray<RecordedForecastRow> ForecastBars, RecordedNativeRule NativeRule)
{
    internal string? BlockingOrderDetail { get; init; }
}
internal sealed record SameRunPaperPlaybackPlan(int SchemaVersion, string Kind, bool SyntheticOnly, bool ControlsAvailable,
    string ReportSha256, string RunId, string Epoch, int DisplayIntervalMs, ImmutableArray<SameRunPaperPlaybackFrame> Frames);

internal static class SameRunPaperPresentation
{
    // Exact finite authored fixture report; there is no caller-supplied digest or default candidate.
    private const int ReportBytes = 11441;
    private const string ReportSha = "31251cfbc37b20ac2bd8b380b16427a8f5fc246eec4169540d4065e18a7a8619";

    internal static SameRunPaperPlan Read(string path, string actionId)
    {
        if (!SnapshotCodec.IsId(actionId))
            throw new InvalidDataException("Select one exact same-run candidate ID.");
        using var doc = Capture(path);
        var root = doc.RootElement;
        RequireArtifact(root);
        var matches = root.GetProperty("candidates").EnumerateArray()
            .Where(row => Text(row.GetProperty("paperRule"), "actionId") == actionId).ToArray();
        if (matches.Length != 1) throw new InvalidDataException("Select one exact same-run candidate ID.");
        return Candidate(root, matches[0], actionId).Plan;
    }

    internal static SameRunPaperPlaybackPlan ReadPlayback(string path, bool quoteClockDetail)
    {
        // One bounded captured artifact for every phase; no per-phase filesystem or engine reads.
        using var doc = Capture(path);
        return BuildPlayback(doc.RootElement, quoteClockDetail);
    }

    internal static CurrentStreamAdvisory ReadCurrentStream(string path)
    {
        using var stream = PinnedAdvisoryFile.Open(path, ReportBytes);
        using var doc = Capture(stream);
        var root = doc.RootElement;
        RequireArtifact(root);
        var candidates = root.GetProperty("candidates");
        if (candidates.GetArrayLength() != 3)
            throw new InvalidDataException("Expected the three exact synthetic stream-advisory rows.");
        var rows = ImmutableArray.CreateBuilder<CurrentStreamAdvisoryRow>(3);
        string protocol = Text(root, "protocol");
        SnapshotFrame? previous = null;
        foreach (var row in candidates.EnumerateArray())
        {
            string id = Text(row.GetProperty("paperRule"), "actionId");
            var (plan, prior, after) = Candidate(root, row, id);
            var input = row.GetProperty("input");
            var quote = ReadQuoteClock(input.GetProperty("quote"));
            string strategy = Text(input, "strategyRevision");
            var identity = new CurrentStreamForecastIdentity(Text(input, "task"), Text(input, "basis"),
                Text(input, "origin"), Text(input, "artifact"), input.GetProperty("horizonTicks").GetInt32());
            if (prior.Snapshot.Revision != rows.Count || after.Snapshot.Revision != rows.Count + 1 ||
                (previous is not null && previous != prior) || after.Snapshot.State.LastAction is not { } action ||
                action.Index != after.Snapshot.Revision || action.Id != id || action.Line != quote.Line ||
                strategy != "fixed-buy-candidates-v1" || Text(input, "protocol") != protocol ||
                identity is not { HorizonTicks: > 0, Origin: "synthetic-observer-receipt" })
                throw new InvalidDataException("Synthetic advisory and native post-action frame differ.");
            previous = after;
            var window = plan.InitialWindows[0];
            rows.Add(new(after, strategy, quote.Describe(), window.Body, window.RecordedForecast!, window.RecordedNativeRule!, identity));
        }
        return new CurrentStreamAdvisory(rows.MoveToImmutable(), protocol);
    }

    internal static CurrentStreamAdvisory ReadJointStream(string path, CurrentExplorerHistory history)
    {
        using var file = PinnedAdvisoryFile.Open(path, JointOperatorMode.ReportBytes);
        var bytes = new byte[JointOperatorMode.ReportBytes + 1];
        int count = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (count != JointOperatorMode.ReportBytes ||
            SnapshotCodec.Hash(bytes.AsSpan(0, count)) != JointOperatorMode.ReportSha)
            throw new InvalidDataException("Expected the exact independently pinned joint advisory report.");
        using var doc = JsonDocument.Parse(bytes.AsMemory(0, count), new JsonDocumentOptions { AllowDuplicateProperties = false });
        var root = doc.RootElement;
        if (root.GetProperty("schemaVersion").GetInt32() != 1 ||
            Text(root, "kind") != "syntheticJointSameRunPaperEvidence" ||
            Text(root, "protocol") != JointOperatorMode.Protocol || Text(root, "runId") != JointOperatorMode.RunId ||
            Text(root, "epoch") != CurrentExplorerHistory.Epoch || Text(root, "quoteSha256") != JointOperatorMode.QuoteSha ||
            Text(root, "scenarioSha256") != JointOperatorMode.ScenarioSha ||
            Text(root, "policySha256") != JointOperatorMode.PolicySha ||
            Text(root, "finalRiskReportSha256") != JointOperatorMode.RiskSha ||
            !root.GetProperty("syntheticOnly").GetBoolean() || !root.GetProperty("paperOnly").GetBoolean() ||
            root.GetProperty("controlsAvailable").GetBoolean() || root.GetProperty("forecastInfluencedPaper").GetBoolean())
            throw new InvalidDataException("Expected the closed joint operator convention with no authority.");
        var candidates = root.GetProperty("candidates");
        if (candidates.GetArrayLength() != 3)
            throw new InvalidDataException("Expected three exact joint candidates.");
        var rows = ImmutableArray.CreateBuilder<CurrentStreamAdvisoryRow>(3);
        foreach (var row in candidates.EnumerateArray())
        {
            string id = Text(row.GetProperty("paperRule"), "actionId");
            var (plan, before, after) = Candidate(root, row, id);
            var input = row.GetProperty("input");
            var witness = input.GetProperty("quote");
            var clock = ReadQuoteClock(witness);
            var identity = new CurrentStreamForecastIdentity(Text(input, "task"), Text(input, "basis"),
                Text(input, "origin"), Text(input, "artifact"), input.GetProperty("horizonTicks").GetInt32());
            string strategy = Text(input, "strategyRevision");
            int index = rows.Count;
            if (before.Snapshot.Revision != index || after.Snapshot.Revision != index + 1 ||
                after.Snapshot.State.LastAction is not { } action || action.Line != clock.Line ||
                action.Index != index + 1 || action.Id != id || strategy != "fixed-buy-candidates-v1" ||
                Text(input, "protocol") != JointOperatorMode.Protocol || Text(input, "policySha256") != JointOperatorMode.PolicySha ||
                identity is not { HorizonTicks: > 0, Origin: "synthetic-observer-receipt" })
                throw new InvalidDataException("The joint advisory row did not bind the exact native action.");
            history.VerifyJointFrames(before);
            history.VerifyJointFrames(after);
            history.VerifyJointQuote(index, input);
            var window = plan.InitialWindows[0];
            rows.Add(new(after, strategy, clock.Describe(), window.Body, window.RecordedForecast!, window.RecordedNativeRule!, identity));
        }
        var final = DecodeFrame(root.GetProperty("final"));
        if (!final.Snapshot.State.Complete || final.Snapshot.Revision != 4)
            throw new InvalidDataException("The joined operator evidence did not complete.");
        history.VerifyJointFrames(final);
        return new(rows.MoveToImmutable(), JointOperatorMode.Protocol);
    }

    private static SameRunPaperPlaybackPlan BuildPlayback(JsonElement root, bool quoteClockDetail)
    {
        RequireArtifact(root);
        var candidates = root.GetProperty("candidates");
        const int count = 3;
        if (candidates.GetArrayLength() != count)
            throw new InvalidDataException("Expected exactly three recorded same-run candidates.");
        var frames = ImmutableArray.CreateBuilder<SameRunPaperPlaybackFrame>(count);
        var ids = new HashSet<string>(StringComparer.Ordinal);
        SnapshotFrame? previous = null;
        PaperProjection? openingPrior = null;
        QuoteClockWitness? sharedQuote = null;
        foreach (var row in candidates.EnumerateArray())
        {
            string id = Text(row.GetProperty("paperRule"), "actionId");
            var (plan, before, after) = Candidate(root, row, id);
            int index = frames.Count;
            if (!SnapshotCodec.IsId(id) || !ids.Add(id) || before.Snapshot.Revision != index ||
                after.Snapshot.Revision != index + 1 || (previous is not null && previous != before))
                throw new InvalidDataException("The recorded candidate frames are not one consecutive native chain.");
            previous = after;
            if (index == 1) openingPrior = before.Snapshot.State;
            bool end = index == count - 1;
            var window = plan.InitialWindows[0];
            var evidence = window.RecordedForecast!;
            string title = end ? "End of recording · 3/3" : FormattableString.Invariant($"Recorded step {index + 1}/{count}");
            string body = window.Body;
            if (quoteClockDetail)
            {
                var witness = ReadQuoteClock(row.GetProperty("input").GetProperty("quote"));
                if (sharedQuote is not null && sharedQuote != witness)
                    throw new InvalidDataException("Same-run playback candidates do not share the same bound native quote clock.");
                sharedQuote = witness;
                body += "\n\n" + witness.Describe();
            }
            frames.Add(new(index + 1, end, id, before.Snapshot.Revision, before.SnapshotSha256,
                after.Snapshot.Revision, after.SnapshotSha256, plan.ForecastInputSha256, evidence.EvidenceStatus,
                evidence.AbstainReason, title + "\n\n" + body, [.. evidence.Rows], window.RecordedNativeRule!)
            {
                BlockingOrderDetail = end ? BlockingOrder(candidates[index - 1], row, openingPrior!, before, after) : null
            });
        }
        // The report's separate terminal frame is not an extra candidate or cursor in this player.
        return new(1, "omarchySameRunSyntheticPaperPlaybackPlan", true, false, ReportSha, Text(root, "runId"),
            Text(root, "epoch"), 1500, frames.MoveToImmutable());
    }

    // BuildPlayback has verified the opening after-frame equals the rejected
    // candidate's entire prior frame, including run, epoch, revision and digest.
    private static string BlockingOrder(JsonElement opening, JsonElement rejected, PaperProjection openingPrior,
        SnapshotFrame occupied, SnapshotFrame final)
    {
        var prior = occupied.Snapshot.State;
        var current = final.Snapshot.State;
        var accepted = opening.GetProperty("paperRule").Deserialize<PaperUnitCapRow>(SnapshotCodec.Json);
        var blocked = rejected.GetProperty("paperRule").Deserialize<PaperUnitCapRow>(SnapshotCodec.Json);
        var submit = opening.GetProperty("input").GetProperty("action");
        if (accepted is not { Outcome: "accepted", Reason: null, Filled: false, Evaluation.Passed: true } ||
            blocked is not { Outcome: "rejected", Reason: "workingOrderExists", Evaluation: null, Filled: false } ||
            Text(submit, "type") != "submit" || Text(submit, "side") != "buy" ||
            Text(rejected.GetProperty("input").GetProperty("action"), "type") != "submit" ||
            openingPrior.WorkingOrderId is not null || openingPrior.ContingentBuyUnits != 0 ||
            openingPrior.HeldUnits != prior.HeldUnits || prior.WorkingOrderId != accepted.OrderId ||
            accepted.OrderId == blocked.OrderId || accepted.RequestedUnits <= 0 ||
            prior.ContingentBuyUnits != accepted.RequestedUnits ||
            prior.LastAction is not { Type: "submit" } || current.LastAction is not { Type: "submit" } ||
            current.WorkingOrderId != prior.WorkingOrderId || current.HeldUnits != prior.HeldUnits ||
            current.ContingentBuyUnits != prior.ContingentBuyUnits ||
            accepted.ReservedBuyAfter != prior.ContingentBuyUnits || accepted.HeldAfter != prior.HeldUnits ||
            blocked.ReservedBuyAfter != current.ContingentBuyUnits || blocked.HeldAfter != current.HeldUnits)
            throw new InvalidDataException("The recorded blocking order does not match the accepted submission and occupied slot.");

        return FormattableString.Invariant($"Blocking order {accepted.OrderId}. At revision {occupied.Snapshot.Revision}, the simulator accepted {accepted.ActionId}: {prior.ContingentBuyUnits} synthetic buy units reserved, {prior.HeldUnits} held.") +
            FormattableString.Invariant($" At revision {final.Snapshot.Revision}, {accepted.OrderId} still occupied the slot. The simulator rejected {blocked.OrderId} before evaluating its unit cap. Neither submission filled.");
    }

    private sealed record QuoteClockWitness(long Line, long Sequence, string Source, string Instrument,
        long EventTick, long ReceivedTick, string Result, string LineSha256)
    {
        internal string Describe()
        {
            var source = new DateTimeOffset(EventTick, TimeSpan.Zero);
            var received = new DateTimeOffset(ReceivedTick, TimeSpan.Zero);
            return FormattableString.Invariant($"Bound native quote · {Source}/{Instrument} · line {Line}, sequence {Sequence}\nSource event UTC: {source:O}\nNative quote receipt UTC: {received:O}\nSource-to-receipt age: {ReceivedTick - EventTick} ticks (100 ns); recorded quote gate: {Result}.\nThese are recorded quote clocks, not the forecast observer clock or measured provider latency.");
        }
    }

    private static QuoteClockWitness ReadQuoteClock(JsonElement quote)
    {
        var witness = new QuoteClockWitness(quote.GetProperty("line").GetInt64(), quote.GetProperty("sequence").GetInt64(),
            Text(quote, "source"), Text(quote, "instrument"), quote.GetProperty("eventTick").GetInt64(),
            quote.GetProperty("receivedTick").GetInt64(), Text(quote, "result"), Text(quote, "lineSha256"));
        if (witness.Line <= 0 || witness.Sequence <= 0 || witness.EventTick <= 0 ||
            witness.ReceivedTick < witness.EventTick || witness.ReceivedTick > DateTimeOffset.MaxValue.UtcTicks ||
            witness.Result != "ready" || !SnapshotCodec.IsDigest(witness.LineSha256))
            throw new InvalidDataException("Invalid bound native quote clock evidence for a recorded Ready quote.");
        return witness;
    }

    private static JsonDocument Capture(string path)
    {
        using var file = File.OpenRead(path);
        return Capture(file);
    }

    private static JsonDocument Capture(Stream file)
    {
        var bytes = new byte[ReportBytes + 1];
        int count = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (count != ReportBytes || SnapshotCodec.Hash(bytes.AsSpan(0, count)) != ReportSha)
            throw new InvalidDataException("Expected the exact canonical same-run synthetic paper report.");
        return JsonDocument.Parse(bytes.AsMemory(0, count), new JsonDocumentOptions { AllowDuplicateProperties = false });
    }

    private static void RequireArtifact(JsonElement root)
    {
        if (root.GetProperty("schemaVersion").GetInt32() != 1 || Text(root, "kind") != "syntheticSameRunPaperEvidence" ||
            !root.GetProperty("syntheticOnly").GetBoolean() || !root.GetProperty("paperOnly").GetBoolean() ||
            root.GetProperty("controlsAvailable").GetBoolean() || root.GetProperty("forecastInfluencedPaper").GetBoolean())
            throw new InvalidDataException("Expected historical same-run evidence without controls.");
    }

    private static (SameRunPaperPlan Plan, SnapshotFrame Before, SnapshotFrame After) Candidate(
        JsonElement root, JsonElement row, string actionId)
    {
        var input = row.GetProperty("input");
        var inputSha = Text(row, "inputSha256");
        var quote = input.GetProperty("quote");
        var action = input.GetProperty("action");
        var before = DecodeFrame(row.GetProperty("prior"));
        var after = DecodeFrame(row.GetProperty("after"));
        var rule = row.GetProperty("paperRule").Deserialize<PaperUnitCapRow>(SnapshotCodec.Json)
            ?? throw new InvalidDataException("Missing recorded paper hard-rule result.");
        var forecast = row.GetProperty("forecast");
        var view = RecordedForecastPresentation.ReadCase(forecast, out string verdict);
        long inputCut = input.GetProperty("inputCutoffTick").GetInt64();
        string run = Text(root, "runId"), epoch = Text(root, "epoch");
        if (before.Snapshot.RunId != run || after.Snapshot.RunId != run || before.Snapshot.Epoch != epoch ||
            after.Snapshot.Epoch != epoch || before.Snapshot.State.Complete || after.Snapshot.State.Complete ||
            before.Snapshot.Revision + 1 != rule.Index || after.Snapshot.Revision != rule.Index ||
            input.GetProperty("actionIndex").GetInt32() != rule.Index || Text(action, "id") != actionId ||
            Text(action, "orderId") != rule.OrderId || action.GetProperty("units").GetInt32() != rule.RequestedUnits ||
            Text(input, "priorSnapshotSha256") != before.SnapshotSha256 ||
            SnapshotCodec.Hash(Encoding.UTF8.GetBytes(input.GetRawText())) != inputSha ||
            after.Snapshot.State.LastAction is not { } applied || applied.Id != actionId ||
            applied.Outcome != rule.Outcome || applied.Reason != rule.Reason || rule.Filled ||
            rule.QuoteLine != quote.GetProperty("line").GetInt64() || rule.QuoteSequence != quote.GetProperty("sequence").GetInt64() ||
            view.SourceAvailableTick != quote.GetProperty("receivedTick").GetInt64() ||
            view.RequestTick != input.GetProperty("requestTick").GetInt64() ||
            view.DeadlineTick != input.GetProperty("deadlineTick").GetInt64() ||
            view.AsOfTick != input.GetProperty("applicationCutTick").GetInt64() ||
            Text(input, "requestId") != Text(forecast, "requestId"))
            throw new InvalidDataException("Forecast and native hard-rule rows do not name the same candidate and prior frame.");

        const string heading = "Separate native paper rule: potential unit cap";
        var gate = rule.Evaluation is { } evaluated
            ? new RecordedNativeRule(heading, evaluated.Passed ? "Pass" : "Block",
                FormattableString.Invariant($"Recorded predicate: held {evaluated.HeldBefore} + reserved {evaluated.ReservedBuyBefore} + requested {rule.RequestedUnits}; cap {evaluated.Cap}. No fill on this action."),
                evaluated.Passed ? 100 : 0)
            : new RecordedNativeRule(heading, "Not evaluated",
                "Earlier native disposition: " + rule.Reason + ". No cap percentage.", null);
        string clock = FormattableString.Invariant(
            $"Authored cut {inputCut}; request {view.RequestTick}; exclusive deadline {view.DeadlineTick}; application {view.AsOfTick} (fixture UTC ticks).");
        string observed = view.ObserverReceivedTick is { } tick
            ? "Authored observer received: " + tick.ToString(CultureInfo.InvariantCulture)
            : "No forecast receipt visible at the application cut.";
        string body = "HISTORICAL SAME-RUN SYNTHETIC PAPER EVIDENCE\n" +
            "No provider/model call, market odds, live state or controls. The forecast did not affect paper execution.\n\n" +
            FormattableString.Invariant($"Candidate: {actionId}; quote line {rule.QuoteLine}, sequence {rule.QuoteSequence}; prior native revision {before.Snapshot.Revision}.\n") +
            $"Native action: {rule.Outcome}; order {rule.OrderId}; no fill.\n\n" +
            $"Separate authored forecast: {verdict}\n{clock}\n{observed}";
        var window = new NativeWindow("sameRunPaper", "Same-Run Paper Evidence (synthetic)", 810, 600, body,
            MenuLabel: "Same-run paper evidence", RecordedForecast: view, RecordedNativeRule: gate);
        return (new(1, "omarchySameRunSyntheticPaperPlan", true, false, ReportSha, actionId, run, epoch,
            before.Snapshot.Revision, before.SnapshotSha256, inputSha, [window]), before, after);
    }

    private static SnapshotFrame DecodeFrame(JsonElement value) => SnapshotCodec.Decode(
        Encoding.UTF8.GetBytes(value.GetRawText()));

    private static string Text(JsonElement value, string field) => value.GetProperty(field).GetString() ??
        throw new InvalidDataException("Missing pinned same-run text.");
}
