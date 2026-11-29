using System.Text.Json;
using Egm.PaperFlowDrawdownEvidence;
using Egm.Replay;

if (args is not ["rehearse", _, _, _, _, _, _, _, _] ||
    new[] { args[2], args[4], args[6], args[8] }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
{
    Console.Error.WriteLine("Usage: Egm.PaperFlowDrawdownEvidence rehearse <plan> <plan-sha256> <quotes> <quotes-sha256> <scenario> <scenario-sha256> <flows> <flows-sha256>");
    return 2;
}

try
{
    FlowDrawdown.Write(args, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is IOException or JsonException or InvalidDataException or ArgumentException or
    UnauthorizedAccessException or InvalidOperationException or ArithmeticException or DllNotFoundException or EntryPointNotFoundException)
{
    Console.Error.WriteLine("Synthetic drawdown diagnostic refused: invalid or unavailable fixture evidence.");
    return 1;
}
