using System.Text.Json;
using Egm.PaperProtectiveLimitEvidence;
using Egm.Replay;

#if EGM_SEQUENTIAL_PROTECTIVE_EXIT
if (args is ["rehearse-sequential", _, _, _, _, _, _, _, _])
{
    try
    {
        SequentialProtectiveExit.Write(args, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is IOException or JsonException or InvalidDataException or ArgumentException or
        UnauthorizedAccessException or InvalidOperationException or ArithmeticException or DllNotFoundException or EntryPointNotFoundException)
    {
        Console.Error.WriteLine("Synthetic sequential protective exit refused: invalid or unavailable fixture evidence.");
        return 1;
    }
}
#endif

if (args is not ["rehearse", _, _, _, _, _, _, _, _] ||
    new[] { args[2], args[4], args[6], args[8] }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
{
    Console.Error.WriteLine("Usage: Egm.PaperProtectiveLimitEvidence rehearse <plan> <plan-sha256> <quotes> <quotes-sha256> <scenario> <scenario-sha256> <sealed-exit> <sealed-exit-sha256>");
    return 2;
}
try
{
    ProtectiveLimit.Write(args, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is IOException or JsonException or InvalidDataException or ArgumentException or
    UnauthorizedAccessException or InvalidOperationException or ArithmeticException or DllNotFoundException or EntryPointNotFoundException)
{
    Console.Error.WriteLine("Synthetic protective-limit paper rehearsal refused: invalid or unavailable fixture evidence.");
    return 1;
}
