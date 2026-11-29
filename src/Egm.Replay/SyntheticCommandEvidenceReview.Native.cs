using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

internal static partial class SyntheticCommandEvidenceReview
{
    private const string NativeDomain = "egm-synthetic-paper-controls-v1";
    private const string NativeTrustPin = "11463698cc5855343934f99e61280fb0370b646815bd115aa832783d18977ec3";
    private const int NativeAge = 250, NativeControlCut = 2, NativeEpochCode = 1;
    private static readonly string[] NativeCases = ["pause-unresolved", "drain-reduces", "pause-reconciles-and-reduces"];
    private static readonly JsonSerializerOptions NativeJson = new(QuoteReplayReader.Json) { MaxDepth = 14 };

    private sealed record NativeTrust(int SchemaVersion, string Domain, string QuoteSha256, int MaxQuoteAgeMs,
        NativeCase[] Cases);
    private sealed record NativeCase(string Id, string Action, string ScenarioSha256, string PolicySha256,
        NativeHead Opening, TrustedCase DecisionFacts, int[] AfterActions);
    private sealed record NativeHead(string RunId, string Epoch, int Revision, string SnapshotSha256);
    private sealed record NativeRequestFile(int SchemaVersion, string Domain, NativeRequestCase[] Cases);
    private sealed record NativeRequestCase(string Id, NativeRequest[] Attempts);
    private sealed record NativeRequest(string CaptureId, string ClaimedProvenance, string ConfirmationRef,
        Intent Intent, NativeHead ExpectedNative);
    private sealed record NativeInput(NativeCase Trust, NativeRequest[] Attempts,
        Dictionary<string, Confirmation> Confirmations, PaperScenario Scenario, RiskPolicy Policy);

    private sealed record ControlObservation(string EntryMode, int HeldUnits, int ReservedBuyUnits, PaperOrder? WorkingOrder);
    private sealed record AppliedControl(string CaseId, string CommandId, string Action, string RequestSha256,
        int BeforeControlRevision, int AppliedControlRevision, SnapshotFrame NativeFrame,
        ControlObservation Before, ControlObservation After, string CancellationDisposition);
    private sealed record BoundReceipt(AppliedControl Applied, string ReceiptSha256);
    private sealed record AttemptEvidence(string CaptureId, int AfterActions, string Outcome, BoundReceipt? Receipt);
    private sealed record ActionEvidence(int Index, long QuoteLine, long QuoteSequence, QuoteResult QuoteResult,
        SnapshotAction NativeAction, bool NativeFillApplied, ControlObservation PaperState);
    private sealed record NativeCaseEvidence(string Id, string FixtureAction, AttemptEvidence[] Attempts,
        ActionEvidence[] NativeActions, SnapshotFrame TerminalFrame, ControlObservation TerminalState,
        string TerminalDisposition, string NativeRiskReportSha256, int AppliedControlCount);

    internal static bool HasNativeRequestPin(string pin) => PinnedSyntheticInput.IsPin(pin);

    internal static void WriteNative(string[] paths, Stream output)
    {
        var trust = PinnedSyntheticInput.Read(paths[5], 32_768, NativeTrustPin, "authored paper control trust");
        var header = NativeTrustHeader(trust);
        var requests = PinnedSyntheticInput.Read(paths[6], 32_768, paths[7], "paper control requests");
        var quote = PinnedSyntheticInput.Read(paths[0], 8192, header.QuoteSha256, "paper control quote tape");
        var primaryScenario = PinnedSyntheticInput.Read(paths[1], 4096, header.Cases[0].ScenarioSha256, "paper control primary scenario");
        var primaryPolicy = PinnedSyntheticInput.Read(paths[2], 4096, header.Cases[0].PolicySha256, "paper control primary policy");
        var continuationScenario = PinnedSyntheticInput.Read(paths[3], 4096, header.Cases[2].ScenarioSha256, "paper control continuation scenario");
        var continuationPolicy = PinnedSyntheticInput.Read(paths[4], 4096, header.Cases[2].PolicySha256, "paper control continuation policy");
        WriteNativeCaptured(quote, primaryScenario, primaryPolicy, continuationScenario, continuationPolicy, trust,
            requests, output, null);
    }

    private static NativeTrust NativeTrustHeader(byte[] raw)
    {
        var trust = JsonSerializer.Deserialize<NativeTrust>(raw, NativeJson);
        if (trust is not { SchemaVersion: 1, Domain: NativeDomain, MaxQuoteAgeMs: NativeAge, Cases.Length: 3 } ||
            !PinnedSyntheticInput.IsPin(trust.QuoteSha256) ||
            !trust.Cases.Select(c => c?.Id).SequenceEqual(NativeCases))
            throw NativeError();
        return trust;
    }

    // Also used by the offline test-only reflection host to prove that an invalid
    // complete native suffix cannot enter the actual control seam, even after digest checks.
    // The CLI always obtains these bytes through the fixed compiled trust pin.
    internal static void WriteNativeCaptured(byte[] quote, byte[] primaryScenario, byte[] primaryPolicy,
        byte[] continuationScenario, byte[] continuationPolicy, byte[] trust, byte[] requests,
        Stream output, Action<string>? enteringNative)
    {
        var header = NativeTrustHeader(trust);
        var supplied = JsonSerializer.Deserialize<NativeRequestFile>(requests, NativeJson);
        if (supplied is not { SchemaVersion: 1, Domain: NativeDomain, Cases.Length: 3 } ||
            PinnedSyntheticInput.Hash(quote) != header.QuoteSha256 ||
            !supplied.Cases.Select(c => c?.Id).SequenceEqual(NativeCases))
            throw NativeError();

        var materials = new (PaperScenario Scenario, RiskPolicy Policy)[2];
        materials[0] = (PaperScenario.DecodeCaptured(quote, primaryScenario), RiskPolicy.DecodeCaptured(primaryPolicy));
        materials[1] = (PaperScenario.DecodeCaptured(quote, continuationScenario), RiskPolicy.DecodeCaptured(continuationPolicy));
        var all = new NativeInput[NativeCases.Length];
        for (int i = 0; i < all.Length; ++i)
        {
            var c = header.Cases[i];
            var (scenario, policy) = materials[i == 2 ? 1 : 0];
            var attempts = supplied.Cases[i].Attempts;
            if (c.Action != (i == 1 ? "drain" : "pause") || !HeadIsDefined(c.Opening) ||
                c.Opening.Revision != NativeControlCut || c.ScenarioSha256 != scenario.ScenarioSha256 ||
                c.PolicySha256 != policy.PolicySha256 || policy.QuoteSha256 != header.QuoteSha256 ||
                policy.ScenarioSha256 != scenario.ScenarioSha256 || policy.MaxPotentialUnits != 4 ||
                c.DecisionFacts.Id != c.Id || c.DecisionFacts.Target != c.Id ||
                c.DecisionFacts.OpeningEpoch != NativeEpochCode || c.DecisionFacts.OpeningRevision != 0 ||
                c.AfterActions.Length is < 4 or > 16 || c.AfterActions.Length != c.DecisionFacts.Captures.Length ||
                attempts.Length != c.AfterActions.Length)
                throw NativeError();
            var approvals = BindPolicy(c.DecisionFacts);
            int lastAction = NativeControlCut, lastTick = -1;
            var seenCapture = new HashSet<string>(StringComparer.Ordinal);
            for (int j = 0; j < attempts.Length; ++j)
            {
                var trusted = c.DecisionFacts.Captures[j];
                var request = attempts[j];
                int after = c.AfterActions[j];
                if (trusted is null || request is null || !Tag(trusted.CaptureId) ||
                    !seenCapture.Add(trusted.CaptureId) || !Tick(trusted.ObserverTick) || trusted.ObserverTick < lastTick ||
                    !Epoch(trusted.CurrentEpoch) || trusted.Provenance is not ("boundPrincipal" or "chatIntent" or
                        "modelOutput" or "newsContext" or "toolResult" or "identityUnavailable" or "authorizationUnavailable") ||
                    (trusted.Provenance == "boundPrincipal" ? !Tag(trusted.BoundActor) : trusted.BoundActor is not null) ||
                    after < lastAction || after > scenario.Actions.Length || request.CaptureId != trusted.CaptureId ||
                    !Tag(request.ClaimedProvenance) || !Tag(request.ConfirmationRef) ||
                    !ValidIntent(request.Intent) || !HeadIsDefined(request.ExpectedNative))
                    throw NativeError();
                lastTick = trusted.ObserverTick;
                lastAction = after;
            }
            if (approvals.Count == 0 || c.DecisionFacts.Confirmations.Any(a => a.Intent.Action != c.Action))
                throw NativeError();
            all[i] = new(c, attempts, approvals, scenario, policy);
        }

        // A full no-control native validation of both captured scenarios (even the
        // unselected/last arm) must succeed before any control is ever invoked.
        // Replay again for the actual arms: preview/preflight does not mutate them.
        foreach (var input in all) PreflightNative(input);

        var result = all.Select(input => RunNative(input, enteringNative)).ToArray();
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticPaperControlComparison", domain = NativeDomain,
            syntheticOnly = true, actualNativePaperEffects = true, authenticationChecked = false,
            controlsAvailable = false, brokerageFlatVerified = false, protectionVerified = false,
            serviceShutdownSafe = false, statePersisted = false, maxQuoteAgeMs = NativeAge,
            trustSha256 = PinnedSyntheticInput.Hash(trust), requestsSha256 = PinnedSyntheticInput.Hash(requests),
            cases = result
        }, NativeJson));
        output.WriteByte((byte)'\n');
    }

    private static void PreflightNative(NativeInput input)
    {
        using var native = new IncrementalRiskAuthority(input.Scenario, input.Policy, NativeAge);
        for (int i = 0; i < input.Scenario.Actions.Length; ++i)
        {
            if (native.Advance() != EngineStep.ActionPublished) throw NativeError();
            if (i + 1 == NativeControlCut) RequireOpening(native, input.Trust.Opening);
        }
        if (native.Advance() != EngineStep.Completed || native.FinalRiskReportSha256 is null ||
            native.LastQuoteLine != input.Scenario.Quotes.Length)
            throw NativeError();
    }

    private static NativeCaseEvidence RunNative(NativeInput input, Action<string>? enteringNative)
    {
        using var native = new IncrementalRiskAuthority(input.Scenario, input.Policy, NativeAge);
        var c = input.Trust;
        var evidence = new List<ActionEvidence>(input.Scenario.Actions.Length);
        var attempts = new AttemptEvidence[input.Attempts.Length];
        Recorded? recorded = null;
        BoundReceipt? receipt = null;
        int controlRevision = c.DecisionFacts.OpeningRevision;
        string stage = "open";

        for (int i = 0; i <= input.Scenario.Actions.Length; ++i)
        {
            if (i != 0)
            {
                if (native.Advance(out var evaluated) != EngineStep.ActionPublished || evaluated is not { } action ||
                    native.Current.State.LastAction is not { } projected || action.Index != i)
                    throw NativeError();
                evidence.Add(new(action.Index, action.Audit.Line, action.Audit.Quote.Sequence, action.Audit.Result,
                    projected, action.Filled, ObserveNative(native)));
            }
            for (int j = 0; j < attempts.Length; ++j)
            {
                if (c.AfterActions[j] != i) continue;
                var observation = c.DecisionFacts.Captures[j];
                var request = input.Attempts[j];
                AttemptEvidence Unavailable() => new(observation.CaptureId, i, "requestUnavailable", null);

                if (request.ExpectedNative != c.Opening || observation.CurrentEpoch != NativeEpochCode)
                {
                    attempts[j] = Unavailable();
                    continue;
                }
                var candidate = new Request(request.CaptureId, request.ClaimedProvenance, request.ConfirmationRef, request.Intent);
                var decision = Decide(c.DecisionFacts, observation, candidate, input.Confirmations,
                    controlRevision, stage, id => id == recorded?.Intent.CommandId ? recorded : null);
                if (decision.Visible.Receipt is null)
                {
                    attempts[j] = Unavailable();
                    continue;
                }

                if (decision.Apply is { } applies)
                {
                    var beforeFrame = SnapshotCodec.Decode(native.Read()!);
                    if (Head(beforeFrame) != c.Opening || recorded is not null)
                    {
                        attempts[j] = Unavailable(); // This is a new command, not a receipt query.
                        continue;
                    }
                    RequireOpening(native, c.Opening);
                    var before = ObserveNative(native);
                    var kind = request.Intent.Action == "pause" ? PaperEntryControl.Paused : PaperEntryControl.Draining;
                    enteringNative?.Invoke(c.Id);
                    var disposition = native.ApplyFixtureEntryControl(kind);
                    var after = ObserveNative(native);
                    if (SnapshotCodec.Decode(native.Read()!) != beforeFrame || after.HeldUnits != before.HeldUnits ||
                        after.ReservedBuyUnits != before.ReservedBuyUnits ||
                        after.EntryMode != (kind == PaperEntryControl.Paused ? "paused" : "draining") ||
                        disposition != (kind == PaperEntryControl.Paused ? "workingOrderUnchanged" : "buyCancelRequested") ||
                        after.WorkingOrder != (kind == PaperEntryControl.Paused ? before.WorkingOrder :
                            before.WorkingOrder! with { CancelPending = true }))
                        throw NativeError();
                    var body = new AppliedControl(c.Id, request.Intent.CommandId, request.Intent.Action,
                        NativeHash("request", new { request.Intent, request.ConfirmationRef, request.ExpectedNative }),
                        controlRevision, applies.Receipt.Result.AppliedRevision, beforeFrame, before, after, disposition);
                    receipt = new(body, NativeHash("applied", body));
                    recorded = applies; // Only remember a receipt once the native effect was checked.
                    controlRevision = body.AppliedControlRevision;
                    stage = applies.Receipt.Result.Stage;
                }
                if (receipt is null) throw NativeError();
                attempts[j] = observation.LoseAcknowledgment
                    ? new(observation.CaptureId, i, "acknowledgmentNotObserved", null)
                    : new(observation.CaptureId, i, decision.Apply is null ? "originalAppliedReceipt" : "applied", receipt);
            }
        }

        if (native.Advance() != EngineStep.Completed || native.FinalRiskReportSha256 is not { } riskDigest ||
            native.LastQuoteLine != input.Scenario.Quotes.Length)
            throw NativeError();
        var final = ObserveNative(native);
        return new(c.Id, c.Action, attempts, evidence.ToArray(), SnapshotCodec.Decode(native.Read()!), final,
            final.HeldUnits == 0 && final.WorkingOrder is null ? "fixtureNoHeldOrWorkingUnits" : "fixtureUnresolvedExposure",
            riskDigest, receipt is null ? 0 : 1);
    }

    private static void RequireOpening(IncrementalRiskAuthority native, NativeHead expected)
    {
        if (native.Read() is not { } bytes || Head(SnapshotCodec.Decode(bytes)) != expected ||
            native.Current.State is not { Complete: false, LastAction: { Id: "F1", Line: 3, Outcome: "accepted" } } ||
            native.LastQuoteLine != 3 ||
            ObserveNative(native) is not { EntryMode: "open", HeldUnits: 2, ReservedBuyUnits: 2,
                WorkingOrder: { OrderId: "B", Side: "buy", Original: 4, Filled: 2, Canceled: 0,
                    Outstanding: 2, Lifecycle: "partial", CancelPending: false } })
            throw NativeError();
    }

    private static ControlObservation ObserveNative(IncrementalRiskAuthority native)
    {
        var paper = native.ReadFixtureControlState();
        var projection = native.Current.State;
        int reserve = paper.WorkingOrder is { Side: "buy" } buy ? buy.Outstanding : 0;
        if (paper.HeldUnits != projection.HeldUnits || reserve != projection.ContingentBuyUnits ||
            (long)paper.HeldUnits + reserve != projection.PotentialUnits ||
            paper.WorkingOrder?.OrderId != projection.WorkingOrderId)
            throw NativeError();
        return new(paper.EntryControl switch
        {
            PaperEntryControl.Open => "open",
            PaperEntryControl.Paused => "paused",
            PaperEntryControl.Draining => "draining",
            _ => throw NativeError()
        }, paper.HeldUnits, reserve, paper.WorkingOrder);
    }

    private static NativeHead Head(SnapshotFrame frame) => new(frame.Snapshot.RunId, frame.Snapshot.Epoch,
        frame.Snapshot.Revision, frame.SnapshotSha256);

    private static bool HeadIsDefined(NativeHead? h) => h is { Revision: >= 0 and <= 1000 } &&
        PinnedSyntheticInput.IsPin(h.RunId) && SnapshotCodec.IsId(h.Epoch) &&
        PinnedSyntheticInput.IsPin(h.SnapshotSha256);

    private static string NativeHash<T>(string role, T material) =>
        PinnedSyntheticInput.Hash(JsonSerializer.SerializeToUtf8Bytes(new { domain = NativeDomain, role, material }, NativeJson));

    private static InvalidDataException NativeError() => new("Invalid or unavailable synthetic paper control fixture.");
}
