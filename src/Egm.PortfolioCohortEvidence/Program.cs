using System.Text.Json;
using Egm.PortfolioCohortEvidence;
using Egm.Replay;

#if EGM_TWO_SYMBOL_ACCOUNT_CAP
if (args is ["rehearse-native-pair", _, _, _, _, _, _, _, _])
{
    try
    {
        TwoSymbolAccountCap.Write(args, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is IOException or JsonException or InvalidDataException or ArgumentException or
        UnauthorizedAccessException or InvalidOperationException or ArithmeticException or DllNotFoundException or EntryPointNotFoundException)
    {
        Console.Error.WriteLine("Synthetic two-symbol account cap rehearsal refused: invalid or unavailable fixture evidence.");
        return 1;
    }
}
#endif

if (args is not ["rehearse", _, _, _, _, _, _, _, _, _, _, _, _] ||
    Enumerable.Range(0, 6).Any(i => !PinnedSyntheticInput.IsPin(args[2 + i * 2])))
{
    Console.Error.WriteLine("Usage: Egm.PortfolioCohortEvidence rehearse <roster> <roster-sha256> <truth> <truth-sha256> <detail> <detail-sha256> <marks> <marks-sha256> <plan> <plan-sha256> <tapes> <tapes-sha256>");
    return 2;
}
try
{
    PortfolioCohorts.Write(args, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
    or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
{
    Console.Error.WriteLine("Synthetic portfolio cohort rehearsal refused: invalid or unavailable fixture evidence.");
    return 1;
}
