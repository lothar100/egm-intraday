using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// This class folds authored lab facts. It has no original-impact command dispatch surface.
internal static partial class SyntheticCommandEvidenceReview
{
    private const string TrustedTapeSha256 = "317b11a8e0e8a1340268e1be4ed44578f44f7cff9751f8b3a43535615a044b1a";
    private const string Mode = "syntheticPaper";
    private const int Limit = 128 << 10;
    private const int MaxTick = 1_000_000;
    private sealed record TrustedTape(int SchemaVersion, TrustedCase[] Cases);
    private sealed record TrustedCase(string Id, string Target, int OpeningEpoch, int OpeningRevision,
        Capture[] Captures, Grant[] Grants, Confirmation[] Confirmations);
    private sealed record Capture(string CaptureId, int ObserverTick, int CurrentEpoch, string Provenance,
        string? BoundActor, bool RevisionEvidenceCurrent, bool LoseAcknowledgment);
    private sealed record Grant(string Actor, string Capability, string Target, string Mode,
        int FromTick, int ExpiresBeforeTick, int? RevokedAtTick);
    private sealed record Confirmation(string Id, Intent Intent,
        int FromTick, int ExpiresBeforeTick, int? RevokedAtTick);
    private sealed record Intent(string CommandId, string Actor, string Capability, string Action, string Target,
        string Mode, int ExpectedEpoch, int ExpectedRevision, string ReasonCode);
    private sealed record Requests(int SchemaVersion, RequestCase[] Cases);
    private sealed record RequestCase(string Id, Request[] Attempts);
    private sealed record Request(string CaptureId, string ClaimedProvenance, string ConfirmationRef, Intent Intent);
    private sealed record ReceiptBody(string CommandId, string Action, string Target, string Mode,
        int AppliedEpoch, int AppliedRevision, string Stage);
    private sealed record Receipt(ReceiptBody Result, string ReceiptSha256);
    private sealed record Recorded(Intent Intent, string ConfirmationId, Receipt Receipt);
    private sealed record Projection(string CaptureId, string Outcome, Receipt? Receipt);
    private sealed record InternalLabState(int Epoch, int Revision, string Stage, int AppliedCommandCount);
    private sealed record CaseResult(string Id, Projection[] ClientProjections, InternalLabState InternalLabState);

    internal static void Write(string trustedPath, string requestPath, Stream output)
    {
        // The release pins exact fixture bytes. Neither a caller-provided pin nor body can supply
        // the principal, state context, approval or transport classification. Read both once.
        var trustedBytes = PaperScenario.ReadBounded(trustedPath, "trustedCommandFixtureLimit", Limit);
        if (!Convert.ToHexStringLower(SHA256.HashData(trustedBytes)).Equals(TrustedTapeSha256, StringComparison.Ordinal))
            throw new InvalidDataException("Unrecognized authored trust fixture.");
        var trusted = JsonSerializer.Deserialize<TrustedTape>(trustedBytes, QuoteReplayReader.Json);
        var requests = JsonSerializer.Deserialize<Requests>(
            PaperScenario.ReadBounded(requestPath, "untrustedCommandFixtureLimit", Limit), QuoteReplayReader.Json);
        if (trusted is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 16 } ||
            requests is not { SchemaVersion: 1 } || requests.Cases.Length != trusted.Cases.Length)
            throw new InvalidDataException("Expected exact paired case inventory.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var cases = new CaseResult[trusted.Cases.Length];
        for (int i = 0; i < cases.Length; i++)
        {
            var c = trusted.Cases[i];
            var supplied = requests.Cases[i];
            if (c is null || !Tag(c.Id) || !Tag(c.Target) || !ids.Add(c.Id) || !Revision(c.OpeningRevision) ||
                !Epoch(c.OpeningEpoch) || c.Captures.Length is < 1 or > 48 || c.Grants.Length > 24 ||
                c.Confirmations.Length > 24 || supplied is null || supplied.Id != c.Id ||
                supplied.Attempts.Length != c.Captures.Length)
                throw new InvalidDataException("Invalid case or changed coverage.");
            cases[i] = Fold(c, supplied);
        }
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticCommandEvidenceReview", simulatedOnly = true,
            trustedFixtureIsAuthoredNotAuthenticated = true, actualAuthenticationChecked = false,
            actualCommandsSent = 0, externalEffectsMade = false, durableReceiptStoreVerified = false,
            operationalBridgeConfigured = false, executionAndRiskAuthority = false,
            cases
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static CaseResult Fold(TrustedCase trusted, RequestCase supplied)
    {
        var captures = new HashSet<string>(StringComparer.Ordinal);
        var confirmations = BindPolicy(trusted);
        var recorded = new Dictionary<string, Recorded>(StringComparer.Ordinal);
        var result = new Projection[trusted.Captures.Length];
        int epoch = trusted.OpeningEpoch, revision = trusted.OpeningRevision, lastTick = -1;
        string stage = "open";
        for (int i = 0; i < result.Length; i++)
        {
            var capture = trusted.Captures[i];
            var row = supplied.Attempts[i];
            if (capture is null || !Tag(capture.CaptureId) || !captures.Add(capture.CaptureId) ||
                !Tick(capture.ObserverTick) || capture.ObserverTick < lastTick ||
                !Epoch(capture.CurrentEpoch) || capture.CurrentEpoch < epoch || capture.CurrentEpoch > epoch + 1 ||
                capture.Provenance is not ("boundPrincipal" or "chatIntent" or "modelOutput" or "newsContext" or "toolResult"
                    or "identityUnavailable" or "authorizationUnavailable") ||
                (capture.Provenance == "boundPrincipal" ? !Tag(capture.BoundActor) : capture.BoundActor is not null) ||
                row is null || row.CaptureId != capture.CaptureId || !Tag(row.ClaimedProvenance) ||
                !Tag(row.ConfirmationRef) || !ValidIntent(row.Intent))
                throw new InvalidDataException("Malformed request or changed capture binding.");
            lastTick = capture.ObserverTick;
            epoch = capture.CurrentEpoch; // Independent authored epoch observation; not advanced by any command.
            var decision = Decide(trusted, capture, row, confirmations, revision, stage,
                id => recorded.GetValueOrDefault(id));
            result[i] = capture.LoseAcknowledgment && decision.Visible.Receipt is not null
                ? new(capture.CaptureId, "acknowledgmentNotObserved", null)
                : decision.Visible;
            if (decision.Apply is { } applied)
            {
                revision = applied.Receipt.Result.AppliedRevision;
                stage = applied.Receipt.Result.Stage;
                recorded.Add(applied.Intent.CommandId, applied);
            }
        }
        return new(trusted.Id, result, new(epoch, revision, stage, recorded.Count));
    }

    private static Dictionary<string, Confirmation> BindPolicy(TrustedCase trusted)
    {
        var confirmations = new Dictionary<string, Confirmation>(StringComparer.Ordinal);
        foreach (var approval in trusted.Confirmations)
        {
            if (approval is null || !Tag(approval.Id) || !ValidIntent(approval.Intent) ||
                !ExactAction(approval.Intent) || approval.Intent.Target != trusted.Target ||
                approval.Intent.Mode != Mode ||
                !Window(approval.FromTick, approval.ExpiresBeforeTick, approval.RevokedAtTick) ||
                !confirmations.TryAdd(approval.Id, approval))
                throw new InvalidDataException("Malformed authored confirmation evidence.");
        }
        foreach (var grant in trusted.Grants)
        {
            if (grant is null || !Tag(grant.Actor) || grant.Target != trusted.Target ||
                grant.Mode != Mode || grant.Capability is not ("stateRead" or "pauseRequest" or "drainRequest") ||
                !Window(grant.FromTick, grant.ExpiresBeforeTick, grant.RevokedAtTick))
                throw new InvalidDataException("Malformed authored scope grant.");
        }
        return confirmations;
    }

    private sealed record Decision(Projection Visible, Recorded? Apply = null);

    private static Decision Decide(TrustedCase trusted, Capture capture, Request row,
        Dictionary<string, Confirmation> confirmations, int revision, string stage, Func<string, Recorded?> lookup)
    {
        var intent = row.Intent;
        var refused = new Decision(new(capture.CaptureId, "requestUnavailable", null));
        int tick = capture.ObserverTick, epoch = capture.CurrentEpoch;
        // Current independently supplied principal, grant, exact approval and epoch precede lookup.
        // A request's asserted provenance is never included in that proof.
        if (capture.Provenance != "boundPrincipal" || capture.BoundActor != intent.Actor ||
            intent.Mode != Mode || intent.Target != trusted.Target || intent.ExpectedEpoch != epoch ||
            !ExactAction(intent) ||
            !trusted.Grants.Any(g => g.Actor == capture.BoundActor && g.Capability == intent.Capability &&
                g.Target == intent.Target && g.Mode == intent.Mode &&
                Current(tick, g.FromTick, g.ExpiresBeforeTick, g.RevokedAtTick)) ||
            !confirmations.TryGetValue(row.ConfirmationRef, out var approval) ||
            approval.Intent != intent ||
            !Current(tick, approval.FromTick, approval.ExpiresBeforeTick, approval.RevokedAtTick))
            return refused;

        Projection Visible(Receipt receipt) => new(capture.CaptureId, "receiptObserved", receipt);
        if (lookup(intent.CommandId) is { } old)
            return old.Intent == intent && old.ConfirmationId == row.ConfirmationRef
                ? new(Visible(old.Receipt))
                : refused;

        // Only a new fictional state transition needs current revision evidence.
        if (!capture.RevisionEvidenceCurrent || intent.ExpectedRevision != revision ||
            (intent.Action == "pause" ? stage != "open" : stage == "drainRequested"))
            return refused;
        string nextStage = intent.Action == "pause" ? "pauseRequested" : "drainRequested";
        var body = new ReceiptBody(intent.CommandId, intent.Action, intent.Target, intent.Mode,
            epoch, checked(revision + 1), nextStage);
        var material = JsonSerializer.SerializeToUtf8Bytes(new { domain = "egm-synthetic-command-receipt-v1", body },
            QuoteReplayReader.Json);
        var receipt = new Receipt(body, Convert.ToHexStringLower(SHA256.HashData(material)));
        return new(Visible(receipt), new(intent, row.ConfirmationRef, receipt));
    }

    private static bool ValidIntent(Intent? value) => value is { } i && Tag(i.CommandId) && Tag(i.Actor) &&
        Tag(i.Capability) && Tag(i.Action) && Tag(i.Target) && Tag(i.Mode) && Epoch(i.ExpectedEpoch) &&
        Revision(i.ExpectedRevision) && Tag(i.ReasonCode);
    private static bool ExactAction(Intent i) => ((i.Action, i.Capability) is
        ("pause", "pauseRequest") or ("drain", "drainRequest")) &&
        i.ReasonCode is "operatorRequested" or "scheduledMaintenance";
    private static bool Current(int now, int from, int expires, int? revoked) =>
        now >= from && now < expires && (!revoked.HasValue || now < revoked.Value);
    private static bool Window(int from, int expires, int? revoked) =>
        Tick(from) && Tick(expires) && from < expires &&
        (!revoked.HasValue || revoked.Value >= from && revoked.Value < expires);
    private static bool Epoch(int n) => n is >= 1 and <= 10000;
    private static bool Revision(int n) => n is >= 0 and <= 100000;
    private static bool Tick(int n) => n is >= 0 and <= MaxTick;
    private static bool Tag(string? value) => value is { Length: >= 1 and <= 48 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');
}
