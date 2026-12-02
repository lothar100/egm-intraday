namespace Egm.Omarchy.Preview;

// Proof-owned typed current Detail. This does not start an advice worker or expose an order action.
internal sealed class NativeShadowDetailSession(NativeReattachFeed owner, CurrentStreamAdvisory rules) : INativeFeed
{
    private int started, stopped;
    internal ShadowAdvisoryMailbox Mailbox { get; } = new(owner, rules);
    public NativeFeedUpdate Latest => owner.Latest;

    public void Start()
    {
        if (Volatile.Read(ref stopped) != 0 || Interlocked.Exchange(ref started, 1) != 0)
            throw new InvalidOperationException("A private Detail owner can only start once.");
        Mailbox.OpenInitial(0);
    }

    public void Stop()
    {
        if (Interlocked.Exchange(ref stopped, 1) == 0) owner.Stop();
    }

    internal ShadowView Read() => Mailbox.Read();

    internal static bool SamePresentation(ShadowView before, ShadowView after) =>
        before.NativeVersion == after.NativeVersion && before.Native.Cursor == after.Native.Cursor &&
        before.Status == after.Status && before.Detail.RecordedNativeRule == after.Detail.RecordedNativeRule &&
        before.Detail.StreamDetail == after.Detail.StreamDetail && before.Rows.SequenceEqual(after.Rows);

    internal static NativeWindow[] Windows(ShadowView view)
    {
        var detail = view.Detail.StreamDetail ?? throw new InvalidOperationException("Missing verified Detail.");
        string rule = view.Detail.RecordedNativeRule switch
        {
            { Disposition: "Block", Percent: 0 } => "Native paper unit cap · Block (0%).",
            { Disposition: "Pass", Percent: 100 } => "Native paper unit cap · Pass (100%).",
            { Disposition: "Not evaluated", Percent: null } => "Native paper unit cap · Not evaluated.",
            null => "Native paper unit cap · Unavailable for this cursor.",
            _ => throw new InvalidOperationException("Unexpected verified native cap verdict.")
        };
        var presented = view.Detail with
        {
            StreamDetail = detail with
            {
                Summary = "Synthetic Jev shadow advisory (offline)\n" +
                    "Authored fixture weights only. No Jev or provider call. Not used for orders.\n" +
                    detail.Summary + "\n" + rule
            }
        };
        return view.Native.InitialWindows.Select(w => w.Role == "detail" ? presented : w).ToArray();
    }
}
