using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal sealed record PaperAction(long Line, string Type, string Id, string OrderId, string? Side, int? Units)
{
    public bool Operator => Type is "submit" or "requestCancel";
    public bool SamePayload(PaperAction other) =>
        Type == other.Type && OrderId == other.OrderId && Side == other.Side && Units == other.Units;
}

internal sealed record PaperScenario(string QuoteSha256, string[] Quotes, PaperAction[] Actions)
{
    internal string? ScenarioSha256 { get; init; }

    private const int ByteLimit = 1_048_576;
    private const int CountLimit = 1_000;

    public static PaperScenario Load(string quotePath, string scenarioPath)
    {
        var quoteBytes = ReadBounded(quotePath, "quoteByteLimit");
        var scenarioBytes = ReadBounded(scenarioPath, "scenarioByteLimit");
        return DecodeCaptured(quoteBytes, scenarioBytes);
    }

    internal static PaperScenario DecodeCaptured(byte[] quoteBytes, byte[] scenarioBytes)
    {
        using var document = JsonDocument.Parse(scenarioBytes, new JsonDocumentOptions { AllowDuplicateProperties = false });
        var root = document.RootElement;
        RequireKeys(root, "schemaVersion", "quoteSha256", "actions");
        if (!IsInt(root.GetProperty("schemaVersion"), out var version) || version != 1)
            throw new InvalidDataException("Unsupported paper schemaVersion.");
        var digest = Convert.ToHexStringLower(SHA256.HashData(quoteBytes));
        if (Text(root, "quoteSha256") != digest)
            throw new InvalidDataException("quoteSha256 mismatch.");
        var array = root.GetProperty("actions");
        if (array.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("Expected actions array.");
        if (array.GetArrayLength() > CountLimit)
            throw new InvalidDataException("actionCountLimit exceeded.");

        var actions = new List<PaperAction>();
        long previousLine = 0;
        foreach (var item in array.EnumerateArray())
        {
            var action = ParseAction(item);
            if (action.Line < previousLine)
                throw new InvalidDataException("Invalid or decreasing action line.");
            previousLine = action.Line;
            actions.Add(action);
        }

        var lines = new List<string>();
        using var reader = new StreamReader(new MemoryStream(quoteBytes), new UTF8Encoding(false, true));
        while (reader.ReadLine() is { } text)
        {
            if (lines.Count == CountLimit)
                throw new InvalidDataException("quoteCountLimit exceeded.");
            lines.Add(text);
        }
        return new(digest, lines.ToArray(), actions.ToArray())
        {
            ScenarioSha256 = Convert.ToHexStringLower(SHA256.HashData(scenarioBytes))
        };
    }

    internal static PaperAction ParseAction(JsonElement item)
    {
        if (item.ValueKind != JsonValueKind.Object)
            throw new InvalidDataException("Expected action object.");
        var type = Text(item, "type");
        string[] keys = type switch
        {
            "submit" => ["line", "type", "id", "orderId", "side", "units"],
            "fill" => ["line", "type", "id", "orderId", "units"],
            "requestCancel" or "confirmCancel" => ["line", "type", "id", "orderId"],
            _ => throw new InvalidDataException("Unknown paper action type.")
        };
        RequireKeys(item, keys);
        if (!IsInt(item.GetProperty("line"), out var line) || line < 1)
            throw new InvalidDataException("Invalid or decreasing action line.");
        var side = type == "submit" ? Text(item, "side") : null;
        if (side is not null and not ("buy" or "sell"))
            throw new InvalidDataException("Invalid order side.");
        int? units = null;
        if (type is "submit" or "fill")
        {
            if (!IsInt(item.GetProperty("units"), out var quantity) || quantity is < 1 or > int.MaxValue)
                throw new InvalidDataException("Invalid paper units.");
            units = (int)quantity;
        }
        return new(line, type, Identifier(item, "id"), Identifier(item, "orderId"), side, units);
    }

    internal static byte[] ReadBounded(string path, string marker, int limit = ByteLimit)
    {
        using var input = File.OpenRead(path);
        var bytes = new byte[limit + 1];
        var length = input.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (length > limit)
            throw new InvalidDataException($"{marker} exceeded.");
        return bytes[..length];
    }

    private static void RequireKeys(JsonElement obj, params string[] expected)
    {
        if (obj.ValueKind != JsonValueKind.Object || obj.EnumerateObject().Count() != expected.Length ||
            expected.Any(key => !obj.TryGetProperty(key, out _)))
            throw new InvalidDataException($"Expected exactly these fields: {string.Join(", ", expected)}.");
    }

    private static string Text(JsonElement obj, string key)
    {
        if (obj.ValueKind != JsonValueKind.Object || !obj.TryGetProperty(key, out var value) ||
            value.ValueKind != JsonValueKind.String)
            throw new InvalidDataException($"Expected string field {key}.");
        return value.GetString()!;
    }

    private static string Identifier(JsonElement obj, string key)
    {
        var text = Text(obj, key);
        if (text.Length is < 1 or > 64 || text.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not ('.' or '_' or '-')))
            throw new InvalidDataException($"Invalid {key}.");
        return text;
    }

    private static bool IsInt(JsonElement value, out long number)
    {
        number = 0;
        return value.ValueKind == JsonValueKind.Number && value.TryGetInt64(out number);
    }
}
