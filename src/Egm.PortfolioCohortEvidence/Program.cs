using System.Text.Json;
using Egm.PortfolioCohortEvidence;
using Egm.Replay;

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
