using System.Numerics;

namespace Egm.PrivateSizing;

internal static class ExactSizingBounds
{
    internal static (string[] Binders, BigInteger Rounded, bool MinimumIsZero) Floor(
        (string Name, BigInteger N, BigInteger D)[] terms, int lot)
    {
        if (terms.Length == 0 || lot <= 0 || terms.Any(t => t.N.Sign < 0 || t.D.Sign <= 0))
            throw new ArgumentOutOfRangeException(nameof(terms));
        var best = terms[0];
        foreach (var t in terms)
            if (t.N * best.D < best.N * t.D)
                best = t;
        var binders = terms.Where(t => t.N * best.D == best.N * t.D).Select(t => t.Name).ToArray();
        var rounded = best.N / (best.D * lot) * lot;
        return (binders, rounded, best.N.IsZero);
    }
}
