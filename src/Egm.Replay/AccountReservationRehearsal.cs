using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Synthetic reservation authority only. No order/fill processor, prices or external account semantics.
internal static partial class AccountReservationRehearsal
{
    private const string Symbol = "DEMO";
    private const int MaxRows = 128;
    private const int MaxInputBytes = 64 << 10;

    private sealed record Input(int SchemaVersion, string Instrument, Caps Caps, Account? Snapshot, Proposal[] Proposals);
    private sealed record Caps(long MaxProjectedLongUnits, long MaxGrossLeavesUnits);
    private sealed record Account(bool Reconciled, int? HeldUnits, Attribution[]? Attribution, OrderVersion[]? OrderVersions);
    private sealed record Attribution(string Owner, int Units);
    private sealed record OrderVersion(string Id, string Owner, string Side, string State, string? Replaces,
        int Requested, int Filled, int Canceled, int Leaves);
    private sealed record Proposal(string Id, string Strategy, long DecisionTick, string Bias, int Units);
    private sealed record Exposure(long HeldUnits, long BuyLeavesUnits, long SellLeavesUnits, long NewReservedBuyUnits)
    {
        public long ProjectedLongUnits => checked(HeldUnits + BuyLeavesUnits + NewReservedBuyUnits);
        public long GrossLeavesUnits => checked(BuyLeavesUnits + SellLeavesUnits + NewReservedBuyUnits);
    }
    private sealed record Cohort(long DecisionTick, Proposal[] Proposals, string Decision, string[] BlockingCaps,
        long NewlyReservedBuyUnits, Exposure? Before, Exposure? After);

    internal static void Write(string path, Stream output)
    {
        var raw = PaperScenario.ReadBounded(path, "accountReservationByteLimit", MaxInputBytes);
        var input = JsonSerializer.Deserialize<Input>(raw, QuoteReplayReader.Json)
            ?? throw new InvalidDataException("Expected account reservation input.");
        ValidateShape(input);

        var (opening, unknownReason) = Reconcile(input.Snapshot);
        var (preExistingBreaches, groups, state) = Allocate(opening, input.Caps, input.Proposals);
        var report = new
        {
            schemaVersion = 1, kind = "syntheticAccountReservation", syntheticOnly = true, instrument = Symbol,
            policy = "long-only-unit-reservations-v1", fixtureSha256 = Convert.ToHexStringLower(SHA256.HashData(raw)),
            status = opening is null ? "accountStateUnknown" : preExistingBreaches.Length > 0 ? "existingCapBreach" : "reconciledFixture",
            unknownReason, preExistingBreaches, input.Caps, opening, cohorts = groups, terminal = state
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static (string[] ExistingBreaches, List<Cohort> Cohorts, Exposure? Terminal)
        Allocate(Exposure? opening, Caps caps, Proposal[] proposals)
    {
        Exposure? state = opening;
        var preExistingBreaches = opening is null ? [] : Breaches(opening, caps);
        var groups = new List<Cohort>();
        foreach (var group in proposals.GroupBy(p => p.DecisionTick))
        {
            var rows = group.OrderBy(p => p.Id, StringComparer.Ordinal).ToArray();
            var before = state;
            long reserve = 0;
            string[] blocked = [];
            string decision;
            if (before is null) decision = "accountStateUnknown";
            else if (preExistingBreaches.Length != 0)
            {
                decision = "existingCapBreach";
                blocked = preExistingBreaches;
            }
            else if (rows.Any(p => p.Bias == "short"))
                decision = rows.Any(p => p.Bias == "long") ? "conflictNoEntry" : "shortUnsupported";
            else
            {
                var requested = rows.Sum(p => (long)p.Units);
                var candidate = before with { NewReservedBuyUnits = checked(before.NewReservedBuyUnits + requested) };
                blocked = Breaches(candidate, caps);
                if (blocked.Length == 0)
                {
                    state = candidate;
                    reserve = requested;
                    decision = "reserved";
                }
                else decision = "limitBlocked";
            }
            groups.Add(new(group.Key, rows, decision, blocked, reserve, before, state));
        }

        return (preExistingBreaches, groups, state);
    }

    private static void ValidateShape(Input input)
    {
        if (input.SchemaVersion != 1 || input.Instrument != Symbol || input.Caps is not { MaxProjectedLongUnits: >= 0, MaxGrossLeavesUnits: >= 0 }
            || input.Proposals.Length > MaxRows)
            throw new InvalidDataException("Expected the bounded DEMO reservation contract.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        long previousTick = -1;
        foreach (var p in input.Proposals)
        {
            if (p is null || !Identifier(p.Id) || !Identifier(p.Strategy) || p.Strategy == "manual"
                || !ids.Add(p.Id) || p.DecisionTick < 0 || p.DecisionTick < previousTick
                || p.Bias is not ("long" or "short") || p.Units <= 0)
                throw new InvalidDataException("Invalid proposal or regressing decision ticks.");
            previousTick = p.DecisionTick;
        }

        if (input.Snapshot is { } account) ValidateAccountShape(account);
    }

    private static void ValidateAccountShape(Account account)
    {
        if (account.HeldUnits < 0 || account.Attribution is { Length: > MaxRows } || account.OrderVersions is { Length: > MaxRows })
            throw new InvalidDataException("Invalid account evidence bounds.");
        if (account.Attribution?.Any(a => a is null || !Identifier(a.Owner) || a.Units < 0) == true ||
            account.OrderVersions?.Any(o => o is null || !Identifier(o.Id) || !Identifier(o.Owner) ||
                (o.Replaces is not null && !Identifier(o.Replaces)) || o.Side is not ("buy" or "sell") ||
                o.State is not ("open" or "partial" or "cancelPending" or "replacePending" or "submitUnknown"
                    or "filled" or "canceled" or "rejected" or "expired") ||
                o.Requested <= 0 || o.Filled < 0 || o.Canceled < 0 || o.Leaves < 0) == true)
            throw new InvalidDataException("Invalid attribution or order-version evidence syntax.");
    }

    private static (Exposure?, string?) Reconcile(Account? account)
    {
        if (account is not { Reconciled: true, HeldUnits: { } held, Attribution: { } attribution, OrderVersions: { } orders })
            return (null, "missingOrUnreconciledSnapshot");
        var owners = new HashSet<string>(StringComparer.Ordinal);
        if (!attribution.All(a => owners.Add(a.Owner)) || attribution.Sum(a => (long)a.Units) != held)
            return (null, "attributionMismatch");
        var versions = new Dictionary<string, OrderVersion>(StringComparer.Ordinal);
        foreach (var o in orders)
        {
            if (!versions.TryAdd(o.Id, o)) return (null, "duplicateOrderVersion");
            if (!owners.Contains(o.Owner)) return (null, "unknownOrderOwner");
            if (o.Requested != (long)o.Filled + o.Canceled + o.Leaves || !LifecycleConsistent(o))
                return (null, "orderQuantityOrStateMismatch");
        }

        // "replaces" links refer to versions in the same snapshot, never a synthetic netted order.
        // The old and replacement can both have executable leaves; neither is discarded here.
        var replaced = new HashSet<string>(StringComparer.Ordinal);
        foreach (var o in orders)
        {
            if (o.Replaces is not { } parent) continue;
            if (!versions.TryGetValue(parent, out var previous) || !replaced.Add(parent)
                || previous.Owner != o.Owner || previous.Side != o.Side ||
                previous.State is not ("replacePending" or "cancelPending" or "canceled" or "filled" or "expired"))
                return (null, "replacementLineageMismatch");
            // At most MaxRows verified versions; a chain longer than its table necessarily cycles.
            var cursor = o;
            for (int depth = 0; cursor.Replaces is { } id; depth++)
            {
                if (depth >= orders.Length || !versions.TryGetValue(id, out var ancestor))
                    return (null, "replacementLineageMismatch");
                cursor = ancestor;
            }
        }

        long buys = orders.Where(o => o.Side == "buy").Sum(o => (long)o.Leaves);
        long sells = orders.Where(o => o.Side == "sell").Sum(o => (long)o.Leaves);
        if (sells > held) return (null, "sellLeavesExceedHeld");
        return (new(held, buys, sells, 0), null);
    }

    private static bool LifecycleConsistent(OrderVersion o) => o.State switch
    {
        "open" or "submitUnknown" => o.Leaves > 0 && o.Filled == 0 && o.Canceled == 0,
        "partial" => o.Leaves > 0 && o.Filled > 0 && o.Canceled == 0,
        "cancelPending" or "replacePending" => o.Leaves > 0 && o.Canceled == 0,
        "filled" => o.Leaves == 0 && o.Filled == o.Requested,
        "rejected" => o.Leaves == 0 && o.Filled == 0 && o.Canceled == o.Requested,
        "canceled" or "expired" => o.Leaves == 0 && o.Canceled > 0,
        _ => false
    };

    private static string[] Breaches(Exposure e, Caps caps)
    {
        var reasons = new List<string>(2);
        if (e.ProjectedLongUnits > caps.MaxProjectedLongUnits) reasons.Add("projectedLongUnits");
        if (e.GrossLeavesUnits > caps.MaxGrossLeavesUnits) reasons.Add("grossLeavesUnits");
        return reasons.ToArray();
    }

    private static bool Identifier(string value) => value.Length is >= 1 and <= 32 &&
        char.IsAsciiLetter(value[0]) && value.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-');
}
