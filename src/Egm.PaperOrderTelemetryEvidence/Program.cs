using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

if (args is ["local-paper-stop", ..])
{
    if (args is not [_, _, _, _])
    {
        Console.Error.WriteLine("Expected the three frozen local paper-stop inputs.");
        return 2;
    }
    try
    {
        using var source = Console.OpenStandardInput();
        using var sink = Console.OpenStandardOutput();
        await LocalPaperStop.RunAsync(args[1..], source, sink);
        return 0;
    }
    catch (Exception failure) when (failure is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
        or ArgumentException or InvalidOperationException or ArithmeticException or OperationCanceledException)
    {
        Console.Error.WriteLine("Local synthetic paper-stop evidence refused.");
        return 1;
    }
}

if (args is ["capture-synthetic-strategy-timeline" or "capture-synthetic-strategy-economics"])
{
    try { using var sink = Console.OpenStandardOutput(); StrategyTimeline.Write(sink,args[0]=="capture-synthetic-strategy-economics"); return 0; }
    catch (Exception e) when (e is InvalidDataException or JsonException or IOException or ArgumentException or OverflowException)
    { Console.Error.WriteLine("Synthetic strategy timeline could not verify complete native receipts."); return 1; }
}

if (args is ["capture-synthetic-symbol-explorer"])
{
    try { using var sink = Console.OpenStandardOutput(); SymbolExplorerTape.Write(sink); return 0; }
    catch (Exception e) when (e is InvalidDataException or JsonException or IOException or ArgumentException or OverflowException)
    { Console.Error.WriteLine("Synthetic symbol Explorer could not verify complete quote evidence."); return 1; }
}

if (args is ["capture-synthetic-paper-hour" or "capture-synthetic-paper-hour-owners"])
{
    try { using var sink = Console.OpenStandardOutput(); PaperHour.Write(sink,args[0]=="capture-synthetic-paper-hour-owners"); return 0; }
    catch (Exception e) when (e is InvalidDataException or JsonException or IOException or ArgumentException or OverflowException)
    { Console.Error.WriteLine("Sealed synthetic paper hour could not verify complete native evidence."); return 1; }
}

if (args is ["capture-sequenced-control", ..])
{
    if (args is not [_, "pause" or "drain", _, _, _])
    {
        Console.Error.WriteLine("Usage: Egm.PaperOrderTelemetryEvidence capture-sequenced-control <pause|drain> <sealed-quotes> <sealed-scenario> <sealed-policy>");
        return 2;
    }
    try
    {
        using var sink = Console.OpenStandardOutput();
        SequencedControlObservation.Write(args[1], args[2..], sink);
        return 0;
    }
    catch (Exception failure) when (failure is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
        or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine("Sequenced synthetic control observation refused: exact fixture evidence not available.");
        return 1;
    }
}

if (args is ["rehearse-entry-sizing", ..])
{
    if (args.Length != 8) { Console.Error.WriteLine("Usage: rehearse-entry-sizing <quotes> <scenario> <cap> <observations> <sizing-policy> <buying-power> <participation>"); return 2; }
    try { using var output = Console.OpenStandardOutput(); PaperReconciliationGate.Size(args[1..], output); return 0; }
    catch (Exception error) when (error is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
        or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
    { Console.Error.WriteLine("Synthetic entry sizing refused: exact fixture evidence not available."); return 1; }
}

if (args is ["rehearse-account-reconciliation", ..])
{
    if (args is not [_, _, _, _, _])
    {
        Console.Error.WriteLine("Usage: Egm.PaperOrderTelemetryEvidence rehearse-account-reconciliation <sealed-quotes> <sealed-scenario> <sealed-policy> <sealed-account-observations>");
        return 2;
    }

    try
    {
        using var output = Console.OpenStandardOutput();
        PaperReconciliationGate.Write(args[1..], output);
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
        or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine("Synthetic account entry reconciliation refused: exact fixture evidence not available.");
        return 1;
    }
}

if (args is not ["capture", _, _, _])
{
    Console.Error.WriteLine("Usage: Egm.PaperOrderTelemetryEvidence capture <sealed-quotes> <sealed-scenario> <sealed-policy>");
    return 2;
}

const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
const string ScenarioSha = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee";
const string PolicySha = "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057";
const string RiskSha = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025";
try
{
    var q = PinnedSyntheticInput.Read(args[1], 16 << 10, QuoteSha, "sealed quote tape");
    var s = PinnedSyntheticInput.Read(args[2], 4096, ScenarioSha, "sealed scenario");
    var p = PinnedSyntheticInput.Read(args[3], 4096, PolicySha, "sealed unit cap");
    var scenario = PaperScenario.DecodeCaptured(q, s);
    var policy = RiskPolicy.DecodeCaptured(p);
    Require(scenario is { Actions.Length: 11, Quotes.Length: 23 } &&
        policy.QuoteSha256 == QuoteSha && policy.ScenarioSha256 == ScenarioSha && policy.MaxPotentialUnits == 4);

    using var native = new IncrementalRiskAuthority(scenario, policy, 250);
    var rows = new List<ReceiptRow>();
    for (int revision = 0; revision <= 12; revision++)
    {
        var preceding = native.ReadFixtureControlState();
        EvaluatedPaperAction? action = null;
        if (revision != 0)
            Require(native.Advance(out action) == (revision == 12 ? EngineStep.Completed : EngineStep.ActionPublished));
        var raw = native.Read() ?? throw new InvalidDataException("Missing sealed authority snapshot.");
        var decoded = SnapshotCodec.Decode(raw);
        var control = native.ReadFixtureControlState();
        var state = decoded.Snapshot.State;
        var work = control.WorkingOrder;
        Require(decoded.Snapshot.Revision == revision && state.Complete == (revision == 12) &&
            control.HeldUnits == state.HeldUnits && work?.OrderId == state.WorkingOrderId &&
            state.ContingentBuyUnits == (work?.Side == "buy" ? work.Outstanding : 0));
        PaperFillDelta? fill = null;
        if (action is { Filled: true } accepted)
        {
            var prior = preceding.WorkingOrder;
            Require(prior is not null && accepted.Action.Type == "fill" && prior.OrderId == accepted.Action.OrderId);
            fill = new(prior!.OrderId, prior.Side, accepted.Action.Units!.Value);
        }
        rows.Add(new(Convert.ToBase64String(raw), work, fill));
    }
    Require(native.Advance() == EngineStep.Terminal && native.FinalRiskReportSha256 == RiskSha);
    var receipt = JsonSerializer.SerializeToUtf8Bytes(new
    {
        schemaVersion = 1, kind = "sealedSyntheticPaperOrderTelemetry", instrument = "DEMO",
        quoteSha256 = QuoteSha, scenarioSha256 = ScenarioSha, policySha256 = PolicySha, riskSha256 = RiskSha,
        rows
    }, SnapshotCodec.Json);
    using var output = Console.OpenStandardOutput();
    output.Write(receipt);
    output.WriteByte((byte)'\n');
    return 0;
}
catch (Exception error) when (error is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
    or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
{
    Console.Error.WriteLine("Sealed paper order telemetry refused: exact synthetic evidence not available.");
    return 1;
}

static void Require(bool condition)
{
    if (!condition) throw new InvalidDataException("Invalid sealed native fixture telemetry.");
}
internal sealed record ReceiptRow(string SnapshotBase64, PaperOrder? WorkingOrder, PaperFillDelta? AppliedFill);
internal sealed record PaperFillDelta(string OrderId, string Side, int Units);
