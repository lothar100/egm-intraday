using System.Security.Cryptography;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

// One isolated budget rehearsal around real paper Apply; never installs an adaptive runtime policy.
internal static class SyntheticAdaptiveEnvelope
{
    private const string PolicyPin = "ffdc4f4ea819da52b6741c0f38483decf6ad5449f70a19adf521cf95a65090a0";
    private const string PaperPin = "1fff894cc1afa4b895eb6324cabc3bc725c50cd0f7fdf498ef43e9ead107189b";
    private const int Limit = 128 << 10;
    private const int QuoteAgeMs = 250;
    private static readonly DateTimeOffset Origin = new(2026, 1, 5, 14, 30, 0, TimeSpan.Zero);
    private sealed record Policy(int SchemaVersion, string Scope, string Instrument, string HardVersion,
        string Epoch, int HardCap, Permit[] Permits, Capture[] Captures);
    private sealed record Permit(string Id, string OriginalCaptureId, Material Expected, int ValidFromTick, int ExpiresBeforeTick);
    private sealed record Capture(string Id, int ObservedTick, string Source, string DeliveryClass, string? CapturedMaterialSha256);
    private sealed record Material(string Scope, string Instrument, string HardVersion, string Epoch,
        int ExpectedRevision, int FromBudget, int ToBudget, string Kind);
    private sealed record Submitted(int SchemaVersion, string PolicySha256, Request?[] Requests);
    private sealed record Request(string CaptureId, string RequestId, string ClaimedSource, string PermitId, Material Payload);
    private sealed record Scenario(int SchemaVersion, string Scope, string Instrument, JsonElement[] Quotes,
        History[] Histories, Proposal[] Proposals, string ManagementHistoryId);
    private sealed record History(string Id, JsonElement[] Actions);
    private sealed record Proposal(string Id, string HistoryId, int QuoteLine, int Units);
    private sealed record PolicyAction(string CaptureId, string? RequestId, int ObservedTick, string Outcome,
        int BeforeRevision, int AfterRevision, int BeforeBudget, int AfterBudget);
    private sealed record Budget(int Revision, int HistoricalBudget, int? CurrentBudget, string Status,
        string? UnresolvedRestrictionCaptureId);
    private sealed record Book(int HeldUnits, int ContingentBuyUnits, int PotentialUnits,
        string? WorkingOrderId, bool? WorkingOrderCancelPending, int? WorkingOrderLeaves);
    private sealed record NativeAction(string Id, string Type, long Line, QuoteResult QuoteResult, string Outcome,
        string? Reason, PaperUnitCapEvaluation? HardCapEvaluation, int? FilledUnits, Book After);
    private sealed record Result(string Id, string HistoryId, long QuoteLine, int ObserverTick, int RequestedUnits,
        int HardCap, Budget Budget, PolicyAction[] PolicyEvidence, Book Before, int ProjectedUnits,
        string Disposition, string? WrapperDenial, bool GuardedNativeApplyCalled, NativeAction? GuardedNativeResult,
        Book GuardedAfter, NativeAction IndependentHardCapOnlyControl);

    internal static void Write(string policyPath, string paperPath, string requestPath, Stream output)
    {
        var policyBytes = PaperScenario.ReadBounded(policyPath, "adaptiveFixturePolicyLimit", Limit);
        var scenarioBytes = PaperScenario.ReadBounded(paperPath, "adaptiveFixturePaperLimit", Limit);
        if (Digest(policyBytes) != PolicyPin || Digest(scenarioBytes) != PaperPin)
            throw new InvalidDataException("Expected separately pinned policy evidence and independent paper fixture.");
        var requestBytes = PaperScenario.ReadBounded(requestPath, "adaptiveFixtureReceiptLimit", Limit);
        var policy = JsonSerializer.Deserialize<Policy>(policyBytes, QuoteReplayReader.Json);
        var paper = JsonSerializer.Deserialize<Scenario>(scenarioBytes, QuoteReplayReader.Json);
        var supplied = JsonSerializer.Deserialize<Submitted>(requestBytes, QuoteReplayReader.Json);
        if (policy is not { SchemaVersion: 1, HardCap: 4, Scope: "PAPER-DEMO", Instrument: "DEMO",
                HardVersion: "immutable-paper-cap-v1", Epoch: "adaptive-proof-epoch", Captures.Length: >= 1 and <= 48,
                Permits.Length: >= 1 and <= 20 } ||
            paper is not { SchemaVersion: 1, Scope: "PAPER-DEMO", Instrument: "DEMO",
                Quotes.Length: >= 2 and <= 64, Histories.Length: >= 1 and <= 8, Proposals.Length: >= 1 and <= 32 } ||
            supplied is not { SchemaVersion: 1, PolicySha256: PolicyPin } ||
            supplied.Requests.Length != policy.Captures.Length)
            throw new InvalidDataException("Invalid bounded adaptive scope, cap or exact capture coverage.");
        var permits = ValidatePolicy(policy, supplied);
        var audits = new QuoteReplayReader(QuoteAgeMs).Read(paper.Quotes.Select(q => q.GetRawText())).ToArray();
        if (audits.Any(a => a.Quote.Instrument != policy.Instrument))
            throw new InvalidDataException("Unexpected paper quote scope.");
        var histories = new Dictionary<string, PaperAction[]>(StringComparer.Ordinal);
        foreach (var h in paper.Histories)
        {
            if (h is null || !Tag(h.Id) || h.Actions.Length is < 1 or > 16 ||
                !histories.TryAdd(h.Id, h.Actions.Select(PaperScenario.ParseAction).ToArray()))
                throw new InvalidDataException("Invalid native paper history.");
        }
        if (!histories.TryGetValue(paper.ManagementHistoryId, out var management))
            throw new InvalidDataException("Missing fixed native management trace.");

        var ids = new HashSet<string>(StringComparer.Ordinal);
        var cases = paper.Proposals.Select(p =>
        {
            if (p is null || !Tag(p.Id) || !ids.Add(p.Id) || !histories.TryGetValue(p.HistoryId, out var seed) ||
                p.QuoteLine <= seed[^1].Line || p.QuoteLine > audits.Length || p.Units is < 1 or > 8 ||
                seed.Any(a => a.OrderId == "adaptive-candidate" || a.Id == "adaptive-proposal"))
                throw new InvalidDataException("Invalid fixed new-entry scope or native anchor.");
            var audit = audits[p.QuoteLine - 1];
            int tick = Tick(audit);
            var (budget, evidence) = At(policy, supplied, permits, tick);
            var guarded = Start(policy.HardCap, seed, audits);
            var comparator = Start(policy.HardCap, seed, audits);
            Book before = guarded.Current;
            if (before != comparator.Current || !guarded.Trace.SequenceEqual(comparator.Trace))
                throw new InvalidDataException("Hard-only and guarded cases do not share exact native prefix state.");
            int projected = checked(before.PotentialUnits + p.Units);
            string? veto = budget.CurrentBudget is null ? "adaptiveEvidenceNotCurrent" :
                budget.CurrentBudget == 0 ? "approvedPause" :
                projected > budget.CurrentBudget ? "approvedSubBudgetExceeded" : null;
            var candidate = new PaperAction(p.QuoteLine, "submit", "adaptive-proposal", "adaptive-candidate", "buy", p.Units);
            var nativeComparator = comparator.Apply(candidate, audit);
            var guardedResult = veto is null ? guarded.Apply(candidate, audit) : null;
            return new Result(p.Id, p.HistoryId, p.QuoteLine, tick, p.Units, policy.HardCap, budget, evidence,
                before, projected, guardedResult is null ? "vetoedBeforeNativeApply" :
                guardedResult.Outcome == "accepted" ? "workingPaperBuy" : "nativeRejected",
                veto, guardedResult is not null, guardedResult, guarded.Current, nativeComparator);
        }).ToArray();

        var managementControl = Start(policy.HardCap, management, audits);
        var mg = new Lane(policy.HardCap);
        var trace = management.Select(a =>
        {
            var audit = audits[checked((int)a.Line - 1)];
            int tick = Tick(audit);
            if (a is { Type: "submit", Side: "buy" } && tick >= policy.Captures[0].ObservedTick)
                throw new InvalidDataException("A management trace cannot bypass the new-entry gate for a new buy.");
            var budget = At(policy, supplied, permits, tick).Budget;
            var applied = mg.Apply(a, audit); // Independently authored prior/lifecycle/reducing history is not a new proposal.
            return new { policyAtObservation = budget, native = applied };
        }).ToArray();
        if (!trace.Select(x => x.native).SequenceEqual(managementControl.Trace))
            throw new InvalidDataException("Adaptive evidence must not mutate independently authored management effects.");

        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticAdaptiveEnvelopeRehearsal", syntheticOnly = true,
            policySha256 = PolicyPin, paperSha256 = PaperPin,
            policy.HardVersion, policy.HardCap, policy.Scope, policy.Instrument,
            hardCeilingChanged = false, versionMigrationPerformed = false, actualAuthorizationVerified = false,
            runtimePolicyInstalled = false, externalActionsGenerated = false, implicitLiquidationGenerated = false,
            cases, management = new { nativeHistoryMatchesHardOnlyControl = true, trace }
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static Dictionary<string, Permit> ValidatePolicy(Policy p, Submitted submitted)
    {
        var permits = new Dictionary<string, Permit>(StringComparer.Ordinal);
        var originalSlots = new HashSet<string>(StringComparer.Ordinal);
        foreach (var x in p.Permits)
        {
            if (x is null || !Tag(x.Id) || !Tag(x.OriginalCaptureId) || !originalSlots.Add(x.OriginalCaptureId) || !Bound(x.Expected) || !SameScope(p, x.Expected) ||
                x.ValidFromTick < 0 || x.ExpiresBeforeTick <= x.ValidFromTick || x.ExpiresBeforeTick > 10000 ||
                x.Expected.FromBudget > p.HardCap || x.Expected.ToBudget > p.HardCap ||
                !permits.TryAdd(x.Id, x))
                throw new InvalidDataException("Invalid frozen transition permit.");
        }
        var captureIds = new HashSet<string>(StringComparer.Ordinal);
        int prior = -1;
        for (int n = 0; n < p.Captures.Length; n++)
        {
            var a = p.Captures[n];
            var b = submitted.Requests[n];
            if (a is null || !Tag(a.Id) || !captureIds.Add(a.Id) || a.ObservedTick <= prior ||
                a.ObservedTick is < 0 or > 10000 || a.Source is not ("pinnedPolicyObserver" or "untrustedAdvisory") ||
                a.DeliveryClass is not ("original" or "transportRetry") ||
                (a.Source == "pinnedPolicyObserver" ? !IsDigest(a.CapturedMaterialSha256) : a.CapturedMaterialSha256 is not null) ||
                (b is not null && (b.CaptureId != a.Id || !Tag(b.RequestId) ||
                    !Tag(b.ClaimedSource) || !Tag(b.PermitId) || !Bound(b.Payload))))
                throw new InvalidDataException("Malformed transition observation or changed trusted capture membership.");
            prior = a.ObservedTick;
        }
        if (permits.Values.Any(x => !p.Captures.Any(a => a.Id == x.OriginalCaptureId &&
                a.Source == "pinnedPolicyObserver" && a.DeliveryClass == "original")))
            throw new InvalidDataException("Permit is not scoped to an independently recorded original capture slot.");
        return permits;
    }

    private static (Budget Budget, PolicyAction[] Evidence) At(Policy p, Submitted submitted,
        Dictionary<string, Permit> permits, int at)
    {
        int budget = p.HardCap, revision = 0;
        int? establishedThrough = null;
        string? unresolvedRestriction = null;
        var requiredRestrictiveSlots = permits.Values.Where(x => x.Expected.Kind is "lower" or "pause")
            .Select(x => x.OriginalCaptureId).ToHashSet(StringComparer.Ordinal);
        var seen = new Dictionary<string, Request>(StringComparer.Ordinal);
        var usedPermits = new HashSet<string>(StringComparer.Ordinal);
        var evidence = new List<PolicyAction>();
        for (int n = 0; n < p.Captures.Length; n++)
        {
            var capture = p.Captures[n];
            if (capture.ObservedTick >= at) break;
            var r = submitted.Requests[n];
            int oldBudget = budget, oldRevision = revision;
            string outcome;
            if (r is null)
                outcome = "capturedMaterialMissing";
            else if (capture.Source != "pinnedPolicyObserver")
                outcome = "untrustedSourceDenied";
            else if (capture.CapturedMaterialSha256 != Digest(JsonSerializer.SerializeToUtf8Bytes(
                new { r.CaptureId, r.RequestId, r.PermitId, r.Payload }, QuoteReplayReader.Json)))
                outcome = "observedMaterialBindingDenied";
            else if (seen.TryGetValue(r.RequestId, out var old))
                outcome = old.PermitId == r.PermitId && old.Payload == r.Payload ? "requestReplayInert" : "changedRequestDenied";
            else if (capture.DeliveryClass == "transportRetry")
                outcome = "retryWithoutOriginalEvidenceDenied";
            else
            {
                var b = r.Payload;
                seen.Add(r.RequestId, r);
                if (!SameScope(p, b)) outcome = "scopeOrImmutableVersionDenied";
                else if (b.ToBudget > p.HardCap || b.Kind == "raiseCeiling") outcome = "hardCeilingChangeDenied";
                else if (!permits.TryGetValue(r.PermitId, out var permit) || permit.Expected != b)
                    outcome = "exactApprovalNotEstablished";
                else if (capture.ObservedTick < permit.ValidFromTick || capture.ObservedTick >= permit.ExpiresBeforeTick)
                    outcome = "approvalNotCurrentAtReceipt";
                else if (usedPermits.Contains(permit.Id)) outcome = "usedApprovalReplayDenied";
                else if (permit.OriginalCaptureId != capture.Id) outcome = "approvalNotBoundToThisOriginalObservation";
                else if (unresolvedRestriction is not null) outcome = "unresolvedRestrictionRequiresReconciliation";
                else if (establishedThrough is { } through && capture.ObservedTick >= through)
                    outcome = "priorBudgetEvidenceNotCurrent";
                else if (revision != b.ExpectedRevision || budget != b.FromBudget)
                    outcome = "budgetPreconditionMismatch";
                else if (!(b.Kind switch
                {
                    "lower" => b.ToBudget < budget && b.ToBudget > 0,
                    "pause" => budget > 0 && b.ToBudget == 0,
                    "restore" => budget == 0 && b.ToBudget > 0,
                    _ => false
                }))
                    outcome = "unsupportedBudgetTransition";
                else
                {
                    budget = b.ToBudget;
                    revision++;
                    establishedThrough = permit.ExpiresBeforeTick;
                    usedPermits.Add(permit.Id);
                    outcome = "predeclaredBudgetTransitionObserved";
                }
            }
            // The independent scope already attests an original restrictive observation.
            // Losing or failing its material cannot prove the old (more permissive) budget
            // still applies. Look-alikes and retries cannot manufacture this kind of evidence.
            if (requiredRestrictiveSlots.Contains(capture.Id) && outcome != "predeclaredBudgetTransitionObserved")
                unresolvedRestriction ??= capture.Id;
            evidence.Add(new(capture.Id, r?.RequestId, capture.ObservedTick, outcome, oldRevision, revision, oldBudget, budget));
        }
        // The policy/action cross-lane order is not inferred at equal tick.
        bool tied = p.Captures.Any(c => c.ObservedTick == at && c.Source == "pinnedPolicyObserver");
        bool expired = establishedThrough is { } end && at >= end;
        bool locked = unresolvedRestriction is not null;
        return (new(revision, budget, locked || tied || expired ? null : budget,
            locked ? "unresolvedTrustedRestriction" : tied ? "policyReceiptOrderUnproved" :
                expired ? "priorBudgetEvidenceExpired" : "knownFixtureSubBudget",
            unresolvedRestriction), evidence.ToArray());
    }

    private static Lane Start(int cap, PaperAction[] events, QuoteAudit[] tape)
    {
        var lane = new Lane(cap);
        long previous = 0;
        foreach (var a in events)
        {
            if (a.Line <= previous || a.Line > tape.Length || lane.Apply(a, tape[checked((int)a.Line - 1)]).Outcome != "accepted")
                throw new InvalidDataException("Authored native prefix or independent management action was not accepted.");
            previous = a.Line;
        }
        return lane;
    }

    private sealed class CaptureLedger() : PaperLedger(TextWriter.Null)
    {
        internal PaperOrder? Working;
        internal PaperFill? Fill;
        internal int? Index;
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            if (Index is not null) throw new InvalidDataException("Duplicate native callback.");
            Index = index;
            Working = workingOrder;
            Fill = fill;
        }
    }

    private sealed class Lane
    {
        private readonly CaptureLedger ledger = new();
        private readonly PaperOrderProcessor engine;
        internal Book Current { get; private set; } = new(0, 0, 0, null, null, null);
        internal List<NativeAction> Trace { get; } = [];
        internal Lane(int fixedCap) => engine = new(ledger, fixedCap);

        internal NativeAction Apply(PaperAction action, QuoteAudit quote)
        {
            ledger.Index = null;
            var native = engine.Apply(action, Trace.Count + 1, quote);
            if (ledger.Index != Trace.Count + 1 || native.Filled != (ledger.Fill is not null) ||
                native.ReservedBuyAfter != (ledger.Working is { Side: "buy" } b ? b.Outstanding : 0))
                throw new InvalidDataException("Native ledger state did not match its outcome.");
            var order = ledger.Working;
            Current = new(native.HeldAfter, native.ReservedBuyAfter, checked(native.HeldAfter + native.ReservedBuyAfter),
                order?.OrderId, order?.CancelPending, order?.Outstanding);
            var proof = new NativeAction(action.Id, action.Type, quote.Line, quote.Result, native.Outcome, native.Reason,
                native.UnitCap, ledger.Fill?.Units, Current);
            Trace.Add(proof);
            return proof;
        }
    }

    private static int Tick(QuoteAudit a)
    {
        long tick = (a.Quote.ReceivedAtUtc - Origin).Ticks;
        if (tick is < 0 or > 10000) throw new InvalidDataException("Native quote outside shared fixture observer clock.");
        return (int)tick;
    }
    private static bool SameScope(Policy p, Material b) =>
        b.Scope == p.Scope && b.Instrument == p.Instrument && b.Epoch == p.Epoch && b.HardVersion == p.HardVersion;
    private static bool Bound(Material? b) => b is not null && Tag(b.Scope) && Tag(b.Instrument) && Tag(b.HardVersion) &&
        Tag(b.Epoch) && Tag(b.Kind) && b.ExpectedRevision is >= 0 and <= 100 && b.FromBudget is >= 0 and <= 100 &&
        b.ToBudget is >= 0 and <= 100;
    private static bool Tag(string? value) => value is { Length: >= 1 and <= 48 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');
    private static bool IsDigest(string? value) => value is { Length: 64 } &&
        value.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f');
    private static string Digest(byte[] raw) => Convert.ToHexStringLower(SHA256.HashData(raw));
}
