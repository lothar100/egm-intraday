using System.Globalization;
using System.Numerics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Egm.Replay;

internal sealed class PaperCashReport
{
    private const int ByteLimit = 8 * 1024 * 1024;
    private static readonly BigInteger Scale = BigInteger.Pow(10, 28);

    public static void Write(string path, Stream output)
    {
        using var file = File.OpenRead(path);
        var buffer = new byte[ByteLimit + 1];
        int length = file.ReadAtLeast(buffer, buffer.Length, throwOnEndOfStream: false);
        Require(length <= ByteLimit, "ledgerByteLimit exceeded.");
        using var text = new StreamReader(new MemoryStream(buffer, 0, length),
            new UTF8Encoding(false, true), detectEncodingFromByteOrderMarks: false);
        using var expectedRow = new StringWriter(CultureInfo.InvariantCulture);
        var state = new Projection(expectedRow);
        string? report = null;
        int line = 0;
        while (text.ReadLine() is { } raw)
        {
            line++;
            try
            {
                Require(report is null, "Trailing record after completion.");
                using var parsed = JsonDocument.Parse(raw, new JsonDocumentOptions { AllowDuplicateProperties = false });
                var row = parsed.RootElement;
                report = row.GetProperty("kind").GetString() switch
                {
                    "action" => state.HandleAction(row),
                    "complete" => state.Complete(row),
                    _ => throw new InvalidDataException("Unknown ledger record kind.")
                };
            }
            catch (Exception error) when (error is JsonException or InvalidDataException or KeyNotFoundException
                or InvalidOperationException or ArgumentException or FormatException or OverflowException)
            {
                throw new InvalidDataException($"Ledger line {line}: {error.Message}", error);
            }
        }
        Require(report is not null, $"Ledger line {line + 1}: missing completion.");
        output.Write(Encoding.UTF8.GetBytes(report + "\n"));
    }

    private sealed class Projection(StringWriter expectedRow)
    {
        private readonly PaperOrderProcessor processor = new(new PaperLedger(expectedRow));
        private int actions;
        private int fills;
        private long lastLine;
        private QuoteResult lastResult;
        private decimal? bid;
        private decimal? ask;
        private BigInteger buys;
        private BigInteger sells;

        public string? HandleAction(JsonElement row)
        {
            Require(++actions <= 1000, "actionCountLimit exceeded.");
            string? type = row.GetProperty("type").GetString();
            var fields = new JsonObject();
            foreach (var name in new[] { "line", "type", "id", "orderId", "side", "units" })
            {
                // The ledger explicitly carries null for inapplicable fields.
                // Keep required fields even if null so the scenario parser rejects them.
                if (name == "side" && type != "submit") continue;
                if (name == "units" && type is not ("submit" or "fill")) continue;
                fields[name] = JsonNode.Parse(row.GetProperty(name).GetRawText());
            }
            var action = PaperScenario.ParseAction(JsonSerializer.SerializeToElement(fields));
            Require(action.Line >= lastLine && action.Line <= 1000, "Invalid quote anchor.");
            var result = JsonSerializer.Deserialize<QuoteResult>(row.GetProperty("quoteResult"), QuoteReplayReader.Json);
            if (action.Line == 1)
                Require(result is not (QuoteResult.OutOfOrder or QuoteResult.Duplicate or QuoteResult.SequenceConflict
                    or QuoteResult.SequenceGap or QuoteResult.SourceTimeRegression), "Impossible first quote result.");
            if (action.Line == lastLine)
                Require(result == lastResult, "Conflicting quote results on same anchor.");
            else
                (bid, ask) = (null, null);
            lastLine = action.Line;
            lastResult = result;

            var claimedFill = row.GetProperty("fill");
            decimal price = claimedFill.ValueKind == JsonValueKind.Null ? 1m : Price(claimedFill.GetProperty("price"));
            // Only a checked execution exposes this price to the projection.
            // Both sides can use it here because Apply selects the actual order's side.
            var observation = new QuoteEvent(1, "", "", action.Line, QuoteKind.Update, default, default,
                price, price, MarketStatus.Unknown);
            processor.Apply(action, actions, new QuoteAudit(1, action.Line, 1, observation, result));
            VerifyGenerated(row);
            if (claimedFill.ValueKind != JsonValueKind.Null)
            {
                int units = claimedFill.GetProperty("units").GetInt32();
                bool buy = claimedFill.GetProperty("side").GetString() == "buy";
                var previous = buy ? ask : bid;
                Require(previous is null || previous == price, "Different prices on the same side at one anchor.");
                if (buy) ask = price; else bid = price;
                Require(bid is null || ask is null || bid <= ask, "Crossed fill prices at one anchor.");
                var amount = Scaled(price) * units;
                if (buy) buys += amount; else sells += amount;
                fills++;
            }
            return null;
        }

        public string Complete(JsonElement row)
        {
            var digest = row.GetProperty("quoteSha256").GetString();
            Require(digest is { Length: 64 } && digest.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f'),
                "Invalid quoteSha256.");
            int age = row.GetProperty("maxQuoteAgeMs").GetInt32();
            int count = row.GetProperty("quoteCount").GetInt32();
            Require(age > 0 && count is >= 1 and <= 1000 && count >= lastLine, "Invalid quote count or age.");
            processor.Complete(new PaperScenario(digest!, new string[count], []), age, actions);
            VerifyGenerated(row);
            return JsonSerializer.Serialize(new
            {
                schemaVersion = 1, kind = "paperCashMovement", quoteSha256 = digest,
                actionCount = actions, fillCount = fills, grossBuyCost = Money(buys),
                grossSellProceeds = Money(sells), netCashMovement = Money(sells - buys),
                positionUnits = row.GetProperty("position").GetInt32(),
                workingOrderId = row.GetProperty("workingOrderId").GetString()
            });
        }

        private void VerifyGenerated(JsonElement actual)
        {
            using var expected = JsonDocument.Parse(expectedRow.ToString());
            expectedRow.GetStringBuilder().Clear();
            Match(expected.RootElement, actual, "record");
        }
    }

    private static void Match(JsonElement expected, JsonElement actual, string path)
    {
        Require(actual.ValueKind == expected.ValueKind, $"Invalid type at {path}.");
        switch (expected.ValueKind)
        {
            case JsonValueKind.Object:
                Require(actual.EnumerateObject().Count() == expected.EnumerateObject().Count(), $"Invalid fields at {path}.");
                foreach (var item in expected.EnumerateObject())
                {
                    Require(actual.TryGetProperty(item.Name, out var value), $"Missing {path}.{item.Name}.");
                    Match(item.Value, value, path + "." + item.Name);
                }
                break;
            case JsonValueKind.Array:
                Require(actual.GetArrayLength() == expected.GetArrayLength(), $"Wrong length at {path}.");
                for (int i = 0; i < expected.GetArrayLength(); i++) Match(expected[i], actual[i], $"{path}[{i}]");
                break;
            case JsonValueKind.Number:
                if (path == "record.fill.price")
                    Require(Price(actual) == expected.GetDecimal(), $"Unexpected {path}.");
                else
                    Require(actual.TryGetInt64(out var n) && n == expected.GetInt64(), $"Unexpected {path}.");
                break;
            default:
                Require(JsonElement.DeepEquals(expected, actual), $"Unexpected {path}.");
                break;
        }
    }

    private static decimal Price(JsonElement element)
    {
        Require(element.ValueKind == JsonValueKind.Number, "Fill price must be numeric.");
        string raw = element.GetRawText();
        int point = raw.IndexOf('.');
        Require(raw.Length <= 59 && (point < 0 || raw.Length - point - 1 <= 28) &&
            raw.All(c => char.IsAsciiDigit(c) || c == '.'), "Invalid fixed-point price.");
        Require(decimal.TryParse(raw, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var value)
            && value > 0, "Invalid or out-of-range price.");
        string trimmed = point < 0 ? raw : raw.TrimEnd('0').TrimEnd('.');
        Require(Money(Scaled(value)) == trimmed, "Fill price cannot be represented exactly.");
        return value;
    }

    private static BigInteger Scaled(decimal value)
    {
        var bits = decimal.GetBits(value);
        var coefficient = ((BigInteger)(uint)bits[2] << 64) | ((BigInteger)(uint)bits[1] << 32) | (uint)bits[0];
        return coefficient * BigInteger.Pow(10, 28 - ((bits[3] >> 16) & 255));
    }

    private static string Money(BigInteger scaled)
    {
        var units = BigInteger.DivRem(BigInteger.Abs(scaled), Scale, out var fraction);
        var whole = (scaled.Sign < 0 ? "-" : "") + units.ToString(CultureInfo.InvariantCulture);
        return fraction.IsZero ? whole : whole + "." + fraction.ToString("D28", CultureInfo.InvariantCulture).TrimEnd('0');
    }

    private static void Require(bool valid, string message)
    {
        if (!valid) throw new InvalidDataException(message);
    }
}
