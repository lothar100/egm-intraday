using System.Text.Json;
using Egm.FlattenEvidence;
using Egm.Replay;

if (args is not ["preview", _, _, _] && args is not ["rehearse", _, _, _, _, _, _] ||
    args.Length == 7 && !PinnedSyntheticInput.IsPin(args[6]))
{
    Console.Error.WriteLine("Usage: Egm.FlattenEvidence preview <quotes> <scenario> <policy> | rehearse <quotes> <scenario> <policy> <fixture-trust> <requests> <requests-sha256>");
    return 2;
}
try
{
    FlattenDossier.Write(args, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException or InvalidDataException
    or ArgumentException or InvalidOperationException or OverflowException or KeyNotFoundException or NullReferenceException
    or EntryPointNotFoundException or DllNotFoundException)
{
    Console.Error.WriteLine("Synthetic flatten evidence refused: invalid or unavailable fixture evidence.");
    return 1;
}
