using System.Buffers;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Egm.Replay;

// Only native quote prices opt in. Keep the ordinary decimal decoder/writer,
// but don't let its rounding, underflow or exponent handling change a quote.
internal abstract class ExactQuotePriceConverter(string field) : JsonConverter<decimal>
{
    public override decimal Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        if (reader.TokenType != JsonTokenType.Number)
            throw new JsonException($"Expected a numeric native quote price at $.{field}.");
        if (!reader.TryGetDecimal(out decimal value))
            throw PrecisionError();
        var raw = reader.HasValueSequence ? reader.ValueSequence.ToArray() : reader.ValueSpan;
        if (!PreservesValue(raw, value))
            throw PrecisionError();
        return value;
    }

    public override void Write(Utf8JsonWriter writer, decimal value, JsonSerializerOptions options) =>
        writer.WriteNumberValue(value);

    private JsonException PrecisionError() =>
        new($"nativeQuotePricePrecisionV1: $.{field} is not exactly representable as a decimal.");

    private static bool PreservesValue(ReadOnlySpan<byte> raw, decimal value)
    {
        // JSON already validated the grammar. Compare mathematical values as a
        // sign, normalized integral significand and power of ten, not lexical
        // length, Decimal's printed scale, binary float, or a rounded reparse.
        bool negative = raw[0] == (byte)'-';
        if (negative) raw = raw[1..];
        int exponentIndex = raw.IndexOfAny((byte)'e', (byte)'E');
        var mantissa = exponentIndex < 0 ? raw : raw[..exponentIndex];
        int point = mantissa.IndexOf((byte)'.');
        int first = -1, last = -1, trailing = 0;
        for (int i = 0; i < mantissa.Length; i++)
        {
            byte ch = mantissa[i];
            if (ch == (byte)'.') continue;
            if (ch == (byte)'0')
            {
                trailing++;
                continue;
            }
            if (first < 0) first = i;
            last = i;
            trailing = 0;
        }

        Span<int> bits = stackalloc int[4];
        decimal.GetBits(value, bits);
        UInt128 coefficient = ((UInt128)(uint)bits[2] << 64) | ((UInt128)(uint)bits[1] << 32) | (uint)bits[0];
        if (first < 0 || coefficient == 0)
            return first < 0 && coefficient == 0; // Signed/exp-form zero is still mathematical zero, never nonzero underflow.
        if (negative != (bits[3] < 0))
            return false;

        long exponent = 0;
        if (exponentIndex >= 0 &&
            !long.TryParse(raw[(exponentIndex + 1)..], NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out exponent))
            return false;
        int fraction = point < 0 ? 0 : mantissa.Length - point - 1;
        int nativePower = -((bits[3] >> 16) & 0xff);
        while (coefficient % 10 == 0)
        {
            coefficient /= 10;
            nativePower++;
        }
        // Rearrange the equality rather than adding a potentially extreme wire exponent.
        if (exponent != (long)nativePower + fraction - trailing)
            return false;

        for (int i = last; i >= first; i--)
        {
            if (mantissa[i] == (byte)'.') continue;
            if (coefficient == 0 || mantissa[i] != (byte)('0' + (byte)(coefficient % 10)))
                return false;
            coefficient /= 10;
        }
        return coefficient == 0;
    }
}

internal sealed class ExactQuoteBidConverter() : ExactQuotePriceConverter("bid");
internal sealed class ExactQuoteAskConverter() : ExactQuotePriceConverter("ask");
