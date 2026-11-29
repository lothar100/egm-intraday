using System.Text.Json;
using Egm.PaperLossStopEvidence;
using Egm.Replay;

var shape = args is ["rehearse", _, _, _, _, _, _] ||
    args is ["checkpoint", _, _, _, _, _, _, _, _, _] ||
    args is ["resume", _, _, _, _, _, _, _, _, _, _, _];
if (!shape || new[] { args[2], args[4], args[6] }.Any(p => !PinnedSyntheticInput.IsPin(p)) ||
    args.Length > 7 && LossStopRehearsal.ParseBoundary(args[7], args[8], args[9]) is null ||
    args.Length == 12 && !PinnedSyntheticInput.IsPin(args[11]))
{
    Console.Error.WriteLine("Usage: Egm.PaperLossStopEvidence rehearse <plan> <plan-sha256> <quotes> <quotes-sha256> <scenario> <scenario-sha256>");
    if (args.Length > 0 && args[0] is "checkpoint" or "resume")
        Console.Error.WriteLine("       Egm.PaperLossStopEvidence checkpoint|resume <same six inputs> <beforeActionsAtQuote|afterNativeAction> <quote-line> <after-actions> [<saved-checkpoint> <checkpoint-sha256> for resume]");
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
