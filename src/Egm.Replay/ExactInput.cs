using System.Globalization;
using System.Text.Json;

namespace Egm.Replay;

internal static class ExactInput
{
    internal static bool UtcHasExactTick(JsonElement token) => UtcHasExactTick(token.GetString().AsSpan());

    internal static bool UtcHasExactTick(ReadOnlySpan<char> text)
    {
        // The UTC converter validates ISO 8601; DateTimeOffset may still truncate extra precision.
        int point = text.IndexOf('.');
        if (point < 0) return true;
        for (int i = point + 8; i < text.Length && char.IsAsciiDigit(text[i]); ++i)
            if (text[i] != '0') return false;
        return true;
    }

    internal static bool HasDecimalScale(JsonElement token, int scale)
    {
        // Decimal decoding alone can round several distinct, finer inputs to the same value.
        ReadOnlySpan<char> raw = token.GetRawText().AsSpan();
        if (raw[0] == '-') raw = raw[1..];
        int exponentStart = raw.IndexOfAny('e', 'E');
        var digits = exponentStart < 0 ? raw : raw[..exponentStart];
        int point = digits.IndexOf('.');
        int fraction = point < 0 ? 0 : digits.Length - point - 1;
        int trailing = 0;
        for (int i = digits.Length - 1; i >= 0; --i)
        {
            if (digits[i] == '0') { trailing++; continue; }
            if (digits[i] == '.') continue;
            int exponent = 0;
            if (exponentStart >= 0 && !int.TryParse(raw[(exponentStart + 1)..],
                NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out exponent))
                return false;
            return (long)fraction - exponent - trailing <= scale;
        }
        return true;
    }
}
