using System.Security.Cryptography;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

if (args is not ["authority", _, _, _, _])
{
    Console.Error.WriteLine("Usage: Egm.PaperSubmitRecoveryEvidence authority <sealed-quotes> <sealed-scenario> <sealed-policy> <sealed-r1-checkpoint>");
    return 2;
}

const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
const string ScenarioSha = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee";
const string PolicySha = "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057";
const string CheckpointSha = "0aa70a4132470287dc9d810fc48a505af77abf372d002028136317c067cec138";
const string Run = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747";
const string Epoch = "incremental-fixture-epoch";
const string R1 = "c185ad53325f0b566ccb0c7ac9cf41fd92abf5b93d1c40e19a497099eeb5ff72";
const string R2 = "eb0419f4a3d5db416a3f4b14d070937fc3be47ea54d103479af75f8b23aef317";
try
{
    var quotes = PinnedSyntheticInput.Read(args[1], 16 << 10, QuoteSha, "synthetic submit quotes");
    var scenarioBytes = PinnedSyntheticInput.Read(args[2], 4096, ScenarioSha, "synthetic submit scenario");
    var policyBytes = PinnedSyntheticInput.Read(args[3], 4096, PolicySha, "synthetic submit cap");
    _ = PinnedSyntheticInput.Read(args[4], 4096, CheckpointSha, "exact historical opening checkpoint");
    var scenario = PaperScenario.DecodeCaptured(quotes, scenarioBytes);
    var policy = RiskPolicy.DecodeCaptured(policyBytes);
    Require(policy.QuoteSha256 == QuoteSha && policy.ScenarioSha256 == ScenarioSha && policy.MaxPotentialUnits == 4 &&
        scenario is { Quotes.Length: 23, Actions.Length: 11 } &&
        new QuoteReplayReader(250).Read(scenario.Quotes).Count() == 23);

    using var native = new IncrementalRiskAuthority(scenario, policy, 250);
    Require(native.Advance(out var historical) == EngineStep.ActionPublished &&
        historical is { Action.Id: "C0", Action.OrderId: "X", Outcome: "rejected", Reason: "potentialUnitCap", Filled: false });
    var before = SnapshotCodec.Decode(native.Read()!);
    Require(before.Snapshot is { RunId: Run, Epoch: Epoch, Revision: 1, State.HeldUnits: 0, State.WorkingOrderId: null }
        && before.SnapshotSha256 == R1 && native.ReadFixtureControlState().WorkingOrder is null);
    string session = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
    var prepared = new Intent(1, "preparedSyntheticSubmit", "PAPER-DEMO", "DEMO", session,
        Run, Epoch, 1, R1, CheckpointSha, "attempt-C1", "correlation-B", "C1", "B", "buy", 4);
    string attemptSha = SnapshotCodec.Hash(JsonSerializer.SerializeToUtf8Bytes(prepared, SnapshotCodec.Json));
    using var input = Console.OpenStandardInput();
    using var output = Console.OpenStandardOutput();
    void Emit<T>(T row)
    {
        output.Write(JsonSerializer.SerializeToUtf8Bytes(row, SnapshotCodec.Json));
        output.WriteByte((byte)'\n');
        output.Flush();
    }

    Emit(new { kind = "authorityReady", authorityInstance = session, before, historicalNativeSteps = 1, dispatchNativeCalls = 0 });
    var first = Read(input, out var ended);
    if (ended || first is not { Operation: "dispatch", LookupNonce: null } ||
        first.Prepared != prepared || first.AttemptSha256 != attemptSha)
        throw new InvalidDataException("Wrong prepared synthetic dispatch.");

    // The actual native call is distinct from bootstrap/history and from
    // both observation channels. There is no later call site to Advance.
    Require(native.Advance(out var applied) == EngineStep.ActionPublished &&
        applied is { Index: 2, Action.Id: "C1", Action.OrderId: "B", Action.Side: "buy", Action.Units: 4,
            Outcome: "accepted", Filled: false } && applied.Value.Audit.EntryDataReady);
    var association = first!;
    (SnapshotFrame Frame, PaperOrder Working) ReadAccepted()
    {
        var frame = SnapshotCodec.Decode(native.Read()!);
        var state = native.ReadFixtureControlState();
        var working = state.WorkingOrder;
        Require(frame.SnapshotSha256 == R2 && frame.Snapshot is
            { RunId: Run, Epoch: Epoch, Revision: 2, State: { HeldUnits: 0, ContingentBuyUnits: 4, Complete: false } } &&
            state.HeldUnits == 0 && working is
            { OrderId: "B", Side: "buy", Original: 4, Filled: 0, Canceled: 0, Outstanding: 4, Lifecycle: "open", CancelPending: false });
        return (frame, working!);
    }
    var accepted = ReadAccepted();
    Emit(new { kind = "authorityAcceptanceBarrier", authorityInstance = session, attemptSha256 = attemptSha,
        nativeFrame = accepted.Frame, workingOrder = accepted.Working, dispatchNativeCalls = 1 });

    int queries = 0;
    for (int i = 0; i < 16; i++)
    {
        var request = Read(input, out ended);
        if (ended)
        {
            var terminal = ReadAccepted();
            Emit(new { kind = "authorityReadOnlyEnd", authorityInstance = session, nativeFrame = terminal.Frame,
                workingOrder = terminal.Working, dispatchNativeCalls = 1, lookupReads = queries });
            return 0;
        }
        // There is no second dispatch path, not even for an exact duplicate.
        if (request is not { Operation: "lookup", LookupNonce.Length: 32 } ||
            !request.LookupNonce.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f') ||
            request.Prepared != association.Prepared || request.AttemptSha256 != association.AttemptSha256)
        {
            Emit(new { kind = "lookupUnknown", dispatchNativeCalls = 1 });
            continue;
        }
        var now = ReadAccepted();
        queries++;
        Emit(new { kind = "freshSyntheticWorkingLookup", authorityInstance = session, request.LookupNonce,
            attemptSha256 = association.AttemptSha256, confirmedRevision = now.Frame.Snapshot.Revision,
            nativeFrame = now.Frame, workingOrder = now.Working, dispatchNativeCalls = 1 });
    }
    throw new InvalidDataException("Bounded synthetic lookup budget exhausted.");
}
catch (Exception error) when (error is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
    or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
{
    Console.Error.WriteLine("Synthetic submit authority refused; no external or retry effects.");
    return 1;
}

static Command? Read(Stream input, out bool eof)
{
    byte[] bytes = new byte[4096];
    int used = 0;
    while (used < bytes.Length)
    {
        int next = input.ReadByte();
        if (next == -1)
        {
            eof = used == 0;
            if (!eof) throw new InvalidDataException("Truncated private request.");
            return null;
        }
        if (next == '\n')
        {
            eof = false;
            try
            {
                var command = JsonSerializer.Deserialize<Command>(bytes.AsSpan(0, used), SnapshotCodec.Json);
                return command is not null && bytes.AsSpan(0, used).SequenceEqual(
                    JsonSerializer.SerializeToUtf8Bytes(command, SnapshotCodec.Json)) ? command : null;
            }
            catch (JsonException) { return null; }
        }
        bytes[used++] = (byte)next;
    }
    throw new InvalidDataException("Oversize private request.");
}

static void Require(bool condition)
{
    if (!condition) throw new InvalidDataException("Unexpected exact synthetic order transition.");
}

internal sealed record Intent(int SchemaVersion, string Kind, string AccountScope, string Instrument, string AuthorityInstance,
    string RunId, string Epoch, int PredecessorRevision, string PredecessorSha256, string CheckpointSha256,
    string AttemptId, string CorrelationId, string CommandId, string OrderId, string Side, int Units);
internal sealed record Command(string Operation, Intent Prepared, string AttemptSha256, string? LookupNonce);
