using System.Globalization;
using System.Text.Json;
using Egm.Replay;
using Egm.RollingBarVariation;

if (args.FirstOrDefault() == "rehearse-entry")
    return EntryFeatures.Run(args);

if (args is not ["compute", _, _, _, _, _] || !PinnedSyntheticInput.IsPin(args[2]) ||
    !int.TryParse(args[5], NumberStyles.None, CultureInfo.InvariantCulture, out int horizon) ||
    horizon is < 2 or > 8 || args[5] != horizon.ToString(CultureInfo.InvariantCulture))
{
    Console.Error.WriteLine("Usage: Egm.RollingBarVariation compute <tape> <expected-sha256> <local-receipt-tick> <through-physical-ordinal> <return-count-2-through-8>");
    return 2;
}

try
{
    Variation.Write(args[1], args[2], args[3], args[4], horizon, Console.OpenStandardOutput());
    return 0;
}
catch (Exception e) when (e is IOException or JsonException or InvalidDataException or ArgumentException or
    UnauthorizedAccessException or InvalidOperationException or ArithmeticException or DllNotFoundException or EntryPointNotFoundException)
{
    Console.Error.WriteLine("Synthetic rolling bar variation refused: invalid or unavailable fixture evidence.");
    return 1;
}
