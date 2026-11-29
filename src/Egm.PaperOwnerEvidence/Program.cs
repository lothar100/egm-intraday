using System.Text.Json;
using Egm.PaperOwnerEvidence;
using Egm.Replay;

if (args is ["rehearse-replacement", ..])
{
    if (args.Length != 9 || new[] { args[2], args[4], args[6], args[8] }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
    {
        Console.Error.WriteLine("Usage: Egm.PaperOwnerEvidence rehearse-replacement <plan> <plan-sha256> <quotes> <quotes-sha256> <scenario> <scenario-sha256> <roster> <roster-sha256>");
        return 2;
    }
    try
    {
        ReplacementOverlap.Write(args, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is IOException or JsonException or InvalidDataException or ArgumentException or
        UnauthorizedAccessException or InvalidOperationException or ArithmeticException or DllNotFoundException or EntryPointNotFoundException)
    {
        Console.Error.WriteLine("Synthetic native replacement overlap refused: invalid or unavailable fixture evidence.");
        return 1;
    }
}

if (args is not ["rehearse", _, _, _, _, _, _, _, _] ||
    new[] { args[2], args[4], args[6], args[8] }.Any(pin => !PinnedSyntheticInput.IsPin(pin)))
{
    Console.Error.WriteLine("Usage: Egm.PaperOwnerEvidence rehearse <plan> <plan-sha256> <quotes> <quotes-sha256> <scenario> <scenario-sha256> <ownership> <ownership-sha256>");
    return 2;
}
try
{
    OwnerRehearsal.Write(args, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is IOException or JsonException or InvalidDataException or ArgumentException or
    UnauthorizedAccessException or InvalidOperationException or ArithmeticException or DllNotFoundException or EntryPointNotFoundException)
{
    Console.Error.WriteLine("Synthetic owner-scoped paper rehearsal refused: invalid or unavailable fixture evidence.");
    return 1;
}
