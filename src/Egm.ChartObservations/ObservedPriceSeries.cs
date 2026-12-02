using System.Collections.ObjectModel;
using System.Globalization;
using System.Security.Cryptography;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Egm.ChartObservations;

// Detached, supplied bytes only, not compiled into the app, native engine or legacy routes.
// An independent caller enrolls the expected scope and exact normalized byte digest.
internal sealed class ObservedPriceSeries
{
    internal const string Profile = "robinhoodCryptoFixtureShape";
    internal const int MaxBytes = 32_768, MaxAttempts = 96, DisplaySlots = 60,
        LocalDisplayLimitMs = 500, MaxElapsedMs = 1_000_000;
    internal sealed record Scope(string Version, string Symbol, string Epoch);
    internal sealed record Price(string RawSha256, string InspectionSha256,
        string Bid, string Ask, string? UnverifiedTimestamp);
    internal sealed record Attempt(int Slot, int ElapsedMs, Price? Price);
    internal sealed record Point(int Slot, int ElapsedMs, Price Price, decimal X, decimal BidY, decimal AskY);
    internal sealed record View(Scope Scope, int AsOfMs, string Status, int? FirstSlot, int? LastSlot,
        decimal? Bottom, decimal? Top, Attempt? Selected, ReadOnlyCollection<Point> Points);
    private sealed record Frame(int SchemaVersion, string Profile, string Version, string Symbol, string Epoch,
        string PriceBasis, int TerminalMs, Attempt[] Attempts);

    private readonly Frame frame;
    private readonly (decimal Bid, decimal Ask)?[] values;
    internal Scope Identity { get; }

    private static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping, MaxDepth = 8,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow
    };

    private ObservedPriceSeries(Frame frame, (decimal, decimal)?[] values, Scope scope)
        => (this.frame, this.values, Identity) = (frame, values, scope);

    internal static ObservedPriceSeries Capture(byte[] raw, Scope expected, string expectedSha)
    {
        Need(raw.Length is >= 2 and <= MaxBytes && raw[^1] == (byte)'\n' &&
            Digest(expectedSha) && Convert.ToHexStringLower(SHA256.HashData(raw)) == expectedSha,
            "unboundNormalizedBytes");
        Need(LegalScope(expected), "invalidExpectedScope");
        Frame data;
        try
        {
            data = JsonSerializer.Deserialize<Frame>(raw, Json) ??
                throw new InvalidDataException("missingNormalizedEnvelope");
            Need(raw.AsSpan(0, raw.Length - 1).SequenceEqual(JsonSerializer.SerializeToUtf8Bytes(data, Json)),
                "noncanonicalNormalizedEnvelope");
        }
        catch (JsonException)
        {
            throw new InvalidDataException("invalidNormalizedEnvelope");
        }
        Need(data.SchemaVersion == 1 && data.Profile == Profile &&
            new Scope(data.Version, data.Symbol, data.Epoch) == expected &&
            data.PriceBasis == (expected.Version == "v1" ? "v1MarketMakerSpreadIncluded" : "v2PartnerExchangeBeforeFees") &&
            data.TerminalMs is >= 1 and <= MaxElapsedMs && data.Attempts is { Length: >= 1 and <= MaxAttempts },
            "foreignOrInvalidNormalizedScope");
        var xs = new (decimal Bid, decimal Ask)?[data.Attempts!.Length];
        int last = -1;
        for (int i = 0; i < xs.Length; i++)
        {
            var a = data.Attempts[i];
            Need(a is not null && a.Slot == i + 1 && a.ElapsedMs > last && a.ElapsedMs < data.TerminalMs,
                "invalidLocalAttemptOrder");
            last = a!.ElapsedMs;
            if (a.Price is not { } p) continue; // Not a price or receipt time.
            Need(Digest(p.RawSha256) && Digest(p.InspectionSha256) &&
                (expected.Version == "v2" ? p.UnverifiedTimestamp is null :
                    p.UnverifiedTimestamp is null || TimestampDiagnostic(p.UnverifiedTimestamp)),
                "invalidObservationProvenance");
            decimal bid = PriceValue(p.Bid), ask = PriceValue(p.Ask);
            Need(bid <= ask, "crossedObservation");
            xs[i] = (bid, ask);
        }
        return new(data, xs, expected);
    }

    internal View Project(int atMs)
    {
        Need(atMs is >= 0 and <= MaxElapsedMs, "invalidAsOf");
        int end = Array.FindLastIndex(frame.Attempts, x => x.ElapsedMs <= atMs);
        int left = Math.Max(0, end - DisplaySlots + 1);
        string status = atMs >= frame.TerminalMs ? "ended" : end < 0 ? "waiting" :
            frame.Attempts[end].Price is null ? "missing" :
            atMs - frame.Attempts[end].ElapsedMs < LocalDisplayLimitMs ? "observed" : "expired";
        var points = new List<Point>();
        decimal? low = null, high = null;
        for (int i = left; i <= end; i++)
        {
            if (values[i] is not { } v) continue;
            low = low is { } min ? Math.Min(min, v.Bid) : v.Bid;
            high = high is { } max ? Math.Max(max, v.Ask) : v.Ask;
        }
        if (low is decimal bottom && high is decimal top)
            for (int i = left; i <= end; i++)
            {
                if (values[i] is not { } v) continue;
                var item = frame.Attempts[i];
                decimal x = left == end ? .5m : (item.ElapsedMs - frame.Attempts[left].ElapsedMs) /
                    (decimal)(frame.Attempts[end].ElapsedMs - frame.Attempts[left].ElapsedMs);
                decimal Y(decimal p) => top == bottom ? .5m : (top - p) / (top - bottom);
                points.Add(new(item.Slot, item.ElapsedMs, item.Price!, x, Y(v.Bid), Y(v.Ask)));
            }
        return new(Identity, atMs, status, end < 0 ? null : left + 1, end < 0 ? null : end + 1,
            low, high, status == "observed" ? frame.Attempts[end] : null, points.AsReadOnly());
    }

    // No selection is inferred from a similarly named epoch, price or caller clock.
    internal sealed class Selected(ObservedPriceSeries active)
    {
        private bool replaced;

        internal void Attach(ObservedPriceSeries replacement)
        {
            Need(!replaced && replacement.Identity.Epoch != active.Identity.Epoch &&
                replacement.Identity.Version == active.Identity.Version &&
                replacement.Identity.Symbol == active.Identity.Symbol, "foreignAttachment");
            active = replacement;
            replaced = true;
        }

        internal View Project(Scope expected, int atMs)
        {
            Need(expected == active.Identity, "foreignAsOfScope");
            return active.Project(atMs);
        }
    }

    private static bool LegalScope(Scope s) => (s.Version is "v1" or "v2") && s.Symbol == "BTC-USD" &&
        s.Epoch is { Length: >= 1 and <= 24 } && s.Epoch[0] is >= 'a' and <= 'z' &&
        s.Epoch.All(c => c is >= 'a' and <= 'z' or >= '0' and <= '9');

    private static bool Digest(string? s) => s?.Length == 64 &&
        s.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f');

    // Validate display-carrier safety only. Old Python owner alone decodes the
    // provider fixture; never convert or compare the copied diagnostic clock.
    private static bool TimestampDiagnostic(string s) => s.Length is >= 20 and <= 35 &&
        s.All(c => c is >= '0' and <= '9' or '-' or '+' or 'T' or ':' or '.' or 'Z');

    internal static decimal PriceValue(string? raw)
    {
        Need(raw is { Length: >= 1 and <= 31 }, "invalidDecimalText");
        int dot = raw!.IndexOf('.');
        int integer = dot < 0 ? raw.Length : dot;
        int fraction = dot < 0 ? 0 : raw.Length - dot - 1;
        Need(integer is >= 1 and <= 12 && (dot < 0 || fraction is >= 1 and <= 18) &&
            (integer == 1 || raw[0] != '0'), "invalidDecimalText");
        for (int i = 0; i < raw.Length; i++)
            Need(i == dot || raw[i] is >= '0' and <= '9', "invalidDecimalText");
        Need(decimal.TryParse(raw, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out decimal number) &&
            number > 0, "unrepresentableObservationPrice");
        string normalized = dot < 0 ? raw : raw.TrimEnd('0').TrimEnd('.');
        Need(number.ToString("0.##################", CultureInfo.InvariantCulture) == normalized,
            "unrepresentableObservationPrice");
        return number;
    }

    private static void Need(bool pass, string reason)
    {
        if (!pass) throw new InvalidDataException(reason);
    }
}
