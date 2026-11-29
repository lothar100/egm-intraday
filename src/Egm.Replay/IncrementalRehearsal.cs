using Egm.Snapshot;
using System.Globalization;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal enum EngineStep { ActionPublished, Completed, Faulted, Terminal }

internal sealed class IncrementalRiskAuthority : IDisposable
{
    private readonly StringWriter riskRows = new(CultureInfo.InvariantCulture);
    private readonly QuoteReplayReader reader;
    private readonly ProjectionLedger ledger;
    private readonly PaperOrderProcessor processor;
    private readonly IEnumerator<EvaluatedPaperAction?> steps;
    private bool faulted;

    internal PaperSnapshot Current { get; private set; }
    internal long LastQuoteLine => reader.LineNumber;
    internal string? FaultReason { get; private set; }
    internal string? FinalRiskReportSha256 => Current.State.Complete
        ? SnapshotCodec.Hash(Encoding.UTF8.GetBytes(riskRows.ToString())) : null;

    internal IncrementalRiskAuthority(PaperScenario scenario, RiskPolicy policy, int age)
    {
        reader = new QuoteReplayReader(age);
        var pin = new
        {
            protocol = "incremental-risk-v1", scenario.QuoteSha256, scenario.ScenarioSha256,
            policy.MaxPotentialUnits, maxQuoteAgeMs = age
        };
        string run = SnapshotCodec.Hash(JsonSerializer.SerializeToUtf8Bytes(pin, QuoteReplayReader.Json));
        Current = new(1, run, "incremental-fixture-epoch", 0, new(
            scenario.QuoteSha256, scenario.ScenarioSha256!, false, 0, 0, 0, policy.MaxPotentialUnits, null, null));
        ledger = new ProjectionLedger(riskRows, policy.MaxPotentialUnits, Current);
        processor = new(ledger, policy.MaxPotentialUnits);
        steps = processor.Walk(scenario, reader, age).GetEnumerator();
    }

    internal byte[]? Read() => faulted ? null : SnapshotCodec.Encode(Current);

    internal PaperControlState ReadFixtureControlState() => processor.ReadControlState();

    internal string ApplyFixtureEntryControl(PaperEntryControl control)
    {
        if (faulted || Current.State.Complete)
            throw new InvalidOperationException("The paper fixture is no longer running.");
        return processor.ApplyEntryControl(control);
    }

    internal void RebindEpoch(string epoch)
    {
        if (faulted || Current.State.Complete || !SnapshotCodec.IsId(epoch) || epoch == Current.Epoch)
            throw new InvalidDataException("Cannot switch the current replay epoch.");
        Current = Current with { Epoch = epoch };
    }

    internal EngineStep Advance() => Advance(out _);

    // Pull-only evidence of the actual committed action. Completion, fault and terminal have no action.
    internal EngineStep Advance(out EvaluatedPaperAction? evaluated)
    {
        evaluated = null;
        if (faulted || Current.State.Complete) return EngineStep.Terminal;
        try
        {
            ledger.Staged = null;
            if (!steps.MoveNext() || ledger.Staged is not { } next ||
                next.Revision != Current.Revision + 1 || next.State.Complete != (steps.Current is null))
                throw new InvalidDataException("Unexpected incremental replay boundary.");
            // Commit only after the iterator step returned successfully. A conflict may already have
            // written a diagnostic row into the private staged ledger before throwing.
            Current = next with { Epoch = Current.Epoch };
            if (!Current.State.Complete)
            {
                evaluated = steps.Current;
                return EngineStep.ActionPublished;
            }
            steps.Dispose();
            return EngineStep.Completed;
        }
        catch (Exception error) when (error is JsonException or InvalidDataException or ArgumentException
            or InvalidOperationException or OverflowException)
        {
            faulted = true;
            FaultReason = error.Message;
            ledger.Staged = null;
            steps.Dispose();
            return EngineStep.Faulted;
        }
    }

    public void Dispose()
    {
        steps.Dispose();
        riskRows.Dispose();
    }

    private sealed class ProjectionLedger(TextWriter output, int cap, PaperSnapshot genesis) : RiskRehearsal(output, cap)
    {
        internal PaperSnapshot? Staged { get; set; }
        private PaperSnapshot prior = genesis;

        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? working, int position)
        {
            base.Action(index, action, audit, outcome, reason, originalIndex, fill, order, working, position);
            var x = Exposure(position, working);
            var state = prior.State with
            {
                HeldUnits = position, ContingentBuyUnits = x.ContingentBuyUnits, PotentialUnits = checked((int)x.PotentialUnits),
                WorkingOrderId = working?.OrderId,
                LastAction = new(index, action.Line, action.Id, action.Type, outcome, reason)
            };
            prior = prior with { Revision = index, State = state };
            Staged = prior;
        }

        public override void Complete(PaperScenario scenario, int maxQuoteAgeMs, int actionCount, int fillCount,
            int position, string? workingOrderId, IEnumerable<PaperOrder> orders)
        {
            base.Complete(scenario, maxQuoteAgeMs, actionCount, fillCount, position, workingOrderId, orders);
            var working = workingOrderId is null ? null : orders.Single(o => o.OrderId == workingOrderId);
            var x = Exposure(position, working);
            if (prior.Revision != actionCount || prior.State.HeldUnits != position ||
                prior.State.WorkingOrderId != workingOrderId || prior.State.ContingentBuyUnits != x.ContingentBuyUnits ||
                prior.State.PotentialUnits != x.PotentialUnits)
                throw new InvalidDataException("Terminal projection must match the final applied state.");
            Staged = prior with { Revision = actionCount + 1, State = prior.State with { Complete = true } };
        }
    }
}

internal static class IncrementalRehearsal
{
    internal static bool Write(string quotes, string scenarioPath, string policyPath, int age, Stream output)
    {
        var (scenario, policy) = RiskRehearsal.LoadPinned(quotes, scenarioPath, policyPath);
        using var engine = new IncrementalRiskAuthority(scenario, policy, age);
        var client = new SnapshotView();
        var snapshots = new List<StepEvidence>();
        client.Attach(engine.Current.RunId);
        Observe(client, engine, ReadDisposition.Applied);
        snapshots.Add(new(engine.LastQuoteLine, SnapshotCodec.Decode(engine.Read()!)));
        if (engine.LastQuoteLine != 0 || client.Current!.Snapshot.Revision != 0)
            throw new InvalidDataException("An attached observer advanced the engine.");

        // Detach before the first simulated engine action, not before presenting a precomputed report.
        client.Disconnect();
        int lastObserved = client.Current.Snapshot.Revision;
        EngineStep result;
        while ((result = engine.Advance()) is EngineStep.ActionPublished or EngineStep.Completed)
        {
            var current = SnapshotCodec.Decode(engine.Read()!);
            if (!client.Stale || client.Current.Snapshot.Revision != lastObserved)
                throw new InvalidDataException("A detached observer changed.");
            snapshots.Add(new(engine.LastQuoteLine, current));
            if (result == EngineStep.Completed) break;
            if (engine.Current.Revision == 1)
            {
                // Reattach briefly between steps, then detach again so a later failure preserves
                // an actual observed action as stale last-known state, not just genesis.
                client.Attach(engine.Current.RunId);
                Observe(client, engine, ReadDisposition.Applied);
                Observe(client, engine, ReadDisposition.Repeat);
                if (engine.Current != current.Snapshot || engine.LastQuoteLine != snapshots[^1].QuoteLineRead)
                    throw new InvalidDataException("A repeated observer read advanced the engine.");
                lastObserved = client.Current!.Snapshot.Revision;
                client.Disconnect();
            }
        }

        bool completed = result == EngineStep.Completed;
        long finalLine = engine.LastQuoteLine;
        if (engine.Advance() != EngineStep.Terminal || engine.Current != snapshots[^1].Frame.Snapshot ||
            engine.LastQuoteLine != finalLine)
            throw new InvalidDataException("Terminal engine advanced again.");
        client.Attach(engine.Current.RunId);
        Observe(client, engine, completed ? ReadDisposition.Applied : ReadDisposition.Offline);
        var noPriorClient = new SnapshotView();
        if (!completed)
        {
            noPriorClient.Attach(engine.Current.RunId);
            Observe(noPriorClient, engine, ReadDisposition.Offline);
            if (client.Current?.Snapshot.Revision != lastObserved || !client.Stale ||
                noPriorClient.Current is not null || !noPriorClient.Stale || engine.Current.State.Complete)
                throw new InvalidDataException("Fault incorrectly supplied a live snapshot.");
        }
        var report = new
        {
            schemaVersion = 1, kind = "incrementalPaperRehearsal", connection = "inProcessByteLoopback",
            paperOnly = true, runStatus = completed ? "completed" : "faulted", engine.Current.RunId,
            maxQuoteAgeMs = age, initialObservedRevision = 0, lastObservedDuringRun = lastObserved,
            publishedRevision = engine.Current.Revision, lastQuoteLine = engine.LastQuoteLine,
            engine.FinalRiskReportSha256, fault = engine.FaultReason, observerStale = client.Stale,
            observerRevision = client.Current?.Snapshot.Revision, snapshots
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
        return completed;
    }

    private static void Observe(SnapshotView view, IncrementalRiskAuthority engine, ReadDisposition want)
    {
        if (view.Receive(view.Request(), engine.Read()) != want)
            throw new InvalidDataException($"Unexpected observer disposition (expected {want}).");
    }

    private sealed record StepEvidence(long QuoteLineRead, SnapshotFrame Frame);
}
