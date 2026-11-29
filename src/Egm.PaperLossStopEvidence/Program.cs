using System.Text.Json;
using Egm.PaperLossStopEvidence;
using Egm.Replay;

if (args is not ["rehearse", _, _, _, _, _, _] || new[] { args[2], args[4], args[6] }.Any(p => !PinnedSyntheticInput.IsPin(p)))
{
    Console.Error.WriteLine("Usage: Egm.PaperLossStopEvidence rehearse <plan> <plan-sha256> <quotes> <quotes-sha256> <scenario> <scenario-sha256>");
    return 2;
}
try
{
    LossStopRehearsal.Write(args, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
    or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
{
    Console.Error.WriteLine("Synthetic marked-loss rehearsal refused: invalid or unavailable fixture evidence.");
    return 1;
}
