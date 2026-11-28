using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal static partial class SyntheticCommandEvidenceReview
{
    private const string LabRequestPin = "163330317933c20009f689ab393faf03c3157daed01c9227f0c577fcae3a0c50";
    private sealed record LabSlot(string Protocol, string Scope, string Case, int Epoch, int Revision, string Stage,
        string? Origin, Recorded? Record);
    private sealed record LabResponse(string Outcome, Receipt? Receipt);
    private sealed record LabPlan(byte[] Output, byte[]? Replacement);

    // Exact fixture-only evaluator for the private process-loss test host. No Replay CLI route,
    // access decision about real credentials, I/O to a command target, or state publication.
    internal static byte[] PlanLossLab(string fixturePath, string requestsPath, string scope, string caseId,
        string captureId, byte[] committed)
    {
        var trustBytes = PaperScenario.ReadBounded(fixturePath, "trustedCommandFixtureLimit", Limit);
        var requestBytes = PaperScenario.ReadBounded(requestsPath, "untrustedCommandFixtureLimit", Limit);
        if (Convert.ToHexStringLower(SHA256.HashData(trustBytes)) != TrustedTapeSha256 ||
            Convert.ToHexStringLower(SHA256.HashData(requestBytes)) != LabRequestPin ||
            !Tag(scope) || committed.Length > 4096)
            throw new InvalidDataException("Unrecognized exact command-loss lab context.");
        string[] origins = caseId switch
        {
            "lost-ack-and-immutable-identity" => ["capture-03", "capture-04"],
            "untrusted-provenance-and-missing-grant" or "epoch-rollover-no-rebind" => ["capture-01"],
            "grant-expiry" or "confirmation-expiry" or "grant-revocation" or "confirmation-revocation" => ["capture-02"],
            _ => throw new InvalidDataException("Case is not a command-loss lab.")
        };
        var trusted = JsonSerializer.Deserialize<TrustedTape>(trustBytes, QuoteReplayReader.Json)!
            .Cases.Single(c => c.Id == caseId);
        var supplied = JsonSerializer.Deserialize<Requests>(requestBytes, QuoteReplayReader.Json)!
            .Cases.Single(c => c.Id == caseId);
        var confirmations = BindPolicy(trusted);
        var initial = new LabSlot("synthetic-command-loss-v1", scope, caseId, trusted.OpeningEpoch,
            trusted.OpeningRevision, "open", null, null);
        if (captureId == "enroll")
        {
            if (committed.Length != 0)
                throw new InvalidDataException("The lab is already initialized.");
            return Wire(new LabPlan(Wire(new LabResponse("initialized", null)), Wire(initial)));
        }

        // Fixed authored inventory: reconstruct the *only* possible committed heads
        // independently from the pinned fixture and shared transition, not from disk claims.
        var heads = new Dictionary<string, LabSlot>(StringComparer.Ordinal);
        foreach (string origin in origins)
        {
            int i = Index(origin);
            var decision = Decide(trusted, trusted.Captures[i], supplied.Attempts[i], confirmations,
                initial.Revision, initial.Stage, _ => null);
            var record = decision.Apply ?? throw new InvalidDataException("Invalid authored lab origin.");
            var body = record.Receipt.Result;
            heads.Add(origin, initial with { Epoch = body.AppliedEpoch, Revision = body.AppliedRevision,
                Stage = body.Stage, Origin = origin, Record = record });
        }
        LabSlot? current = Wire(initial).AsSpan().SequenceEqual(committed) ? initial : null;
        foreach (var head in heads.Values)
            if (Wire(head).AsSpan().SequenceEqual(committed))
                current = head;
        if (current is null)
            throw new InvalidDataException("Unknown or incomplete committed joint lab state.");

        int cut = Index(captureId);
        var denied = new LabPlan(Wire(new LabResponse("requestUnavailable", null)), null);
        if (current.Origin is { } prior && cut < Index(prior))
            return Wire(denied); // A caller cannot retrieve an effect from before its authored observation.
        // The old fold can model a lost acknowledgment. This host uses the actual process
        // boundary instead and must not preemptively suppress a legitimate decision result.
        var attempted = Decide(trusted, trusted.Captures[cut], supplied.Attempts[cut], confirmations,
            current.Revision, current.Stage, id => id == current.Record?.Intent.CommandId ? current.Record : null);
        byte[]? replacement = null;
        if (attempted.Apply is not null)
        {
            // At most one command can commit per isolated store. This is a bounded laboratory,
            // not a production transaction log or a sanctioned command route.
            if (current.Record is not null || !heads.TryGetValue(captureId, out var head))
                return Wire(denied);
            replacement = Wire(head);
        }
        return Wire(new LabPlan(Wire(new LabResponse(attempted.Visible.Outcome, attempted.Visible.Receipt)), replacement));

        int Index(string id)
        {
            int found = Array.FindIndex(trusted.Captures, c => c.CaptureId == id);
            return found >= 0 ? found : throw new InvalidDataException("Unknown authored observer cut.");
        }
    }

    private static byte[] Wire<T>(T value) => JsonSerializer.SerializeToUtf8Bytes(value, QuoteReplayReader.Json);
}
