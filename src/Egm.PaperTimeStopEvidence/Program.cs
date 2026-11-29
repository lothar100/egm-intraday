using System.Text.Json;
using Egm.PaperTimeStopEvidence;
using Egm.Replay;

if (args is not ["rehearse", _, _, _, _, _, _, _, _] ||
    new[] { args[2], args[4], args[6], args[8] }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
{
    Console.Error.WriteLine("Usage: Egm.PaperTimeStopEvidence rehearse <plan> <plan-sha256> <quotes> <quotes-sha256> <management> <management-sha256> <clock> <clock-sha256>");
    return 2;
}
try
{
    HoldingTimeStop.Write(args, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
    or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
{
    Console.Error.WriteLine("Synthetic time-stop rehearsal refused: invalid or unavailable fixture evidence.");
    return 1;
}
