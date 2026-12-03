using System.Diagnostics;
using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed partial class PaperHourMode
{
    private const string NativeResults = "--native-paper-hour-strategy-results";
    private const string GtkResults = "--gtk-paper-hour-strategy-results";
    private const int HourReportLimit = 512 << 10, OwnerReportLimit = 128 << 10;
    private readonly Ownership? strategyResults;

    private PaperHourMode(HourReport hour, ReadOnlySpan<byte> owners) : this(hour)
        => strategyResults = DecodeOwners(owners);

    private static PaperHourMode CaptureStrategyResults(Stream input)
    {
        // Keep the original LF in each digest. A valid prefix cannot lead to
        // output: ReadAtLeast stops only at physical EOF or the rejection bound.
        const int pairLimit = HourReportLimit + OwnerReportLimit;
        var bytes = new byte[pairLimit+1];
        int size = input.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream:false);
        Require(size is > 2 and <= pairLimit);
        ReadOnlySpan<byte> pair = bytes.AsSpan(0,size);
        int first = pair.IndexOf((byte)'\n') + 1;
        Require(first is > 1 and <= HourReportLimit && first < pair.Length);
        var hour = pair[..first];
        var owners = pair[first..];
        Require(owners.Length is > 1 and <= OwnerReportLimit && owners.IndexOf((byte)'\n') == owners.Length-1 &&
            SnapshotCodec.Hash(hour) == ReportSha && SnapshotCodec.Hash(owners) == OwnerReportSha);
        return new(DecodeHour(hour), owners);
    }

    private static int RunStrategyResults(string[] args)
    {
        if (args.Length!=1) return 2;
        try
        {
            using var input = Console.OpenStandardInput();
            var ready = CaptureStrategyResults(input);
            if (args[0]==GtkResults) return GtkDesktop.RunPaperHour(ready);
            using var output = Console.OpenStandardOutput();
            var play = new HourPlayback();
            play.Restart(0);
            for (int cut=0; cut<=HourPlayback.Last; cut++)
            {
                if (cut!=0) Require(play.Tick(cut*Stopwatch.Frequency*5L));
                var paper = ready.View(play).InitialWindows.Single(w=>w.Role=="paper");
                global::Preview.Emit(new { cut=play.Index, status=play.Status, body=paper.Body },output);
            }
            return 0;
        }
        catch (Exception e) when (e is IOException or InvalidDataException or UnauthorizedAccessException or JsonException or
            InvalidOperationException or ArgumentException or OverflowException or DllNotFoundException or EntryPointNotFoundException)
        {
            Console.Error.WriteLine("Recorded Hour strategy results refused: expected exact paired native EOF evidence.");
            return 1;
        }
    }

    private string StrategyScoreboard(int cut)
    {
        if (strategyResults is null) return "";
        var owners = strategyResults.Cuts[cut].Owners;
        return "\n\nRecorded strategy P&L (synthetic quote units, not USD or account balances)\n"
            + Row("Momentum Watch",owners[0]) + "\n" + Row("Range Guard",owners[1])
            + "\nModeled fee: 0.01 per filled unit per side; no assumed exit fee.";

        static string Row(string name,OwnerFacts x) =>
            $"{name} | Realized {Amount(x.RealizedNetCents)} | Unrealized {Amount(x.UnrealizedCents)} | Total {Amount(x.TotalCents)}";

        static string Amount(long? cents) => cents is long n
            ? (n/100m).ToString("+0.00;-0.00;0.00",CultureInfo.InvariantCulture) : "unavailable";
    }
}

