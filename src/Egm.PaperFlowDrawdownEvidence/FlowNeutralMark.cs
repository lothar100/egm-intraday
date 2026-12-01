using System.Numerics;

namespace Egm.PaperValuation;

// One scale-agnostic exact observation; no authority, storage, time or quote selection.
internal readonly record struct FlowNeutralMark(BigInteger? Raw,BigInteger? Neutral,BigInteger High,BigInteger? Drop,bool ChangedHigh)
{
    internal static FlowNeutralMark At(BigInteger opening,BigInteger booked,BigInteger settled,int held,BigInteger? currentBid,BigInteger previousHigh)
    {
        BigInteger? trading=held==0?booked:booked+held*currentBid;
        BigInteger? raw=trading+opening+settled;
        BigInteger? neutral=raw-settled;
        bool changed=neutral is { } value && value>previousHigh;
        var high=changed?neutral!.Value:previousHigh;
        return new(raw,neutral,high,high-neutral,changed);
    }
}
