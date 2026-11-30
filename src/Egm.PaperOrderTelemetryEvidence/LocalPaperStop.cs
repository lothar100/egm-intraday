using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

internal static class LocalPaperStop
{
    private const string Scope = "local-synthetic-paper-stop-v1";
    private const int DecisionMs = 20_000;
    private const int Age = 250;
    private const int MaxRequest = 768;
    private const string Quote = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string Scenario = "5cb1591b46acbb8c0404c52cfee0ca109e09cb149cacda439c8e20dda99ad663";
    private const string Policy = "8e8d2556846c399b061188fefd74bde5c8ba39e34b32bd64589ed0b31de26774";
    private const string Run = "32fb61757e4d6bb078bef0307bc3854dbf5256e07abf8256f278e829ffcfe385";
    private const string Head = "a6575a9b426a0c3e61f7ff532f1cbc8eaa95526ab0b50267e4f32efc6f05299e";
    private const string Epoch = "incremental-fixture-epoch";

    private sealed record State(string EntryMode, int Held, int ReservedBuy, PaperOrder? WorkingOrder);
    private sealed record Step(SnapshotAction Action, bool NativeFill, QuoteResult QuoteResult, long QuoteSequence, State State);
    private sealed record Confirmation(string Scope, string Nonce, string RunId, string Epoch, int Revision,
        string SnapshotSha256, string ExpectedMode, string Action);

    private static void Need(bool ok)
    {
        if (!ok) throw new InvalidDataException("Local synthetic stop refused.");
    }

    private static byte[] Wire<T>(T data) => JsonSerializer.SerializeToUtf8Bytes(data, QuoteReplayReader.Json);

    private static void Emit<T>(Stream output, T value)
    {
        byte[] raw = Wire(value);
        Need(raw.Length < 24 << 10);
        output.Write(raw);
        output.WriteByte((byte)'\n');
        output.Flush();
    }

    private static State Observe(IncrementalRiskAuthority a)
    {
        var s = a.ReadFixtureControlState();
        var label = s.EntryControl switch
        {
            PaperEntryControl.Open => "open",
            PaperEntryControl.Paused => "paused",
            PaperEntryControl.Draining => "draining",
            _ => throw new InvalidDataException()
        };
        var view = a.Current.State;
        int reserved = s.WorkingOrder is {Side: "buy"} b ? b.Outstanding : 0;
        Need(view.HeldUnits == s.HeldUnits && view.ContingentBuyUnits == reserved &&
            view.WorkingOrderId == s.WorkingOrder?.OrderId);
        return new(label, s.HeldUnits, reserved, s.WorkingOrder);
    }

    private static SnapshotFrame Frame(IncrementalRiskAuthority a) =>
        SnapshotCodec.Decode(a.Read() ?? throw new InvalidDataException());

    private static Step Advance(IncrementalRiskAuthority a, int expected)
    {
        Need(a.Advance(out var e) == EngineStep.ActionPublished);
        var item = e ?? throw new InvalidDataException();
        var action = a.Current.State.LastAction ?? throw new InvalidDataException();
        Need(item.Index == expected && action.Index == expected &&
            item.Action.Id == action.Id && item.Action.Line == action.Line);
        return new(action, item.Filled, item.Audit.Result, item.Audit.Quote.Sequence, Observe(a));
    }

    private static void Opening(SnapshotFrame f, State s)
    {
        Need(f.Snapshot is {RunId: Run, Epoch: Epoch, Revision: 2, State.Complete: false} &&
            f.SnapshotSha256 == Head &&
            s is {EntryMode: "open", Held: 2, ReservedBuy: 2,
                WorkingOrder: {OrderId: "B", Side: "buy", Original: 4, Filled: 2, Canceled: 0,
                    Outstanding: 2, Lifecycle: "partial", CancelPending: false}});
    }

    private static long Now() => Stopwatch.GetTimestamp();

    private static byte[] ReadExactlyOneInput(Stream input, long deadline)
    {
        byte[] raw = new byte[MaxRequest + 1];
        int offset = 0;
        while (offset < raw.Length)
        {
            int got = input.Read(raw.AsSpan(offset));
            Need(Now() < deadline);
            if (got == 0)
                break;
            offset += got;
        }
        Need(offset is > 1 and <= MaxRequest && raw[offset - 1] == (byte)'\n');
        return raw.AsSpan(0, offset - 1).ToArray();
    }

    internal static async Task RunAsync(string[] paths, Stream input, Stream output)
    {
        var quote = PinnedSyntheticInput.Read(paths[0], 8192, Quote, "frozen operator quote");
        var scen = PinnedSyntheticInput.Read(paths[1], 4096, Scenario, "frozen operator scenario");
        var policy = PinnedSyntheticInput.Read(paths[2], 4096, Policy, "frozen operator risk policy");
        var script = PaperScenario.DecodeCaptured(quote, scen);
        var risk = RiskPolicy.DecodeCaptured(policy);
        Need(script.Actions.Length == 9 && risk is { QuoteSha256: Quote, ScenarioSha256: Scenario, MaxPotentialUnits: 4 });

        // Validate every ordinary native action/quote before exposing a choice.
        // This object never sees an operator command and is not the displayed authority.
        using (var check = new IncrementalRiskAuthority(script, risk, Age))
        {
            for (int i = 1; i <= 9; ++i)
            {
                Advance(check, i);
                if (i == 2) Opening(Frame(check), Observe(check));
            }
            Need(check.Advance() == EngineStep.Completed && check.LastQuoteLine == script.Quotes.Length &&
                check.Advance() == EngineStep.Terminal);
        }

        using var live = new IncrementalRiskAuthority(script,risk,Age);
        Step[] start = [Advance(live,1),Advance(live,2)];
        var before = Observe(live);
        var opening = Frame(live);
        Opening(opening,before);
        string nonce = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
        long deadline = checked(Now() + DecisionMs * Stopwatch.Frequency / 1000);
        using var timer = new CancellationTokenSource(DecisionMs);
        Emit(output, new { kind="operatorPreview", scope=Scope, nonce, decisionMs=DecisionMs,
            frame=opening, current=before, actions=start });
        // Unix standard-input reads may not cancel a blocked pipe read. The
        // decision continuation times out independently. The background thread
        // can only return input bytes; it never holds or sees the authority.
        byte[] raw = await Task.Run(() => ReadExactlyOneInput(input, deadline)).WaitAsync(timer.Token);
        var req = JsonSerializer.Deserialize<Confirmation>(raw, QuoteReplayReader.Json) ?? throw new InvalidDataException();
        Need(raw.AsSpan().SequenceEqual(Wire(req)) &&
            req is {Scope: Scope, RunId: Run, Epoch: Epoch, Revision: 2, SnapshotSha256: Head,
                ExpectedMode: "open", Action: "pause" or "drain"} && req.Nonce == nonce);
        Opening(Frame(live),Observe(live));
        bool draining = req.Action == "drain";
        // Same exclusive continuation, no await/IPC, retries, or intervening work
        // between the final monotonic admission sample and native mutation.
        if (Now() >= deadline || timer.IsCancellationRequested)
            throw new OperationCanceledException();
        string disposition = live.ApplyFixtureEntryControl(draining ? PaperEntryControl.Draining : PaperEntryControl.Paused);
        var after = Observe(live);
        Need(Frame(live) == opening && after.Held == before.Held && after.ReservedBuy == before.ReservedBuy &&
            after.WorkingOrder == before.WorkingOrder! with { CancelPending = draining });
        var later = new List<Step>(7);
        for (int i = 3; i <= 9; ++i) later.Add(Advance(live,i));
        Need(live.Advance() == EngineStep.Completed && live.LastQuoteLine == script.Quotes.Length);
        var end = Frame(live);
        var state = Observe(live);
        var riskSha = live.FinalRiskReportSha256;
        Need(riskSha is not null && live.Advance() == EngineStep.Terminal);
        Emit(output,new {kind="operatorTerminal",scope=Scope,nonce,action=req.Action,
            commandSha256=SnapshotCodec.Hash(raw),openingSnapshotSha256=Head,disposition,
            after,actions=later,terminalFrame=end,terminal=state,riskSha256=riskSha,syntheticOnly=true,
            brokerageFlatVerified=false,protectionVerified=false,serviceShutdownSafe=false});
    }
}
