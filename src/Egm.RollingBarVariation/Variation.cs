using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.Replay;

namespace Egm.RollingBarVariation;

internal static class Variation
{
    internal const string Method = "sumSquaredSimpleCloseReturnsV1";
    internal sealed record Ratio(string Numerator, string Denominator);
    internal sealed record RawReturn(long FromSlotStartTick, long ToSlotStartTick, long NumeratorRaw, long DenominatorRaw);
    internal sealed record SpanReturn(long NumeratorRaw, long DenominatorRaw);

    internal static void Write(string path, string pin, string tick, string ordinal, int horizon, Stream output)
    {
        if (horizon is < 2 or > 8) throw new InvalidDataException("Invalid synthetic bar window horizon.");
        var window = SyntheticBarAvailability.LatestEndedWindow(path, pin, tick, ordinal, horizon + 1);
        var value = Compute(window.Slots, horizon);

        var data = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticRollingBarVariationAtCut", method = Method,
            source = SyntheticBarAvailability.Source, instrument = SyntheticBarAvailability.Instrument,
            clock = "authoredLocalReceiptThenPhysicalOrdinal", nanosecondsPerTick = 100,
            cut = new { window.LocalReceiptTick, window.ThroughPhysicalOrdinalAtTick },
            window.SessionId, window.PriceDenominator,
            requiredReturnCount = horizon, requiredCloseCount = horizon + 1, value.State,
            scheduledCloses = VisibleCloses(window.Slots),
            simpleReturns = value.Returns, endpointSimpleReturn = value.EndpointChange,
            sumSquaredSimpleReturns = value.SquaredReturns?.Wire(),
            syntheticOnly = true, descriptiveOnly = true, squareRootTaken = false, annualized = false,
            completenessVerified = false, strategyExecuted = false, tradingAuthority = false
        }, QuoteReplayReader.Json);
        if (data.Length >= 16 << 10) throw new InvalidDataException("Synthetic variation result limit exceeded.");
        output.Write(data);
        output.WriteByte((byte)'\n');
    }
    internal sealed record Magnitude(BigInteger Numerator, BigInteger Denominator)
    {
        internal bool Exceeds(Magnitude other) => Numerator * other.Denominator > other.Numerator * Denominator;
        internal Ratio Wire() => new(Numerator.ToString(CultureInfo.InvariantCulture),
            Denominator.ToString(CultureInfo.InvariantCulture));
    }

    internal sealed record Computed(string State, RawReturn[]? Returns, SpanReturn? EndpointChange, Magnitude? SquaredReturns);

    internal static object VisibleCloses(SyntheticBarAvailability.VisibleBar[] slots) =>
        slots.Select(s => new { s.Slot.StartTick, s.Slot.EndExclusiveTick, s.State,
            s.VisibleOrigin, closeRaw = s.CompletePrices?.CloseRaw }).ToArray();

    internal static Computed Compute(SyntheticBarAvailability.VisibleBar[] slots, int horizon)
    {
        RawReturn[]? returns = null;
        Magnitude? variation = null;
        SpanReturn? endpointChange = null;
        string state = slots.Length < horizon + 1 ? "insufficientEndedSlots" : "requiredCloseUnavailable";
        if (slots.Length == horizon + 1 && slots.All(v => v.CompletePrices is not null))
        {
            var bars = slots.Select(s => (s.Slot, Close: s.CompletePrices!.CloseRaw)).ToArray();
            returns = new RawReturn[horizon];
            BigInteger numerator = 0, denominator = 1;
            for (int i = 0; i < horizon; i++)
            {
                var prior = bars[i];
                var next = bars[i + 1];
                if (prior.Slot.EndExclusiveTick != next.Slot.StartTick || prior.Close <= 0 || next.Close <= 0)
                    throw new InvalidDataException("Expected ordered contiguous scheduled closes.");
                long change = checked(next.Close - prior.Close);
                returns[i] = new(prior.Slot.StartTick, next.Slot.StartTick, change, prior.Close);
                BigInteger positive = prior.Close, signed = change;
                BigInteger priceSquare = positive * positive;
                numerator = numerator * priceSquare + denominator * signed * signed;
                denominator *= priceSquare;
                var common = BigInteger.GreatestCommonDivisor(numerator, denominator);
                numerator /= common;
                denominator /= common;
            }
            endpointChange = new(checked(bars[^1].Close - bars[0].Close), bars[0].Close);
            variation = new(numerator, denominator);
            state = "computed";
        }

        return new(state, returns, endpointChange, variation);
    }

}
