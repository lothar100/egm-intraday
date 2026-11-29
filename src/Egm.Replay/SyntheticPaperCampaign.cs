using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.Snapshot;
using NativeSession = Egm.Replay.SyntheticPaperCostBasis.NativeSession;

namespace Egm.Replay;

internal sealed class SyntheticPaperCampaignRefusal(string message) : IOException(message);

// Finite retrospective projection over separate runs from flat. Offers no
// simulated account money movement, carry, valuation, or authority.
internal static class SyntheticPaperCampaign
{
    private const string Units = "fictionalQuoteUnits";
    private const int MaxDays = 8;
    private const int MaxPerDayFlows = 16;
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 10 };
    private sealed record ChildPins(string PlanSha256, string QuoteSha256, string ScenarioSha256, string LedgerSha256);
    private sealed record ChildPaths(string Plan, string Quotes, string Scenario, string Ledger);
    private sealed record Day(string SessionId, string DateUtc, ChildPaths LocalFiles, ChildPins Pins);
    private sealed record Plan(int SchemaVersion, string Kind, string CampaignId, string Units, string OpeningBookedCash,
        string FlowTapeSha256, string CheckpointTapeSha256, string ChildPinsSha256, Day[] Days);
    private sealed record ChildBinding(string SessionId, string DateUtc, ChildPins Pins);
    private sealed record Registry(int SchemaVersion, string Kind, string CampaignId, ChildBinding[] Sessions);
    private sealed record Flow(string FlowId, string Kind, string Amount);
    private sealed record DayFlows(string SessionId, string DateUtc, Flow[] Events);
    private sealed record FlowTape(int SchemaVersion, string Kind, string CampaignId, string Units, DayFlows[] Days);
    private sealed record Observation(string ObservationId, int AfterSessionCount, string? SessionId, string BookedCash);
    private sealed record Checkpoints(int SchemaVersion, string Kind, string CampaignId, string Units, Observation[] Observations);
    private sealed record CapturedObservation(string Id, BigInteger BookedCash);
    private sealed record ObservedResult(string Status, string? Id, string? ObservedBookedCash, string? ObservedMinusProjected);
    private sealed record Funding(string Deposits, string Withdrawals, string NetContributions);
    private sealed record SessionResult(ChildPins Pins, string FeePerFilledUnitEachSide, int AcceptedFills,
        string StandaloneRealizedNet, string StandaloneNetCashMovement, string UnmarkedAcquisitionBasis, string FeesPaid,
        int HeldUnits, PaperOrder? WorkingOrder, string? StandaloneFullSessionNet);
    private sealed record Prefix(int AfterSessionCount, string? SessionId, string? DateUtc, SessionResult? NativeSession,
        Flow[] BeforeSessionFlows, Funding CumulativeFunding, string? CompleteNativeNet, string? ProjectedBookedCash,
        ObservedResult Checkpoint, bool VerifiedThroughPrefix);

    internal static void Write(string planPath, string planPin, string flowPath, string flowPin,
        string checkpointPath, string checkpointPin, string registryPath, string registryPin, string sessionRoot, Stream output)
    {
        if (new[] { planPin, flowPin, checkpointPin, registryPin }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
            throw Refuse("expected separate retained lowercase pins for the plan, flows, checks and child inventory");

        var plan = Load<Plan>(planPath, planPin, "campaign plan", 24 << 10);
        if (plan is not { SchemaVersion: 1, Kind: "syntheticPaperCampaignPlan", Units: Units, Days.Length: >= 2 and <= MaxDays }
            || !Tag(plan.CampaignId) || plan.FlowTapeSha256 != flowPin || plan.CheckpointTapeSha256 != checkpointPin ||
            plan.ChildPinsSha256 != registryPin)
            throw Refuse("invalid exact campaign scope, declared inventory or pinned bindings");
        var opening = Money(plan.OpeningBookedCash);
        if (opening < 0)
            throw Refuse("opening fixture book cash must be nonnegative");

        var flows = Load<FlowTape>(flowPath, flowPin, "campaign flow tape", 32 << 10);
        var checkpoints = Load<Checkpoints>(checkpointPath, checkpointPin, "campaign checkpoint tape", 12 << 10);
        var registry = Load<Registry>(registryPath, registryPin, "campaign child inventory", 16 << 10);
        if (flows is not { SchemaVersion: 1, Kind: "syntheticCampaignExternalFlows", Units: Units } ||
            checkpoints is not { SchemaVersion: 1, Kind: "syntheticCampaignBookObservations", Units: Units } ||
            registry is not { SchemaVersion: 1, Kind: "syntheticCampaignChildPins" } ||
            new[] { flows.CampaignId, checkpoints.CampaignId, registry.CampaignId }.Any(id => id != plan.CampaignId) ||
            flows.Days.Length != plan.Days.Length || registry.Sessions.Length != plan.Days.Length ||
            checkpoints.Observations.Length > plan.Days.Length + 1)
            throw Refuse("expected exact campaign-scoped external flows, observations and independent child pins");

        ValidateDays(plan.Days, registry.Sessions);
        var dayFunding = ValidateFlows(plan.Days, flows.Days);
        var observations = ValidateObservations(plan.Days, checkpoints.Observations);
        if (string.IsNullOrWhiteSpace(sessionRoot) || sessionRoot.Split('/').Contains(".."))
            throw Refuse("expected the trusted child root without parent traversal");
        string root = Path.GetFullPath(sessionRoot);

        // Never trust serialized P&L or an earlier projection. Verify every
        // child through the exact native ledger/typed economics path before
        // any output, even after an unresolved child invalidates carry.
        var sessions = new NativeSession[plan.Days.Length];
        for (int i = 0; i < plan.Days.Length; i++)
        {
            var d = plan.Days[i];
            var pins = registry.Sessions[i].Pins;
            var f = d.LocalFiles;
            var result = SyntheticPaperCostBasis.VerifyForCampaign(
                Path.Combine(root, f.Plan), pins.PlanSha256, Path.Combine(root, f.Quotes), pins.QuoteSha256,
                Path.Combine(root, f.Scenario), pins.ScenarioSha256, Path.Combine(root, f.Ledger), pins.LedgerSha256);
            if (result.FixtureDateUtc != d.DateUtc)
                throw Refuse("native child date does not match the declared campaign day");
            sessions[i] = result;
        }

        var rows = new List<Prefix>();
        BigInteger? cumulativeNative = BigInteger.Zero;
        BigInteger deposits = 0, withdrawals = 0;
        int? firstMissing = null, firstMismatch = null, firstExposure = null;
        for (int i = 0; i <= sessions.Length; i++)
        {
            var native = i == 0 ? null : sessions[i - 1];
            var day = i == 0 ? null : plan.Days[i - 1];
            var external = i == 0 ? [] : flows.Days[i - 1].Events;
            SessionResult? standalone = null;
            if (native is not null)
            {
                var funding = dayFunding[i - 1];
                deposits += funding.Deposits;
                withdrawals += funding.Withdrawals;
                bool unresolved = native.HeldUnits != 0 || native.WorkingOrder is not null;
                if (unresolved)
                {
                    firstExposure ??= i;
                    cumulativeNative = null;
                }
                else
                {
                    // Independent same-unit cash identity must hold for each
                    // flat/native resolved child. Nullable accumulation is sticky.
                    if (native.RealizedNet != native.NetCashMovement || native.UnmarkedBasis != BigInteger.Zero)
                        throw Refuse("a resolved native child did not reconcile trading cash");
                    cumulativeNative += native.NetCashMovement;
                }
                standalone = new(day!.Pins, native.FeePerUnitEachSide, native.FillCount, Text(native.RealizedNet),
                    Text(native.NetCashMovement), Text(native.UnmarkedBasis), Text(native.FeesPaid), native.HeldUnits,
                    native.WorkingOrder, unresolved ? null : Text(native.RealizedNet));
            }

            BigInteger? projection = opening + deposits - withdrawals + cumulativeNative;
            if (!observations.TryGetValue(i, out var seen))
                firstMissing ??= i;
            BigInteger? difference = seen is null ? null : seen.BookedCash - projection;
            if (difference is not null && difference != BigInteger.Zero)
                firstMismatch ??= i;
            string status = seen is null ? "missing" : difference is null ? "notComputable"
                : difference == BigInteger.Zero ? "matched" : "mismatch";
            rows.Add(new(i, day?.SessionId, day?.DateUtc, standalone, external,
                new(Text(deposits), Text(withdrawals), Text(deposits - withdrawals)), TextOrNull(cumulativeNative),
                TextOrNull(projection), new(status, seen?.Id, seen is null ? null : Text(seen.BookedCash), TextOrNull(difference)),
                firstMissing is null && firstMismatch is null && firstExposure is null));
        }

        var report = new
        {
            schemaVersion = 1, kind = "syntheticPaperCampaignCashReconciliation",
            plan.CampaignId, plan.Units, instrument = "DEMO", currencyAssigned = false,
            basis = "independentFlatRunsBeforeSessionFlows", openingBookedCash = Text(opening),
            provenance = new { PlanSha256 = planPin, FlowTapeSha256 = flowPin, CheckpointTapeSha256 = checkpointPin,
                ChildPinsSha256 = registryPin },
            rows, firstMissingCheckpointAfterSessionCount = firstMissing, firstMismatchAfterSessionCount = firstMismatch,
            firstUnresolvedExposureAfterSessionCount = firstExposure, verifiedCompleteProjection = rows[^1].VerifiedThroughPrefix,
            syntheticOnly = true, holdingsCarried = false, intradaySolvencyTested = false,
            accountEquityCalculated = false, returnCalculated = false, reservesCalculated = false, transfersPerformed = false,
            tradingAuthority = false
        };
        var bytes = JsonSerializer.SerializeToUtf8Bytes(report, Json);
        if (bytes.Length >= (256 << 10))
            throw Refuse("campaign report exceeds its fixed output byte budget");
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static void ValidateDays(Day[] days, ChildBinding[] expected)
    {
        var ids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var paths = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var digests = new HashSet<string>(StringComparer.Ordinal);
        DateOnly? prior = null;
        for (int i = 0; i < days.Length; i++)
        {
            if (days[i] is not { LocalFiles: { } files, Pins: { } pins } day || !Tag(day.SessionId) ||
                !ids.Add(day.SessionId) ||
                !DateOnly.TryParseExact(day.DateUtc, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date)
                || prior is { } earlier && date <= earlier ||
                expected[i] != new ChildBinding(day.SessionId, day.DateUtc, pins))
                throw Refuse("campaign days must be distinct chronological dates matching independent child bindings");
            prior = date;
            foreach (var path in new[] { files.Plan, files.Quotes, files.Scenario, files.Ledger })
                if (!SafeRelative(path) || !paths.Add(path))
                    throw Refuse("expected distinct safe relative files below the trusted child root");
            foreach (var pin in new[] { pins.PlanSha256, pins.QuoteSha256, pins.ScenarioSha256, pins.LedgerSha256 })
                if (!PinnedSyntheticInput.IsPin(pin) || !digests.Add(pin))
                    throw Refuse("expected distinct retained exact hashes per child file and role");
        }
    }

    private static (BigInteger Deposits, BigInteger Withdrawals)[] ValidateFlows(Day[] days, DayFlows[] flows)
    {
        var totals = new (BigInteger Deposits, BigInteger Withdrawals)[days.Length];
        var ids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        for (int i = 0; i < days.Length; i++)
        {
            if (flows[i] is not { Events.Length: <= MaxPerDayFlows } group ||
                days[i].SessionId != group.SessionId || days[i].DateUtc != group.DateUtc)
                throw Refuse("expected one explicit ordered before-session flow group per declared day");
            foreach (var flow in group.Events)
            {
                if (flow is null || !Tag(flow.FlowId) || !ids.Add(flow.FlowId) || flow.Kind is not ("deposit" or "withdrawal"))
                    throw Refuse("invalid, duplicate or unclassified fixture contribution flow");
                var amount = Money(flow.Amount);
                if (amount <= 0)
                    throw Refuse("expected a positive external amount, signed only by its declared kind");
                if (flow.Kind == "deposit") totals[i].Deposits += amount; else totals[i].Withdrawals += amount;
            }
        }
        return totals;
    }

    private static Dictionary<int, CapturedObservation> ValidateObservations(Day[] days, Observation[] checks)
    {
        var map = new Dictionary<int, CapturedObservation>();
        var ids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        int previous = -1;
        foreach (var c in checks)
        {
            if (c is null || !Tag(c.ObservationId) || !ids.Add(c.ObservationId) ||
                c.AfterSessionCount <= previous || c.AfterSessionCount > days.Length ||
                c.SessionId != (c.AfterSessionCount == 0 ? null : days[c.AfterSessionCount - 1].SessionId))
                throw Refuse("checkpoint observation is duplicate, foreign, unordered or outside the campaign cuts");
            previous = c.AfterSessionCount;
            map.Add(previous, new(c.ObservationId, Money(c.BookedCash)));
        }
        return map;
    }

    private static bool Tag(string? token) => token is { Length: >= 1 and <= 48 } &&
        token[0] is >= 'a' and <= 'z' && token.All(c => c is >= 'a' and <= 'z' or >= '0' and <= '9' or '-');

    private static bool SafeRelative(string? path) => path is { Length: >= 1 and <= 192 } &&
        path.Split('/').All(part => part.Length is >= 1 and <= 64 && char.IsAsciiLetterOrDigit(part[0]) &&
            part.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-' or '.'));

    private static T? Load<T>(string path, string pin, string kind, int ceiling) =>
        JsonSerializer.Deserialize<T>(PinnedSyntheticInput.Read(path, ceiling, pin, kind), Json);

    private static BigInteger Money(string raw) => SyntheticPaperCostBasis.ReadExactFixtureMoney(raw);
    private static string Text(BigInteger amount) => PaperMoney.Format(amount);
    private static string? TextOrNull(BigInteger? amount) => amount is { } value ? Text(value) : null;
    private static SyntheticPaperCampaignRefusal Refuse(string reason) => new(reason);
}
