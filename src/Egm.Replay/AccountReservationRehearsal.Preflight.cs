using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal static partial class AccountReservationRehearsal
{
    private const string PreflightProtocol = "synthetic-reservation-preflight-v1";
    private const string PreflightSidecarSha = "72bda157204fcb4a84626ae1ab57087b09bb63889305dd89322b81307016940a";
    private const string PreflightContinuitySha = "c0b9e25d928ef578b01d10b27857e54b92489002bd0583c7d3a155d90b91a743";
    private sealed record PreflightPlan(int SchemaVersion, string Protocol, string ContinuitySha256, Proof[] Cases);
    private sealed record Proof(string CaseId, string Account, string Instrument, string Epoch, int Cursor, long SourceTick,
        long EvaluationCutTick, Caps Caps, Attribution[] Attribution, OrderVersion[] OrderVersions, Proposal[] Proposals);
    private sealed record EvaluatedCohorts(Caps Caps, string[] PreExistingBreaches, Exposure Opening, List<Cohort> Cohorts, Exposure? Terminal);

    private sealed record OpeningProof(Proof Proof, AccountContinuityRehearsal.PreflightEvidence Observed,
        Exposure? Opening, string Verdict);

    private static OpeningProof ReadVerifiedOpening(string continuityPath, string exactCase, string sidecarPath)
    {
        var raw = PaperScenario.ReadBounded(continuityPath, "preflightContinuityByteLimit", 128 << 10);
        var proofBytes = PaperScenario.ReadBounded(sidecarPath, "preflightSidecarByteLimit", 128 << 10);
        if (Digest(raw) != PreflightContinuitySha)
            throw new InvalidDataException("Preflight requires the exact frozen account continuity capture.");
        if (Digest(proofBytes) != PreflightSidecarSha)
            throw new InvalidDataException("Preflight requires the independently pinned complete version and attribution sidecar.");

        var plan = JsonSerializer.Deserialize<PreflightPlan>(proofBytes, QuoteReplayReader.Json);
        if (plan is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 32 } ||
            plan.Protocol != PreflightProtocol || plan.ContinuitySha256 != PreflightContinuitySha)
            throw new InvalidDataException("Invalid fixed preflight sidecar.");
        var proofs = plan.Cases.ToDictionary(p => p.CaseId, StringComparer.Ordinal);
        if (!proofs.TryGetValue(exactCase, out var proof))
            throw new InvalidDataException("No fixed preflight proof for that case.");

        var observed = AccountContinuityRehearsal.TerminalForReservation(raw, exactCase);
        Exposure? verified = null;
        string verdict = "continuityLockedAtFinalCut";
        if (!observed.RecoveryLock && observed.Current is { } terminal && terminal.Cursor == observed.StreamHighWater)
        {
            verdict = "sidecarIdentityMismatch";
            if (proof.Account == observed.Account && proof.Instrument == observed.Instrument && proof.Epoch == observed.Epoch &&
                proof.Cursor == terminal.Cursor && proof.SourceTick == terminal.SourceTick && proof.EvaluationCutTick == observed.EvaluationCutTick)
            {
                // No caller-controlled reconciled flag is accepted. The typed continuity view supplies held units.
                var proposed = new Input(1, Symbol, proof.Caps, new Account(true, terminal.HeldUnits, proof.Attribution, proof.OrderVersions),
                    proof.Proposals);
                ValidateShape(proposed);
                (var opening, var reason) = Reconcile(proposed.Snapshot);
                verdict = reason ?? "activeOrderIdentityMismatch";
                if (opening is not null)
                {
                    var active = proof.OrderVersions.Where(o => o.Leaves > 0).OrderBy(o => o.Id,StringComparer.Ordinal)
                        .Select(o => new AccountContinuityRehearsal.PreflightWorking(o.Id,o.Side,o.Leaves));
                    if (active.SequenceEqual(terminal.WorkingOrders))
                    {
                        verdict = "historicalOrderIdentityMissing";
                        var recorded = proof.OrderVersions.ToDictionary(o => o.Id,StringComparer.Ordinal);
                        if (observed.HistoricalWorking.All(h => recorded.TryGetValue(h.Id,out var known) && known.Side == h.Side))
                        {
                            verified = opening;
                            verdict = "verifiedOpening";
                        }
                    }
                }
            }
        }

        return new(proof, observed, verified, verdict);
    }

    internal static void WritePreflight(string continuityPath, string exactCase, string sidecarPath, Stream output)
    {
        var (proof, observed, verified, verdict) = ReadVerifiedOpening(continuityPath, exactCase, sidecarPath);
        EvaluatedCohorts? allocation = null;
        if (verified is not null)
        {
            var (breaches, cohorts, end) = Allocate(verified, proof.Caps, proof.Proposals);
            allocation = new(proof.Caps, breaches, verified, cohorts, end);
            verdict = "counterfactualFixtureCohortsEvaluated";
        }
        var report = new
        {
            schemaVersion = 1, kind = "syntheticReservationPreflight", protocol = PreflightProtocol, syntheticOnly = true,
            caseId = exactCase, continuitySha256 = PreflightContinuitySha, sidecarSha256 = PreflightSidecarSha,
            ordersGenerated = false, actualAuthorityVerified = false, newEntriesAllowed = false, reservationsReleased = false,
            observed.EvaluationCutTick, observed.StreamHighWater, observed.RecoveryLock, observed.Current, observed.LastKnown,
            lastKnownIsHistorical = observed.RecoveryLock, verdict, allocation
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static string Digest(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
}
