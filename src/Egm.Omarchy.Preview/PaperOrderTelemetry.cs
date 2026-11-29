using System.Collections.Immutable;
using System.Globalization;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed class PaperOrderTelemetry(ImmutableArray<PaperOrderTelemetry.Bound> rows)
{
    internal const string RunId = "687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747";
    internal const string Epoch = "incremental-fixture-epoch";
    private const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioSha = "0fb493122bcc9971cacc66d0e440ec73ee4ef66d58633b7c95df577ad09ecfee";
    private const string PolicySha = "8b4e382ce4167b5488b0a19e7f38fe02298396896d01cdf4a15f583fdebff057";
    private const string RiskSha = "86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025";
    private const string ReceiptSha = "f4ac01aa8658e0adf29bbb2a243ce3d8e4ddff9aecdd131ee565981fa6630807";
    private const int ReceiptSize = 12_894;
    private const int EndRevision = 12;

    private sealed record Receipt(int SchemaVersion, string Kind, string Instrument, string QuoteSha256,
        string ScenarioSha256, string PolicySha256, string RiskSha256, Row[] Rows);
    private sealed record Row(string SnapshotBase64, Working? WorkingOrder, FillDelta? AppliedFill);
    internal sealed record Working(string OrderId, string Side, int Original, int Filled, int Canceled,
        int Outstanding, string Lifecycle, bool CancelPending);
    internal sealed record FillDelta(string OrderId, string Side, int Units);
    internal sealed record Bound(SnapshotFrame Frame, Working? WorkingOrder, FillDelta? AppliedFill);

    internal static bool IsMode(string? mode) => mode is "--native-paper-order-telemetry-plan" or "--gtk-paper-order-telemetry";

    internal static int Run(string[] args)
    {
        if (args.Length != 4 ||
            !int.TryParse(args[1], NumberStyles.None, CultureInfo.InvariantCulture, out int first) ||
            !int.TryParse(args[2], NumberStyles.None, CultureInfo.InvariantCulture, out int second))
            return 1;
        // Preserve the ordinary local pipe safety boundary: no diagnostic
        // before descriptor ownership is checked, and no reader until receipt preflight.
        NativeReattachFeed feed;
        try { feed = new(RunId, Epoch, first, second); }
        catch (Exception) { return 1; }
        using var owned = feed;
        try
        {
            var sealedTelemetry = Capture(args[3]);
            return args[0] == "--gtk-paper-order-telemetry"
                ? GtkDesktop.RunPaperOrderTelemetry(sealedTelemetry, feed)
                : CurrentStreamAdvisoryEntry.Observe(feed, sealedTelemetry.Build, Console.OpenStandardOutput());
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
            or InvalidOperationException or ArgumentException or OverflowException or FormatException)
        {
            Console.Error.WriteLine("Sealed synthetic paper order telemetry could not be verified or shown. No trading controls.");
            return 1;
        }
    }

    internal static PaperOrderTelemetry Capture(string path)
    {
        using var input = PinnedAdvisoryFile.Open(path, ReceiptSize);
        var bytes = new byte[ReceiptSize];
        input.ReadExactly(bytes);
        Require(input.ReadByte() == -1 && bytes[^1] == (byte)'\n' && SnapshotCodec.Hash(bytes) == ReceiptSha);
        var receipt = JsonSerializer.Deserialize<Receipt>(bytes, SnapshotCodec.Json);
        Require(receipt is { SchemaVersion: 1, Kind: "sealedSyntheticPaperOrderTelemetry", Instrument: "DEMO",
            QuoteSha256: QuoteSha, ScenarioSha256: ScenarioSha, PolicySha256: PolicySha, RiskSha256: RiskSha,
            Rows.Length: EndRevision + 1 });
        var values = ImmutableArray.CreateBuilder<Bound>(EndRevision + 1);
        for (int index = 0; index <= EndRevision; index++)
        {
            var row = receipt!.Rows[index] ?? throw new InvalidDataException("Missing telemetry row.");
            Require(row.SnapshotBase64.Length is >= 1 and <= ((SnapshotCodec.ByteLimit + 2) / 3) * 4);
            byte[] wire = Convert.FromBase64String(row.SnapshotBase64);
            var frame = SnapshotCodec.Decode(wire);
            Require(Convert.ToBase64String(wire) == row.SnapshotBase64 && wire.AsSpan().SequenceEqual(SnapshotCodec.Encode(frame.Snapshot)));
            var state = frame.Snapshot.State;
            var w = row.WorkingOrder;
            Require(frame.Snapshot.RunId == RunId && frame.Snapshot.Epoch == Epoch && frame.Snapshot.Revision == index &&
                state is { QuoteSha256: QuoteSha, ScenarioSha256: ScenarioSha, MaxPotentialUnits: 4 } &&
                state.Complete == (index == EndRevision) && state.WorkingOrderId == w?.OrderId &&
                state.ContingentBuyUnits == (w is { Side: "buy" } ? w.Outstanding : 0));
            Require(w is null || (SnapshotCodec.IsId(w.OrderId) && w.Side is "buy" or "sell" &&
                w.Filled >= 0 && w.Canceled == 0 && w.Outstanding > 0 && (long)w.Filled + w.Outstanding == w.Original &&
                w.Lifecycle == (w.Filled == 0 ? "open" : "partial") &&
                (w.Side == "buy" || w.Outstanding <= state.HeldUnits)));

            int before = values.Count == 0 ? 0 : values[^1].Frame.Snapshot.State.HeldUnits;
            var fill = row.AppliedFill;
            Require((fill is not null) == (index != EndRevision && state.LastAction is { Type: "fill", Outcome: "accepted" }));
            if (index == EndRevision)
                Require(w == values[^1].WorkingOrder && frame.Snapshot.State == values[^1].Frame.Snapshot.State with { Complete = true });
            if (fill is not null)
            {
                Require(values.Count > 0 && values[^1].WorkingOrder is { } prior && fill.OrderId == prior.OrderId &&
                    fill.Side == prior.Side && fill.Units > 0 && fill.Units <= prior.Outstanding &&
                    (long)before + (fill.Side == "buy" ? fill.Units : -(long)fill.Units) == state.HeldUnits);
            }
            else Require(before == state.HeldUnits);
            values.Add(new(frame, w, fill));
        }
        return new(values.MoveToImmutable());
    }

    internal NativeWindowPlan Build(NativeFeedUpdate captured)
    {
        var model = captured.Projection;
        var cursor = model.Cursor;
        var baseline = NativePresentation.Build(model, captured.EndReason);
        Bound? match = null;
        if (model.SelectedRunId == RunId && cursor.RunId == RunId && cursor.Epoch == Epoch &&
            cursor.Revision is int rev && rev >= 0 && rev < rows.Length &&
            rows[rev].Frame.SnapshotSha256 == cursor.SnapshotSha256 && rows[rev].Frame.Snapshot.State == model.State)
            match = rows[rev];

        const string scope = "DEMO · OFFLINE PAPER ORDER TELEMETRY\n" +
            "Sealed recording of one synthetic fixture branch only. The cursor does not attest current order or control state.\n" +
            "No market connection, broker reconciliation, or trading controls.\n\n";
        bool stale = cursor.Status == "staleLastKnown" || captured.EndReason is not null;
        string status;
        if (match is null)
            status = stale ? "Input not current. No matched recorded order or position details." :
                cursor.Status == "validatedSnapshot" ? "No sealed fixture recording matches this cursor. Order details unknown." :
                "Waiting for a verified local cursor. Order and position details unknown.";
        else if (stale)
            status = "STALE · No current order or position evidence.\nLast observed matching recorded fixture cursor only.\n" +
                (match.Frame.Snapshot.State.Complete ? "Last observed fixture replay was complete.\n" : "") + Body(match);
        else if (cursor.Status != "validatedSnapshot")
            status = "No confirmed paper cursor. Order and position details unknown.";
        else
            status = (match.Frame.Snapshot.State.Complete
                ? "Completed recorded fixture replay · terminal observation only.\n"
                : "Confirmed local cursor · matched sealed fixture recording.\n") + Body(match);

        return baseline with { InitialWindows = baseline.InitialWindows.Select(w =>
            w.Role == "paper" ? w with { Body = scope + status } : w).ToArray() };
    }

    private static string Body(Bound row)
    {
        var snap = row.Frame.Snapshot;
        var state = snap.State;
        var text = FormattableString.Invariant(
            $"Fixture revision: {snap.Revision}\nRecorded held units: {state.HeldUnits}\nRecorded buy reserve: {state.ContingentBuyUnits}");
        text += row.WorkingOrder is { } w ? FormattableString.Invariant(
            $"\nRecorded working order: {w.OrderId} · {w.Side}\nRecorded working leaves: {w.Outstanding}\nRecorded filled on this order: {w.Filled} of {w.Original}\nRecorded cancel pending: {(w.CancelPending ? "yes" : "no")}")
            : "\nRecorded working order: none at this fixture cut.";
        if (state.LastAction is { } last)
            text += FormattableString.Invariant($"\nRecorded last action: {last.Id} · {last.Type} · {last.Outcome}");
        if (row.AppliedFill is { } f)
            text += FormattableString.Invariant($"\nRecorded native fill on this action: {f.OrderId} · {f.Side} · {f.Units} units");
        return text;
    }

    private static void Require(bool condition)
    {
        if (!condition) throw new InvalidDataException("Wrong sealed fixture telemetry receipt.");
    }
}
