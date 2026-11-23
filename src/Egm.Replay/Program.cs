using System.Globalization;
using System.Text.Json;
using System.Text.Json.Serialization;
using Egm.Replay;

const string usage = "Usage: Egm.Replay <quotes.jsonl> --max-quote-age-ms <positive integer>";

if (args is ["--help"])
{
    Console.WriteLine(usage);
    return 0;
}

if (args is not [var path, "--max-quote-age-ms", var age] ||
    !int.TryParse(age, NumberStyles.None, CultureInfo.InvariantCulture, out var maxQuoteAgeMs) ||
    maxQuoteAgeMs <= 0)
{
    Console.Error.WriteLine(usage);
    return 2;
}

var json = new JsonSerializerOptions
{
    PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
    UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
    AllowDuplicateProperties = false,
    RespectRequiredConstructorParameters = true,
    RespectNullableAnnotations = true,
    Converters =
    {
        new JsonStringEnumConverter(JsonNamingPolicy.CamelCase, allowIntegerValues: false),
        new UtcTimestampConverter()
    }
};

var gate = new QuoteGate(TimeSpan.FromMilliseconds(maxQuoteAgeMs));
long lineNumber = 0;
QuoteEvent? previous = null;

try
{
    foreach (var line in File.ReadLines(path))
    {
        lineNumber++;
        var quote = JsonSerializer.Deserialize<QuoteEvent>(line, json)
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

        var audit = new QuoteAudit(1, lineNumber, maxQuoteAgeMs, quote, gate.Observe(quote));
        Console.WriteLine(JsonSerializer.Serialize(audit, json));
        previous = quote;
    }

    if (lineNumber == 0)
        throw new InvalidDataException("Expected at least one quote.");
}
catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
    or InvalidDataException or ArgumentException)
{
    var location = lineNumber > 0 ? $" at line {lineNumber}" : "";
    Console.Error.WriteLine($"Replay failed{location}: {error.Message}");
    return 1;
}

return 0;

internal sealed class UtcTimestampConverter : JsonConverter<DateTimeOffset>
{
    public override DateTimeOffset Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        if (reader.TokenType == JsonTokenType.String &&
            reader.GetString() is { } timestamp &&
            (timestamp.EndsWith('Z') || timestamp.EndsWith("+00:00", StringComparison.Ordinal)) &&
            reader.TryGetDateTimeOffset(out var value))
        {
            return value;
        }

        throw new JsonException("Expected an ISO 8601 timestamp with an explicit UTC offset (Z or +00:00).");
    }

    public override void Write(Utf8JsonWriter writer, DateTimeOffset value, JsonSerializerOptions options) =>
        writer.WriteStringValue(value.UtcDateTime);
}
