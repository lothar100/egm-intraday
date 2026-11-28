using System.Globalization;
using System.Numerics;
using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Reconcile declared synthetic accounting components against independent assertions.
internal static class AccountEquityRehearsal
{
    private const string Basis = "synthetic-flat-opening-cents-v1";
    private const string Currency = "SYN";
    private const int MaxEvents = 128;
    private const int MaxClaims = 256;
    private const int MaxDigits = 32;
    private const int MaxInputBytes = 64 << 10;

    private sealed record Input(int SchemaVersion, string Currency, string Basis, string OpeningEquityCents,
        EquityEvent[] Events, Claim[] Checkpoints);
    private sealed record EquityEvent(int Sequence, string Id, string Kind, string? AmountCents, string? UnrealizedAfterCents);
    private sealed record Claim(string Id, int AfterSequence, string Basis, string ObservedEquityCents);
    private sealed record Components(BigInteger Deposits = default, BigInteger Withdrawals = default,
        BigInteger RealizedNet = default, BigInteger Unrealized = default,
        BigInteger Income = default, BigInteger Charges = default)
    {
        public BigInteger NetExternalFlow => Deposits - Withdrawals;
        public BigInteger EquityWithoutExternalFlow(BigInteger opening) => opening + RealizedNet + Unrealized + Income - Charges;
    }
    private sealed record Totals(string DepositsCents, string WithdrawalsCents, string NetExternalFlowCents,
        string RealizedNetTradingCents, string UnrealizedMarkCents, string OtherIncomeCents, string AccountChargesCents,
        string ProjectedEquityCents, string ProjectedEquityLessNetExternalFlowCents);
    private sealed record Prefix(int AfterSequence, EquityEvent? AppliedEvent, Totals Calculated, Claim[] Claims,
        string CheckpointStatus, string? ObservedEquityCents, string? ObservedMinusProjectedCents, bool VerifiedThroughPrefix);
    private sealed record ValidatedEvent(EquityEvent Raw, BigInteger? Amount, BigInteger? UnrealizedAfter);

    internal static void Write(string path, Stream output)
    {
        var raw = PaperScenario.ReadBounded(path, "accountEquityByteLimit", MaxInputBytes);
        var input = JsonSerializer.Deserialize<Input>(raw, QuoteReplayReader.Json)
            ?? throw new InvalidDataException("Expected synthetic account equity input.");
        var (initial, events, checkpointRows) = Validate(input);

        var state = new Components();
        var results = new List<Prefix>(events.Length + 1);
        int? firstGap = null, firstMismatch = null;
        for (int n = 0; n <= events.Length; n++)
        {
            var e = n == 0 ? null : events[n - 1];
            if (e is not null) state = Apply(state, e);
            var claims = checkpointRows.TryGetValue(n, out var group) ? group : [];
            BigInteger? observed = claims.Length > 0 && claims.All(c => c.ObservedEquityCents == claims[0].ObservedEquityCents)
                ? Cents(claims[0].ObservedEquityCents) : null;
            BigInteger withoutFlow = state.EquityWithoutExternalFlow(initial);
            BigInteger projected = withoutFlow + state.NetExternalFlow;
            BigInteger? residual = observed - projected;
            string current = claims.Length == 0 ? "missing" : observed is null ? "conflicting"
                : residual == BigInteger.Zero ? "matched" : "mismatch";
            if (current is "missing" or "conflicting") firstGap ??= n;
            if (current == "mismatch") firstMismatch ??= n;
            var totals = new Totals(Text(state.Deposits), Text(state.Withdrawals), Text(state.NetExternalFlow),
                Text(state.RealizedNet), Text(state.Unrealized), Text(state.Income), Text(state.Charges),
                Text(projected), Text(withoutFlow));
            results.Add(new(n, e?.Raw, totals, claims, current,
                observed is { } value ? Text(value) : null, residual is { } diff ? Text(diff) : null,
                firstGap is null && firstMismatch is null));
        }

        var report = new
        {
            schemaVersion = 1, kind = "syntheticAccountEquityReconciliation", syntheticOnly = true,
            currency = Currency, basis = Basis, fixtureSha256 = Convert.ToHexStringLower(SHA256.HashData(raw)),
            openingEquityCents = Text(initial), status = results[^1].VerifiedThroughPrefix ? "matchedAllPrefixes" : "unreconciled",
            firstMissingOrConflictingSequence = firstGap, firstMismatchSequence = firstMismatch, prefixes = results
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static (BigInteger Opening, ValidatedEvent[] Events, Dictionary<int, Claim[]> Claims) Validate(Input input)
    {
        if (input.SchemaVersion != 1 || input.Currency != Currency || input.Basis != Basis
            || input.Events.Length > MaxEvents || input.Checkpoints.Length > MaxClaims)
            throw new InvalidDataException("Expected the bounded synthetic account equity contract.");
        BigInteger opening = Cents(input.OpeningEquityCents);
        if (opening < 0) throw new InvalidDataException("The unmarked opening equity cannot be negative.");

        var ids = new HashSet<string>(StringComparer.Ordinal);
        var events = new ValidatedEvent[input.Events.Length];
        for (int i = 0; i < events.Length; i++)
        {
            var e = input.Events[i];
            if (e is null || e.Sequence != i + 1 || !AddId(ids, e.Id))
                throw new InvalidDataException("Expected unique event IDs and contiguous sequence from 1.");
            BigInteger? amount = e.AmountCents is null ? null : Cents(e.AmountCents);
            BigInteger? uAfter = e.UnrealizedAfterCents is null ? null : Cents(e.UnrealizedAfterCents);
            bool typed = e.Kind switch
            {
                "tradePnl" => amount.HasValue && uAfter.HasValue,
                "mark" => !amount.HasValue && uAfter.HasValue,
                "deposit" or "withdrawal" or "otherIncome" or "accountCharge" => amount > 0 && !uAfter.HasValue,
                _ => false
            };
            if (!typed) throw new InvalidDataException($"Event {e.Sequence}: invalid typed accounting components.");
            events[i] = new(e, amount, uAfter);
        }

        ids.Clear();
        foreach (var c in input.Checkpoints)
        {
            if (c is null || !AddId(ids, c.Id) || c.AfterSequence < 0 || c.AfterSequence > events.Length || c.Basis != Basis)
                throw new InvalidDataException("Invalid checkpoint ID, prefix or basis.");
            _ = Cents(c.ObservedEquityCents);
        }
        var claims = input.Checkpoints.GroupBy(c => c.AfterSequence)
            .ToDictionary(g => g.Key, g => g.OrderBy(c => c.Id, StringComparer.Ordinal).ToArray());
        return (opening, events, claims);
    }

    // tradePnl is atomic: book only the signed already-net realized delta, replace the mark level.
    private static Components Apply(Components a, ValidatedEvent e) => e.Raw.Kind switch
    {
        "tradePnl" => a with { RealizedNet = a.RealizedNet + e.Amount!.Value, Unrealized = e.UnrealizedAfter!.Value },
        "mark" => a with { Unrealized = e.UnrealizedAfter!.Value },
        "deposit" => a with { Deposits = a.Deposits + e.Amount!.Value },
        "withdrawal" => a with { Withdrawals = a.Withdrawals + e.Amount!.Value },
        "otherIncome" => a with { Income = a.Income + e.Amount!.Value },
        "accountCharge" => a with { Charges = a.Charges + e.Amount!.Value },
        _ => throw new InvalidDataException("Unknown accounting component.")
    };

    private static BigInteger Cents(string value)
    {
        var digits = value.AsSpan();
        bool negative = !digits.IsEmpty && digits[0] == '-';
        if (negative) digits = digits[1..];
        if (digits.Length is < 1 or > MaxDigits || (digits[0] == '0' && (digits.Length > 1 || negative)) ||
            !BigInteger.TryParse(digits, NumberStyles.None, CultureInfo.InvariantCulture, out var number))
            throw new InvalidDataException("Expected a canonical signed integer cents string (at most 32 digits).");
        foreach (char c in digits)
            if (!char.IsAsciiDigit(c)) throw new InvalidDataException("Expected ASCII cents digits.");
        return negative ? -number : number;
    }

    private static string Text(BigInteger amount) => amount.ToString(CultureInfo.InvariantCulture);

    private static bool AddId(HashSet<string> ids, string value) => value.Length is >= 1 and <= 32 &&
        char.IsAsciiLetter(value[0]) && value.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_') && ids.Add(value);
}
