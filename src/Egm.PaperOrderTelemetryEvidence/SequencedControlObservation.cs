using System.Buffers.Binary;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

internal static class SequencedControlObservation
{
    private const string Protocol = "sealed-synthetic-sequenced-control-v1";
    private const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioSha = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee";
    private const string PolicySha = "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057";
    private const string NativeRun = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747";
    private const string BaseEpoch = "incremental-fixture-epoch";
    private const string AtControl = "63952cc0e07ea4d67de6429c7a3ff2c31c924352245c335f9324cc2636ee363a";
    private const int ControlRevision = 3, Age = 250, MaximumFrameLength = 4096, MaximumTranscriptLength = 64 << 10;

    private sealed record Scope(string Domain, string Branch, string QuoteSha256, string ScenarioSha256,
        string PolicySha256, int MaxQuoteAgeMs);
    private sealed record Step(long QuoteLine, long QuoteSequence, string QuoteResult, bool FillApplied, Fill? Fill);
    private sealed record Fill(string OrderId, string Side, int Units);
    private sealed record Observation(int SchemaVersion, Scope Scope, int Sequence, string? PreviousObservationSha256,
        string Event, string SnapshotBase64, string EntryMode, PaperOrder? WorkingOrder, Step? NativeStep,
        string? ControlDisposition, string? TerminalRiskSha256);
    private sealed record Envelope(Observation Observation, string ObservationSha256);

    internal static void Write(string branch, string[] paths, Stream output)
    {
        var quote = PinnedSyntheticInput.Read(paths[0], 16 << 10, QuoteSha, "sealed observation quote tape");
        var scenario = PinnedSyntheticInput.Read(paths[1], 4096, ScenarioSha, "sealed observation scenario");
        var policy = PinnedSyntheticInput.Read(paths[2], 4096, PolicySha, "sealed observation unit cap");
        WriteCaptured(branch, quote, scenario, policy, output, null);
    }

    internal static void WriteCaptured(string branch, byte[] quote, byte[] scenarioBytes, byte[] policyBytes, Stream output,
        Action<string,int>? enteringNative)
    {
        var (mode, disposition, expectedRisk) = branch switch
        {
            "pause" => (PaperEntryControl.Paused, "workingOrderUnchanged", "a2e13e7edb12ff6c34d11cfe213f562916fc75715264f56278cf7fa623ce7d2a"),
            "drain" => (PaperEntryControl.Draining, "buyCancelRequested", "312df915325ebf01425f803229bb80164055509497080fbdcb8f5b758a46dde6"),
            _ => throw new InvalidDataException("Unknown synthetic observation branch.")
        };
        Require(quote.Length <= (16 << 10) && scenarioBytes.Length <= 4096 && policyBytes.Length <= 4096 &&
                SnapshotCodec.Hash(quote) == QuoteSha && SnapshotCodec.Hash(scenarioBytes) == ScenarioSha &&
                SnapshotCodec.Hash(policyBytes) == PolicySha);
        var scenario = PaperScenario.DecodeCaptured(quote, scenarioBytes);
        var policy = RiskPolicy.DecodeCaptured(policyBytes);
        Require(scenario is { Actions.Length: 11, Quotes.Length: 23 } && policy.QuoteSha256 == QuoteSha &&
            policy.ScenarioSha256 == ScenarioSha && policy.MaxPotentialUnits == 4);
        // Validate the entire immutable quote suffix and action inventory without mutating any native position.
        var quotes = new QuoteReplayReader(Age).Read(scenario.Quotes).ToArray();
        Require(quotes.Length == 23 && quotes.All(row => row.Quote is { Source: "synthetic", Instrument: "DEMO" }) &&
                scenario.Actions.All(action => action.Line <= quotes.Length));
        var scope = new Scope(Protocol, branch, QuoteSha, ScenarioSha, PolicySha, Age);
        using var encoded = new MemoryStream();
        using var native = new IncrementalRiskAuthority(scenario, policy, Age);
        string? previous = null;
        int seq = 0;

        byte[] Capture(string what, int revision, Step? nativeStep = null, string? controlDisposition = null,
            string? risk = null)
        {
            byte[] raw = native.Read() ?? throw new InvalidDataException("Missing synthetic observation.");
            var frame = SnapshotCodec.Decode(raw);
            var state = frame.Snapshot.State;
            var nativeState = native.ReadFixtureControlState();
            var working = nativeState.WorkingOrder;
            Require(frame.Snapshot == native.Current && frame.Snapshot.RunId == NativeRun &&
                frame.Snapshot.Epoch == BaseEpoch && frame.Snapshot.Revision == revision &&
                state.Complete == (what == "terminal") && state.HeldUnits == nativeState.HeldUnits &&
                state.WorkingOrderId == working?.OrderId && state.ContingentBuyUnits == (working?.Side == "buy" ? working.Outstanding : 0));
            if (working is not null)
                Require(working.Outstanding > 0 && (long)working.Filled + working.Canceled + working.Outstanding == working.Original);
            string label = nativeState.EntryControl switch
            {
                PaperEntryControl.Open => "open",
                PaperEntryControl.Paused => "paused",
                PaperEntryControl.Draining => "draining",
                _ => throw new InvalidDataException("Unknown synthetic entry mode.")
            };
            Require(nativeState.EntryControl == (seq <= ControlRevision ? PaperEntryControl.Open : mode));
            var body = new Observation(1, scope, seq++, previous, what, Convert.ToBase64String(raw),
                label, working, nativeStep, controlDisposition, risk);
            previous = SnapshotCodec.Hash(JsonSerializer.SerializeToUtf8Bytes(body, SnapshotCodec.Json));
            var row = JsonSerializer.SerializeToUtf8Bytes(new Envelope(body, previous), SnapshotCodec.Json);
            Require(row.Length is > 0 and <= MaximumFrameLength && encoded.Length + 4 + row.Length <= MaximumTranscriptLength);
            Span<byte> header = stackalloc byte[4];
            BinaryPrimitives.WriteInt32BigEndian(header, row.Length);
            encoded.Write(header);
            encoded.Write(row);
            return raw;
        }

        Capture("genesis", 0);
        for (int rev = 1; rev <= 11; rev++)
        {
            var preceding = native.ReadFixtureControlState();
            enteringNative?.Invoke("advance", rev);
            Require(native.Advance(out var measured) == EngineStep.ActionPublished &&
                measured is { } && measured.Value.Index == rev);
            var a = measured!.Value;
            Require(a.Audit == quotes[checked((int)a.Audit.Line - 1)] &&
                native.Current.State.LastAction is { } latest && latest.Id == a.Action.Id && latest.Outcome == a.Outcome &&
                latest.Reason == a.Reason);
            Fill? fill = null;
            if (a.Filled)
            {
                Require(a.Outcome == "accepted" && a.Action.Type == "fill" && preceding.WorkingOrder is not null &&
                    preceding.WorkingOrder.OrderId == a.Action.OrderId && a.Action.Units is > 0);
                var order = preceding.WorkingOrder!;
                var units = a.Action.Units!.Value;
                Require(a.HeldAfter == checked(preceding.HeldUnits + (order.Side == "buy" ? units : -units)));
                fill = new(order.OrderId, order.Side, units);
            }
            string quoteResult = JsonNamingPolicy.CamelCase.ConvertName(a.Audit.Result.ToString());
            var raw = Capture("nativeAction", rev,
                new(a.Audit.Line, a.Audit.Quote.Sequence, quoteResult, a.Filled, fill));
            if (rev == ControlRevision)
            {
                var before = native.ReadFixtureControlState();
                Require(SnapshotCodec.Decode(raw).SnapshotSha256 == AtControl &&
                    before is { EntryControl: PaperEntryControl.Open, HeldUnits: 2,
                        WorkingOrder: { OrderId: "B", Side: "buy", Original: 4, Filled: 2, Canceled: 0, Outstanding: 2,
                            Lifecycle: "partial", CancelPending: false } });
                enteringNative?.Invoke("fixtureControl", rev);
                string applied = native.ApplyFixtureEntryControl(mode);
                var after = native.ReadFixtureControlState();
                Require(applied == disposition && after.EntryControl == mode && after.HeldUnits == before.HeldUnits &&
                    after.WorkingOrder == before.WorkingOrder! with { CancelPending = mode == PaperEntryControl.Draining });
                var controlled = Capture("fixtureControl", rev, controlDisposition: applied);
                Require(raw.AsSpan().SequenceEqual(controlled));
            }
        }
        enteringNative?.Invoke("complete", 12);
        Require(native.Advance(out var terminalAction) == EngineStep.Completed && terminalAction is null &&
                native.LastQuoteLine == 23 && native.FinalRiskReportSha256 == expectedRisk);
        Capture("terminal", 12, risk: native.FinalRiskReportSha256);
        Require(seq == 14);
        // Start public output only after the complete in-memory typed capture succeeds.
        encoded.Position = 0;
        encoded.CopyTo(output);
    }

    private static void Require(bool condition)
    {
        if (!condition)
            throw new InvalidDataException("Invalid or unavailable sequenced synthetic control observation.");
    }
}
