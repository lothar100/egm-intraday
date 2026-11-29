using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.Replay;

internal static partial class PaperReconciliationGate
{
    private const string SizingPolicySha = "06798f686f917f7d04114878e231435cb0939bbead619d26daeffd65eb777b3f";
    private const string PowerSha = "53c915d7b91727170c595e90908f9cbb992e9c36bdfe847890c5230ec0c7a684";
    private const string ParticipationSha = "8273de8c7646c8c9b8ba17d705ac0809c4ac57a81c75de6d31cfd1ecf4ac0717";
    private static readonly string[] Roles = [ "quotes", "scenario", "cap", "observations", "policy", "buying-power", "participation" ];
    private static readonly string[] SizingPins = [ QuoteSha, ScenarioSha, PolicySha, ObservationsSha, SizingPolicySha, PowerSha, ParticipationSha ];
    private static readonly int[] Limits = [ 16384, 4096, 4096, 8192, 16384, 16384, 16384 ];
    private sealed record Document<T>(int SchemaVersion, string Role, string Origin, int UnitTickNanoseconds, string PolicyVersion, T[] Rows);
    private record Sample(string Id, string Account, string Instrument, string Epoch, string Currency, int SourceTick, int ReceivedTick);
    private sealed record PolicyRow(string Id, string Account, string Instrument, string Epoch, string Currency, int SourceTick, int ReceivedTick,
        string? RiskCents, string? NotionalCents, string? StopCents, string? StressCents, int Lot, int Minimum, string Early)
        : Sample(Id, Account, Instrument, Epoch, Currency, SourceTick, ReceivedTick);
    private sealed record Amount(string Id, string Account, string Instrument, string Epoch, string Currency, int SourceTick, int ReceivedTick, string? Value)
        : Sample(Id, Account, Instrument, Epoch, Currency, SourceTick, ReceivedTick);
    private sealed record SizingRow(PolicyRow Policy, Amount Power, Amount Participation);
    private sealed record BoundTerm(string Name, string Numerator, string Denominator);
    private sealed record SizedDecision(string Status, string? AskCents = null, BoundTerm[]? Bounds = null, string[]? Binders = null,
        string? RoundedUnits = null, int? Units = null);
    internal static void Size(string[] paths, Stream output)
    {
        Require(paths.Length == Roles.Length);
        var captured = paths.Select((path, i) => PinnedSyntheticInput.Read(path, Limits[i], SizingPins[i], Roles[i])).ToArray();
        SizeCaptured(captured, output, null);
    }
    internal static void SizeCaptured(byte[][] bytes, Stream output, Action<string,string,string>? enteringNative)
    {
        Require(bytes.Length == Roles.Length);
        for (int i = 0; i < bytes.Length; ++i)
            Require(bytes[i] is not null && bytes[i].Length <= Limits[i] && PinnedSyntheticInput.Hash(bytes[i]) == SizingPins[i]);
        static T[] Read<T>(byte[] input, string role) where T : Sample
        {
            var d = JsonSerializer.Deserialize<Document<T>>(input, QuoteReplayReader.Json);
            Require(d is { SchemaVersion: 1, Origin: Origin, UnitTickNanoseconds: 100_000, PolicyVersion: "synthetic-v1" }
                && d.Role == role && d.Rows.Length == 30 && d.Rows.Select(r => r.Id).Distinct().Count() == 30);
            return d!.Rows;
        }
        var policies = Read<PolicyRow>(bytes[4], Roles[4]); var power = Read<Amount>(bytes[5], Roles[5]);
        var liquidity = Read<Amount>(bytes[6], Roles[6]);
        var rows = policies.Select((p, i) =>
        {
            Require(p.Id == power[i].Id && p.Id == liquidity[i].Id && Early.Any(a=>a.Case == p.Early)
                && p.Lot > 0 && p.Minimum > 0);
            return new SizingRow(p, power[i], liquidity[i]);
        }).ToArray();
        Emit(bytes[0], bytes[1], bytes[2], bytes[3], output, enteringNative, rows);
    }
    // The authored clock is known; sources or receipts more than 20 fixture ticks old are not current.
    private static bool Current(Sample s) => s.Account == Account && s.Instrument == Instrument &&
        s.Epoch == AccountEpoch && s.Currency == "FIC" && s.SourceTick <= s.ReceivedTick &&
        s.ReceivedTick < EntryCut && s.SourceTick >= EntryCut - 20;
    private static BigInteger? Nat(string? value)
    {
        if (value is null) return null;
        Require(value.Length is > 0 and <= 64 && (value.Length == 1 || value[0] != '0') && value.All(char.IsAsciiDigit));
        return BigInteger.Parse(value, CultureInfo.InvariantCulture);
    }
    private static SizedDecision Decide(SizingRow row, QuoteAudit audit, bool frozen)
    {
        if (frozen) return new("reconciliationFrozen");
        if (!audit.EntryDataReady || audit.Line != EntryLine || audit.Quote is not { Source: QuoteSource, Instrument: Instrument, Sequence: 11 }
            || Tick(audit.Quote.EventAtUtc) != 10500 || Tick(audit.Quote.ReceivedAtUtc) != EntryCut) return new("quoteUnavailable");
        var p = row.Policy;
        if (!Current(p) || !Current(row.Power) || !Current(row.Participation)) return new("evidenceUnavailable");
        var risk = Nat(p.RiskCents); var notional = Nat(p.NotionalCents); var stop = Nat(p.StopCents); var stress = Nat(p.StressCents);
        var power = Nat(row.Power.Value); var liquidity = Nat(row.Participation.Value);
        if (risk is null || notional is null || stop is null || stress is null || power is null || liquidity is null)
            return new("evidenceUnavailable");
        decimal exactCents = audit.Quote.Ask * 100m;
        if (exactCents <= 0 || exactCents != decimal.Truncate(exactCents)) return new("quoteUnavailable");
        var ask = new BigInteger(exactCents);
        if (stop <= 0 || stop >= ask) return new("invalidStop");
        (string name, BigInteger n, BigInteger d)[] terms = [("risk",risk.Value,ask - stop.Value + stress.Value),
            ("notional",notional.Value,ask),("buyingPower",power.Value,ask),("participation",liquidity.Value,BigInteger.One)];
        var best = terms[0];
        foreach (var t in terms) if (t.n * best.d < best.n * t.d) best=t;
        var binders=terms.Where(t=>t.n*best.d==best.n*t.d).Select(t=>t.name).ToArray();
        var raw=terms.Select(t=>new BoundTerm(t.name,t.n.ToString(CultureInfo.InvariantCulture),t.d.ToString(CultureInfo.InvariantCulture))).ToArray();
        BigInteger rounded = best.n / (best.d * p.Lot) * p.Lot;
        var status = best.n.IsZero ? "knownZero" : rounded.IsZero ? "belowLot" : rounded < p.Minimum ? "belowMinimum" :
            rounded > int.MaxValue ? "outsideNativeRange" : "sized";
        return new(status,ask.ToString(CultureInfo.InvariantCulture),raw,binders,rounded.ToString(CultureInfo.InvariantCulture),
            status=="sized" ? (int)rounded : null);
    }
}
