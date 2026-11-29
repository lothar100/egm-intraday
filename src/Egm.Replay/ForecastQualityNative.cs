using System.Runtime.CompilerServices;
using System.Text.Json;

[assembly: InternalsVisibleTo("Egm.ForecastQuality")]

namespace Egm.Replay;

internal static partial class StrategyStudy
{
    // The research CLI links the same Replay assembly as the established runtime.
    // Its typed bridge cannot serialize a detailed report or change the native algorithm.
    internal static class ForecastQualityNative
    {
        internal const string BarrierProtocol = StrategyStudy.BarrierProtocol;
        internal const long HorizonTicks = LabelHorizon;
        internal const long WindowTicks = LabelWindow;

        internal sealed record Observation(string? Label, string Reason, long? TerminalOffsetTicks);

        internal static bool ExactUtcClock(JsonElement value) => ExactPhaseClock(value);

        internal static QuoteAudit[] ReadSession(StudySession session, DateTimeOffset end) =>
            StrategyStudy.ReadSession(session, end);

        internal static Observation LabelSession(StudySession session, long response, long? coverage, QuoteAudit[] quotes)
        {
            var label = StrategyStudy.LabelSession(session, new(session.Id, response, coverage), quotes);
            return new(label.Label, label.Reason, label.Terminal?.ReceiptOffsetTicks);
        }
    }
}
