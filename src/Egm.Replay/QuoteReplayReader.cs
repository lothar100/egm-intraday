using System.Text.Json;
using System.Text.Json.Serialization;

namespace Egm.Replay;

internal sealed class QuoteReplayReader(int maxQuoteAgeMs)
{
    public long LineNumber { get; private set; }

    public static JsonSerializerOptions Json { get; } = new JsonSerializerOptions
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        AllowDuplicateProperties = false,
        RespectRequiredConstructorParameters = true,
        RespectNullableAnnotations = true,
        Converters =
        {
            new QuoteTokenConverter<QuoteKind>(("snapshot", QuoteKind.Snapshot), ("update", QuoteKind.Update)),
            new QuoteTokenConverter<MarketStatus>(("unknown", MarketStatus.Unknown), ("open", MarketStatus.Open),
                ("halted", MarketStatus.Halted), ("closed", MarketStatus.Closed)),
            new JsonStringEnumConverter(JsonNamingPolicy.CamelCase, allowIntegerValues: false),
            new UtcTimestampConverter()
        }
    };

    public IEnumerable<QuoteAudit> Read(IEnumerable<string> lines)
    {
        var gate = new QuoteGate(TimeSpan.FromMilliseconds(maxQuoteAgeMs));
        QuoteEvent? previous = null;
        foreach (var line in lines)
        {
            LineNumber++;
            var quote = JsonSerializer.Deserialize<QuoteEvent>(line, Json)
                ?? throw new InvalidDataException("Expected a quote object.");

            if (quote.SchemaVersion != 1 || quote.Sequence < 1 ||
                string.IsNullOrWhiteSpace(quote.Source) || string.IsNullOrWhiteSpace(quote.Instrument))
            {
                throw new InvalidDataException("Expected schemaVersion 1, a positive sequence, a source and an instrument.");
            }

            if (previous is not null && (quote.Source != previous.Source || quote.Instrument != previous.Instrument))
                throw new InvalidDataException("Use one source and instrument per replay.");
            if (previous is not null && quote.ReceivedAtUtc < previous.ReceivedAtUtc)
                throw new InvalidDataException("receivedAtUtc regressed. Input must be in recorded receive order.");

            var audit = new QuoteAudit(1, LineNumber, maxQuoteAgeMs, quote, gate.Observe(quote));
            yield return audit;
            previous = quote;
        }

        if (LineNumber == 0)
            throw new InvalidDataException("Expected at least one quote.");
    }
}

// Quote fields name a single state, never a bitmask. Bind whole wire names, not Enum.Parse aliases.
internal sealed class QuoteTokenConverter<T>(params (string Name, T Value)[] tokens) : JsonConverter<T>
    where T : struct, Enum
{
    public override T Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        if (reader.TokenType == JsonTokenType.String)
        {
            string value;
            try { value = reader.GetString()!; }
            catch (InvalidOperationException error)
            {
                throw new JsonException("Invalid Unicode in quote token.", error);
            }
            var token = value.AsSpan().Trim(" \t\r\n");
            foreach (var (name, member) in tokens)
                if (token.Equals(name, StringComparison.OrdinalIgnoreCase))
                    return member;
        }
        // Let the serializer include the original property path in the conversion diagnostic.
        throw new JsonException();
    }

    public override void Write(Utf8JsonWriter writer, T value, JsonSerializerOptions options)
    {
        foreach (var (name, member) in tokens)
            if (EqualityComparer<T>.Default.Equals(value, member))
            {
                writer.WriteStringValue(name);
                return;
            }
        throw new JsonException($"Cannot write unknown {typeof(T).Name}.");
    }
}

internal class UtcTimestampConverter(string? exactQuoteField = null) : JsonConverter<DateTimeOffset>
{
    public override DateTimeOffset Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        if (reader.TokenType == JsonTokenType.String &&
            reader.GetString() is { } timestamp &&
            (timestamp.EndsWith('Z') || timestamp.EndsWith("+00:00", StringComparison.Ordinal)) &&
            reader.TryGetDateTimeOffset(out var value))
        {
            if (exactQuoteField is not null && !ExactInput.UtcHasExactTick(timestamp.AsSpan()))
                throw new JsonException($"nativeQuoteTimestampPrecisionV1: $.{exactQuoteField} precision exceeds the exact 100 ns grid.");
            return value;
        }

        throw new JsonException("Expected an ISO 8601 timestamp with an explicit UTC offset (Z or +00:00).");
    }

    public override void Write(Utf8JsonWriter writer, DateTimeOffset value, JsonSerializerOptions options) =>
        writer.WriteStringValue(value.UtcDateTime);
}

internal sealed class ExactQuoteEventTimeConverter() : UtcTimestampConverter("eventAtUtc");
internal sealed class ExactQuoteReceiptTimeConverter() : UtcTimestampConverter("receivedAtUtc");
