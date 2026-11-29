using System.Text.Json;
using Egm.PaperAdvisoryEntryEvidence;
using Egm.Replay;

if (args is not ["compare", _, _, _, _, _, _, _, _] ||
    new[] { args[2], args[4], args[6], args[8] }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
{
    Console.Error.WriteLine("Usage: Egm.PaperAdvisoryEntryEvidence compare <plan> <plan-sha256> <quotes> <quotes-sha256> <cases> <cases-sha256> <receipts> <receipts-sha256>");
    return 2;
}
try
{
    OrderedEntry.Write(args, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is JsonException or IOException or InvalidDataException or UnauthorizedAccessException
    or ArgumentException or InvalidOperationException or ArithmeticException or EntryPointNotFoundException or DllNotFoundException)
{
    Console.Error.WriteLine("Synthetic ordered-advisory rehearsal refused: invalid or unavailable fixture evidence.");
    return 1;
}
