using Egm.Replay;
using Egm.ForecastQuality;
using System.Text.Json;

if (args is not [var forecastStudy, var forecastStudyPin, var forecastPlan, var forecastPlanPin,
    var forecastCaptures, var forecastCapturesPin] ||
    !PinnedSyntheticInput.IsPin(forecastStudyPin) || !PinnedSyntheticInput.IsPin(forecastPlanPin) ||
    !PinnedSyntheticInput.IsPin(forecastCapturesPin))
{
    Console.Error.WriteLine("Usage: Egm.ForecastQuality <study> <study-sha256> <plan> <plan-sha256> <captures> <captures-sha256>");
    return 2;
}
try
{
    ForecastQualityDossier.WriteForecastQuality(forecastStudy, forecastStudyPin, forecastPlan, forecastPlanPin,
        forecastCaptures, forecastCapturesPin, Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException or InvalidDataException
    or ArgumentException or InvalidOperationException or OverflowException or KeyNotFoundException
    or EntryPointNotFoundException or DllNotFoundException)
{
    Console.Error.WriteLine("Synthetic forecast quality refused: invalid or unavailable fixture evidence.");
    return 1;
}
