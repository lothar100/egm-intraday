using System.Globalization;
using System.Numerics;
using System.Text.Json;

namespace Egm.SyntheticCorporateActionEvidence;

internal static partial class Study
{
    private readonly record struct Ratio
    {
        private BigInteger N { get; }
        private BigInteger D { get; }
        internal Ratio(BigInteger n, BigInteger d)
        {
            Need(d > 0);
            BigInteger gcd = BigInteger.GreatestCommonDivisor(BigInteger.Abs(n), d);
            N = n / gcd; D = d / gcd;
        }
        public static Ratio operator *(Ratio x, Ratio y) => new(x.N*y.N, x.D*y.D);
        public static Ratio operator /(Ratio x, Ratio y) => new(x.N*y.D, x.D*y.N);
        public static Ratio operator -(Ratio x, Ratio y) => new(x.N*y.D - y.N*x.D, x.D*y.D);
        public override string ToString() => N.ToString(CultureInfo.InvariantCulture) + "/" + D.ToString(CultureInfo.InvariantCulture);
    }
    private sealed record BasisProof(string ReceiptId, string BasisId, string Source, long SourceEventOffsetTicks, long ObserverReceiptOffsetTicks);
    private sealed record ActionProof(string ObservationId, string ActionId, string Source, string ActionKind,
        int NewSharesNumerator, int OldSharesDenominator, long EffectiveEventOffsetTicks, long AnnouncedSourceEventOffsetTicks,
        long ObserverReceiptOffsetTicks, string NewSharesPerOldShares, string OldSharesPerNewShares);
    private sealed record Row(int PhysicalCut, Raw? RawReference, Raw RawCurrent, string? RawReferenceMidCents, string RawCurrentMidCents,
        BasisProof? ReferenceBasis, BasisProof? CurrentBasis, string State, ActionProof? UsedAction,
        string? AlignedCurrentInReference, string? AlignedReferenceInCurrent, string? ComparableReturn);

    private static Ratio Mid(Raw q) => new(checked(q.BidCents + q.AskCents), 2);
    private static BasisProof? At(Basis[] bases, Raw q, long decision)
    {
        var b = bases.SingleOrDefault(b => b.ObserverReceiptOffsetTicks < decision &&
            b.EffectiveFromOffsetTicks <= q.EventOffsetTicks &&
            (b.EffectiveUntilExclusiveOffsetTicks is null || q.EventOffsetTicks < b.EffectiveUntilExclusiveOffsetTicks));
        // Do not emit a future interval end, capture/plan hash, or inferred label.
        return b is null ? null : new(b.ReceiptId, b.BasisId, b.Scope.BasisSource,
            b.BasisSourceEventOffsetTicks, b.ObserverReceiptOffsetTicks);
    }

    private static Row Project(Prepared p, int index)
    {
        var raw = p.Quotes[index];
        Raw? earlier = p.Requests[index].ReferencePhysicalCut is int refCut ? p.Quotes[refCut-1] : null;
        var now = At(p.Bases, raw, raw.ReceiptOffsetTicks);
        var before = earlier is null ? null : At(p.Bases, earlier, raw.ReceiptOffsetTicks);
        var currentMid = Mid(raw);
        Ratio? refMid = earlier is null ? null : Mid(earlier);
        Row RowFor(string s, ActionProof? action = null, Ratio? alignedNow = null, Ratio? alignedBefore = null,
            Ratio? result = null) => new(raw.PhysicalCut, earlier, raw, refMid?.ToString(), currentMid.ToString(),
                before, now, s, action, alignedNow?.ToString(), alignedBefore?.ToString(), result?.ToString());
        if (refMid is not Ratio reference) return RowFor("noReference");
        if (now is null) return RowFor("currentBasisNotYetObserved");
        if (before is null) return RowFor("referenceBasisNotYetObserved");
        var one = new Ratio(1, 1);
        if (before.BasisId == now.BasisId)
            return RowFor("sameBasis", alignedNow: currentMid, alignedBefore: reference, result: currentMid/reference - one);
        var f = p.Factor;
        if (f.ObserverReceiptOffsetTicks >= raw.ReceiptOffsetTicks || f.EffectiveEventOffsetTicks > raw.EventOffsetTicks ||
            f.OldBasisId != before.BasisId || f.NewBasisId != now.BasisId)
            return RowFor("factorNotYetObserved");
        var ratio = new Ratio(f.NewSharesNumerator, f.OldSharesDenominator);
        var reciprocal = new Ratio(f.OldSharesDenominator, f.NewSharesNumerator);
        var applied = new ActionProof(f.ObservationId, f.ActionId, f.Scope.ActionSource, f.ActionKind,
            f.NewSharesNumerator, f.OldSharesDenominator, f.EffectiveEventOffsetTicks, f.AnnouncedSourceEventOffsetTicks,
            f.ObserverReceiptOffsetTicks, ratio.ToString(), reciprocal.ToString());
        return RowFor("linkedBasis", applied, currentMid*ratio, reference*reciprocal, currentMid/(reference*reciprocal) - one);
    }

    private static int Main(string[] args)
    {
        string output;
        try
        {
            var p = Prepare(args, true);
            var rows = Enumerable.Range(0, Count).Select(i => Project(p, i)).ToArray();
            output = JsonSerializer.Serialize(new { schemaVersion = 1, domain = Domain + "/result", syntheticOnly = true,
                researchFeatureOnly = true, executionPricesAdjusted = false, accountEconomicsModeled = false,
                clock = OriginUtc, rows }, Wire);
        }
        catch (Exception e) when (e is ArgumentException or IOException or InvalidDataException or JsonException or InvalidOperationException
            or KeyNotFoundException or OverflowException or NotSupportedException)
        {
            Console.Error.Write(Refusal + "\n");
            return 2;
        }
        Console.Out.Write(output + "\n");
        return 0;
    }
}
