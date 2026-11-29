using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal static class RecordedWatchlistPresentation
{
    private const string CutFormat = "yyyy-MM-dd'T'HH:mm:ss.fffffff'Z'";
    private const int NativeMaxQuoteAgeMs = 250;
    private const int MaxSourceAgeTicks = 32, MaxReceiptAgeTicks = 20;
    private static readonly DateTimeOffset Base = new(2026, 2, 3, 12, 0, 0, TimeSpan.Zero);
    private static readonly TapePin A = new("DEMO_A", "quote-a", 8,
        "b853b544234e24d3160767946d88e8b8b56ed3d4e1fb85048058ba7c6b9ad86d",
        1149, "5b492d3a01e9d83e1feeb0b64ec4910bd8ce20ddeeb76c0d3c4d15d73832c492",
        1291, "6865240ed24bfc66974a3f988ccca0c5a800a568b1178aded92f2281bdb6d95e");
    private static readonly TapePin B = new("DEMO_B", "quote-b", 6,
        "4417b5b19bb4892667589bb857163f5f329903cb7fec0468f05d07ac6d5f6d79",
        900, "8b69bc0e4c0ff9ac5a15c2ac2a6044aec7504665317593b4acbafb5ae78ce483",
        1000, "64b44f9b56b1412ce44acfaf1349185a0090eb6b53eae05f1966315f67144bd8");

    private sealed record TapePin(string Instrument, string Source, int Rows, string TapeSha,
        int ReceiptSize, string ReceiptSha, int ClockSize, string ClockSha);
    private sealed record Tape(RecordedQuoteReceipt Receipt, RecordedQuoteClock Clock);
    private sealed record Physical(int Line, long Sequence, DateTimeOffset ReceivedAtUtc, string NativeVerdict);
    private sealed record Effective(int Line, long Sequence, DateTimeOffset EventAtUtc, DateTimeOffset ReceivedAtUtc,
        string NativeVerdict, long SourceAgeTicks, long ReceiptAgeTicks, bool SourceWithinCutLimit, bool ReceiptWithinCutLimit);
    private sealed record Row(string Instrument, string Source, string Status, int VisiblePhysicalRows,
        Physical? LatestPhysical, Effective? LatestEffective, decimal? Bid, decimal? Ask, decimal? Spread);
    private sealed record Plan(int SchemaVersion, string Kind, string CutAtUtc, string CutBasis,
        bool SyntheticOnly, bool ControlsAvailable, bool LiveAvailable, bool CrossSourceOrderingInferred,
        int NativeMaxQuoteAgeMs, int MaxSourceAgeTicks, int MaxReceiptAgeTicks, Row[] Rows, NativeWindow[] InitialWindows);

    internal static bool IsMode(string? mode) => mode is "--native-recorded-watchlist-plan" or "--gtk-recorded-watchlist";

    internal static int Run(string[] args)
    {
        if (args is not [_, _, _, _, _, _])
        {
            Console.Error.WriteLine("Usage: Egm.Omarchy.Preview --native-recorded-watchlist-plan|--gtk-recorded-watchlist <fixture-utc-cut> <A-receipt> <A-clock> <B-receipt> <B-clock>");
            return 2;
        }
        try
        {
            if (!DateTimeOffset.TryParseExact(args[1], CutFormat, CultureInfo.InvariantCulture,
                    DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var cut) ||
                cut < Base || cut > Base.AddTicks(180) || !string.Equals(args[1], ClockText(cut), StringComparison.Ordinal))
                throw Refuse();
            var a = Capture(A, args[2], args[3]);
            var b = Capture(B, args[4], args[5]);
            var plan = Project(cut, a, b);
            if (args[0] == "--gtk-recorded-watchlist")
                return GtkDesktop.Run(plan.InitialWindows);
            global::Preview.Emit(plan, Console.OpenStandardOutput());
            return 0;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
            or InvalidOperationException or ArgumentException or ArithmeticException or FormatException)
        {
            Console.Error.WriteLine("The exact recorded synthetic Watchlist cut could not be verified or shown.");
            return 1;
        }
    }

    private static Tape Capture(TapePin pin, string receiptPath, string clockPath)
    {
        var receipt = RecordedQuoteReceiptCodec.Decode(Read(receiptPath, pin.ReceiptSize), pin.ReceiptSha);
        var clock = RecordedQuoteClockCodec.Decode(Read(clockPath, pin.ClockSize), pin.ClockSha, receipt, pin.ReceiptSha);
        if (receipt.Instrument != pin.Instrument || receipt.Source != pin.Source || receipt.QuoteSha256 != pin.TapeSha ||
            receipt.MaxQuoteAgeMs != NativeMaxQuoteAgeMs || receipt.Rows.Length != pin.Rows)
            throw Refuse();
        return new(receipt, clock);
    }

    private static byte[] Read(string path, int size)
    {
        using var file = PinnedAdvisoryFile.Open(path, size);
        var bytes = new byte[size + 1];
        if (file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false) != size)
            throw Refuse();
        return bytes[..size];
    }

    private static Plan Project(DateTimeOffset cut, Tape a, Tape b)
    {
        Row[] rows = [AtCut(cut, a), AtCut(cut, b)];
        const string basis = "includeEntirePerTapeLocalReceiptBucketAtCut";
        var window = new NativeWindow("recordedWatchlist", "EGM | Watchlist | HISTORICAL",
            680, 390, Text(cut, rows), Scrollable: true, MenuLabel: "Watchlist");
        return new(1, "omarchyRecordedWatchlistPlan", ClockText(cut), basis, true, false, false, false,
            NativeMaxQuoteAgeMs, MaxSourceAgeTicks, MaxReceiptAgeTicks, rows, [window]);
    }

    private static Row AtCut(DateTimeOffset cut, Tape tape)
    {
        RecordedQuoteRow? lastPhysical = null, effective = null;
        foreach (var row in tape.Receipt.Rows)
        {
            // Within each tape the entire equal-receipt bucket belongs to this
            // cut. Array order is already the verified native physical order.
            if (row.ReceivedAtUtc > cut) break;
            lastPhysical = row;
            if (row.Result is not ("duplicate" or "outOfOrder")) effective = row;
        }

        Physical? physical = lastPhysical is null ? null :
            new(lastPhysical.Line, lastPhysical.Sequence, lastPhysical.ReceivedAtUtc, lastPhysical.Result);
        if (effective is null)
            return new(tape.Receipt.Instrument, tape.Receipt.Source, "noEffectiveObservation",
                physical?.Line ?? 0, physical, null, null, null, null);
        var clock = tape.Clock.Rows[effective.Line - 1];
        long sourceAge = (cut - clock.EventAtUtc).Ticks, receiptAge = (cut - clock.ReceivedAtUtc).Ticks;
        var dominant = new Effective(effective.Line, effective.Sequence, clock.EventAtUtc, clock.ReceivedAtUtc,
            effective.Result, sourceAge, receiptAge, sourceAge is >= 0 and <= MaxSourceAgeTicks,
            receiptAge is >= 0 and <= MaxReceiptAgeTicks);
        string status = effective.Result != "ready" ? "nativeQuoteBlocked" :
            !dominant.SourceWithinCutLimit && !dominant.ReceiptWithinCutLimit ? "sourceAndReceiptStaleAtCut" :
            !dominant.SourceWithinCutLimit ? "sourceStaleAtCut" :
            !dominant.ReceiptWithinCutLimit ? "receiptStaleAtCut" : "readyAtFixtureCut";
        bool ready = status == "readyAtFixtureCut";
        return new(tape.Receipt.Instrument, tape.Receipt.Source, status, physical!.Line, physical, dominant,
            ready ? effective.Bid : null, ready ? effective.Ask : null, ready ? effective.Ask - effective.Bid : null);
    }

    private static string Text(DateTimeOffset cut, Row[] rows)
    {
        var text = new StringBuilder("WATCHLIST · RECORDED SYNTHETIC DATA ONLY\n");
        text.Append("One local receipt cut: ").Append(ClockText(cut)).Append('\n');
        text.Append("Physical ordering applies separately within each recording. No live prices, trading controls, or shared sequencing.\n");
        text.Append(CultureInfo.InvariantCulture,
            $"Fixture cut ages: source ≤ {MaxSourceAgeTicks}, receipt ≤ {MaxReceiptAgeTicks} (100 ns ticks). Native gate at receipt: {NativeMaxQuoteAgeMs} ms.\n");
        foreach (var row in rows)
        {
            text.Append(CultureInfo.InvariantCulture, $"\n{row.Instrument} · {row.Source}\n");
            string display = row.Status switch
            {
                "readyAtFixtureCut" => "Ready in this recording",
                "nativeQuoteBlocked" => "Native gate blocked: " + row.LatestEffective!.NativeVerdict,
                "sourceAndReceiptStaleAtCut" => "Source and receipt both stale at this cut",
                "sourceStaleAtCut" => "Source stale at this cut",
                "receiptStaleAtCut" => "Receipt stale at this cut",
                _ => "No observed effective quote by this cut"
            };
            text.Append(display).Append('\n');
            if (row.Bid is { } bid)
                text.Append(CultureInfo.InvariantCulture, $"Bid {bid}   Ask {row.Ask}   Spread {row.Spread}\n");
            else text.Append("Bid, ask and spread unavailable.\n");
            if (row.LatestEffective is { } q)
            {
                text.Append(CultureInfo.InvariantCulture, $"Native effective row #{q.Line} · sequence {q.Sequence}\n");
                text.Append("Event ").Append(ClockText(q.EventAtUtc)).Append(" · received ")
                    .Append(ClockText(q.ReceivedAtUtc)).Append('\n');
                text.Append(CultureInfo.InvariantCulture, $"Source age {q.SourceAgeTicks} · receipt age {q.ReceiptAgeTicks} ticks.\n");
            }
            if (row.LatestPhysical is { } p && p.Line != row.LatestEffective?.Line)
                text.Append(CultureInfo.InvariantCulture, $"Last physical row #{p.Line}: {p.NativeVerdict}. Did not refresh this observation.\n");
        }
        return text.ToString();
    }

    private static string ClockText(DateTimeOffset clock) => clock.ToString(CutFormat, CultureInfo.InvariantCulture);
    private static InvalidDataException Refuse() => new("Wrong sealed recorded Watchlist fixture.");
}
