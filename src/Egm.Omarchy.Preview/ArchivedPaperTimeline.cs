using System.Text;
using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal sealed record ArchivedOrderState(string OrderId, string Side, int Original, int Filled, int Canceled,
    int Outstanding, string Lifecycle, bool CancelPending);
internal sealed record ArchivedOrderAction(int ActionIndex, long QuoteLine, string ActionType, string Id, string OrderId,
    string? RequestedSide, int? RequestedUnits, string Outcome, string? Reason, int? OriginalActionIndex,
    string QuoteGate, int HeldUnitsAfter, RecapFill? SimulatedFill, ArchivedOrderState? OrderAfter);
internal sealed record VerifiedPaperArchive(string ManifestSha256, string FixtureCase, string RecapSha256,
    string ReceiptSha256, IReadOnlyDictionary<string, string> RecordedBuildSha256,
    PaperRecap Recap, ArchivedOrderAction[] Timeline);

internal static class ArchivedPaperTimeline
{
    private const string LedgerName = "paper-ledger.jsonl";
    private const string ReceiptName = "ledger-verification.json";
    private const string RecapName = "paper-recap.json";
    private const int LedgerLimit = 8 * 1024 * 1024;
    private static readonly string[] MemberNames = [LedgerName, ReceiptName, RecapName];
    private static readonly string[] BuildNames =
        ["Egm.Replay.dll", "Egm.Snapshot.dll", "Egm.Replay.deps.json", "Egm.Replay.runtimeconfig.json"];

    private sealed record Artifact(int ByteCount, string Sha256);
    private sealed record Manifest(int SchemaVersion, string Kind, string Case, string Status, string Verification,
        int MaxQuoteAgeMs, string QuoteSha256, string ReproductionScenarioSha256,
        Dictionary<string, string> BuildSha256, Dictionary<string, Artifact> Artifacts);
    private sealed record VerificationReceipt(int SchemaVersion, string Kind, string LedgerSha256, int ByteCount);
    private sealed record LedgerFill(string Id, string OrderId, string Side, int Units, decimal Price);
    private sealed record LedgerAction(int SchemaVersion, string Kind, int Index, long Line, string QuoteResult,
        string Type, string Id, string OrderId, string? Side, int? Units, string Outcome, string? Reason,
        int? OriginalIndex, LedgerFill? Fill, ArchivedOrderState? Order, int Position);
    private sealed record LedgerEnd(int SchemaVersion, string Kind, int Index, string QuoteSha256, int MaxQuoteAgeMs,
        int QuoteCount, int ActionCount, int FillCount, int Position, string? WorkingOrderId, ArchivedOrderState[] Orders);

    internal static VerifiedPaperArchive Read(string directory, string expectedSha256)
    {
        Require(SnapshotCodec.IsDigest(expectedSha256), "Expected the manifest SHA-256 from the archive handoff.");
        var dir = new DirectoryInfo(directory);
        Require(dir.Exists && (dir.Attributes & FileAttributes.ReparsePoint) == 0, "Expected a local archive directory.");
        var manifestBytes = FileBytes(dir, "archive-manifest.json", 8192);
        Require(SnapshotCodec.Hash(manifestBytes) == expectedSha256, "Paper archive manifest does not match the expected SHA-256.");
        var m = Read<Manifest>(manifestBytes, "Invalid archive manifest shape.");
        Require(m.SchemaVersion == 1 && m.Kind == "offlineSyntheticPaperArchive" && m.Case is "flat" or "open" &&
            m.Status == "endedNotCurrent" && m.Verification == "byteExactReplay" && m.MaxQuoteAgeMs == 250 &&
            SnapshotCodec.IsDigest(m.QuoteSha256) && SnapshotCodec.IsDigest(m.ReproductionScenarioSha256) &&
            m.BuildSha256.Keys.SequenceEqual(BuildNames) && m.BuildSha256.Values.All(hash =>
                hash is not null && SnapshotCodec.IsDigest(hash)) && m.Artifacts.Keys.SequenceEqual(MemberNames),
            "Invalid archive manifest shape.");
        byte[] ledger = Member(dir, LedgerName, m.Artifacts[LedgerName], LedgerLimit);
        byte[] receipt = Member(dir, ReceiptName, m.Artifacts[ReceiptName], 4096);
        byte[] recap = Member(dir, RecapName, m.Artifacts[RecapName], PaperRecapCodec.ByteLimit);

        var source = Read<VerificationReceipt>(receipt, "Invalid archive verification receipt shape.");
        Require(source.SchemaVersion == 1 && source.Kind == "ledgerVerified" &&
            source.LedgerSha256 == m.Artifacts[LedgerName].Sha256 && source.ByteCount == ledger.Length,
            "Archive verification receipt does not match its saved ledger.");
        var recapHash = m.Artifacts[RecapName].Sha256;
        var r = PaperRecapCodec.Decode(recap, recapHash);
        Require(r.LedgerSha256 == source.LedgerSha256 && r.LedgerByteCount == source.ByteCount &&
            r.QuoteSha256 == m.QuoteSha256 && r.ReproductionScenarioSha256 == m.ReproductionScenarioSha256 &&
            r.MaxQuoteAgeMs == m.MaxQuoteAgeMs, "Archive recap does not match its manifest and verification receipt.");
        return new(expectedSha256, m.Case, recapHash, m.Artifacts[ReceiptName].Sha256,
            m.BuildSha256, r, ReadTimeline(ledger, r));
    }

    internal static object Present(VerifiedPaperArchive archive) => new
    {
        schemaVersion = 1, kind = "omarchyArchivedPaperLifecycle", status = "endedNotCurrent", readOnly = true,
        controlsAvailable = false, liveAvailable = false, archiveManifestSha256 = archive.ManifestSha256,
        fixtureCase = archive.FixtureCase, artifactCheck = "matchedExpectedManifestAndAllThreeMemberDigests",
        note = "The client checks these saved artifacts; it does not reproduce the ledger or authenticate the sender.",
        session = ArchivedPaperPresentation.Present(archive.Recap, archive.RecapSha256),
        timeline = archive.Timeline
    };

    private static ArchivedOrderAction[] ReadTimeline(byte[] bytes, PaperRecap r)
    {
        Require(bytes[^1] == (byte)'\n' && !bytes.AsSpan().Contains((byte)'\r'), "Expected an LF-terminated archive ledger.");
        var rows = new List<ArchivedOrderAction>(r.ActionCount);
        var fills = new List<RecapFill>(r.Fills.Length);
        var rejects = new List<RecapRejection>(r.Rejections.Length);
        var orderStates = new Dictionary<string, ArchivedOrderState>(StringComparer.Ordinal);
        var anchoredGates = new Dictionary<long, string>();
        var gates = r.QuoteGateCounts.ToDictionary(g => g.Reason, g => g.Count, StringComparer.Ordinal);
        var actions = new List<LedgerAction>(r.ActionCount);
        int position = 0;
        long previousQuote = 0;
        using var text = new StreamReader(new MemoryStream(bytes), new UTF8Encoding(false, true),
            detectEncodingFromByteOrderMarks: false);
        for (int i = 1; i <= r.ActionCount; i++)
        {
            var a = ReadLine<LedgerAction>(text, "Invalid archive ledger action shape.");
            Require(a.SchemaVersion == 1 && a.Kind == "action" && a.Index == i &&
                a.Line >= Math.Max(1, previousQuote) && a.Line <= r.QuoteCount && gates.ContainsKey(a.QuoteResult) &&
                (anchoredGates.TryAdd(a.Line, a.QuoteResult) || anchoredGates[a.Line] == a.QuoteResult) &&
                SnapshotCodec.IsId(a.Id) && SnapshotCodec.IsId(a.OrderId) &&
                a.Type is "submit" or "fill" or "requestCancel" or "confirmCancel" &&
                (a.Type == "submit" ? a.Side is "buy" or "sell" : a.Side is null) &&
                (a.Type is "submit" or "fill" ? a.Units is > 0 : a.Units is null) &&
                a.Outcome is "accepted" or "rejected" or "duplicate" &&
                (a.Outcome == "accepted" ? a.Reason is null : a.Reason is not null && SnapshotCodec.IsId(a.Reason)) &&
                ((a.Outcome == "accepted" && a.Type == "fill") == (a.Fill is not null)),
                "Invalid archive action order or shape.");
            if (a.Outcome == "duplicate")
            {
                Require(a.Reason == "duplicateId" && a.OriginalIndex is int original && original >= 1 && original < i,
                    "Invalid archive duplicate anchor.");
                var first = actions[a.OriginalIndex!.Value - 1];
                Require(first.Outcome != "duplicate" && first.Type == a.Type && first.Id == a.Id &&
                    first.OrderId == a.OrderId && first.Side == a.Side && first.Units == a.Units,
                    "Archive duplicate does not match its original action.");
            }
            else
                Require(a.OriginalIndex is null, "Unexpected archive duplicate anchor.");
            if (a.Order is { } o)
            {
                CheckOrder(o);
                Require(a.OrderId == o.OrderId, "Archive action names a different order.");
                if (a.Outcome == "accepted")
                {
                    CheckTransition(a, o, orderStates.GetValueOrDefault(a.OrderId));
                    orderStates[o.OrderId] = o;
                }
                else
                    Require(orderStates.GetValueOrDefault(a.OrderId) == o,
                        "Rejected or duplicate archive action changed order state.");
            }
            else
                Require(a.Outcome != "accepted" && !orderStates.ContainsKey(a.OrderId), "Missing archive order state.");
            RecapFill? displayedFill = null;
            if (a.Fill is { } f)
            {
                Require(a.QuoteResult == "ready" && a.Order is not null && f.Id == a.Id && f.OrderId == a.OrderId &&
                    f.Side == a.Order.Side && f.Units == a.Units && f.Price > 0, "Invalid archive fill.");
                position = checked(position + (f.Side == "buy" ? f.Units : -f.Units));
                displayedFill = new(i, a.Line, f.Id, f.OrderId, f.Side, f.Units, PaperMoney.Format(PaperMoney.Scaled(f.Price)));
                fills.Add(displayedFill);
            }
            Require(position == a.Position && position >= 0, "Archive action position does not match its fills.");
            if (a.Outcome == "rejected")
                rejects.Add(new(i, a.Line, a.Type, a.Reason!, a.QuoteResult));
            actions.Add(a);
            rows.Add(new(i, a.Line, a.Type, a.Id, a.OrderId, a.Side, a.Units, a.Outcome, a.Reason,
                a.OriginalIndex, a.QuoteResult, position, displayedFill, a.Order));
            previousQuote = a.Line;
        }
        var end = ReadLine<LedgerEnd>(text, "Invalid archive terminal ledger shape.");
        Require(text.ReadLine() is null && end.SchemaVersion == 1 && end.Kind == "complete" &&
            end.Index == r.ActionCount + 1 && end.QuoteSha256 == r.QuoteSha256 && end.QuoteCount == r.QuoteCount &&
            end.ActionCount == r.ActionCount && end.FillCount == r.Fills.Length && end.Position == r.PositionUnits &&
            end.MaxQuoteAgeMs == r.MaxQuoteAgeMs && position == r.PositionUnits && fills.SequenceEqual(r.Fills) &&
            rejects.SequenceEqual(r.Rejections) && anchoredGates.Values.GroupBy(g => g).All(g => g.Count() <= gates[g.Key]) &&
            end.Orders.Length == orderStates.Count &&
            end.Orders.SequenceEqual(orderStates.Values.OrderBy(o => o.OrderId, StringComparer.Ordinal)),
            "Archive terminal ledger does not match its recap or ordered actions.");

        var working = end.Orders.Where(o => o.Outstanding > 0).ToArray();
        Require(working.Length <= 1, "Archive terminal ledger names multiple working orders.");
        var w = working.SingleOrDefault();
        Require(end.WorkingOrderId == w?.OrderId &&
            r.WorkingOrder == (w is null ? null : new RecapWorkingOrder(w.OrderId, w.Side, w.Outstanding, w.CancelPending)),
            "Archive terminal working order does not match its recap.");
        return rows.ToArray();
    }

    private static void CheckOrder(ArchivedOrderState o)
    {
        Require(SnapshotCodec.IsId(o.OrderId) && o.Side is "buy" or "sell" && o.Original > 0 &&
            o.Filled >= 0 && o.Canceled >= 0 && o.Outstanding >= 0 && (long)o.Filled + o.Canceled + o.Outstanding == o.Original &&
            (!o.CancelPending || o.Outstanding > 0) && o.Lifecycle == (o.Outstanding > 0 ? (o.Filled > 0 ? "partial" : "open")
                : o.Canceled > 0 ? "canceled" : "filled"),
            "Invalid archive order quantities or lifecycle.");
    }

    // Check continuity of the recorded target-order states; this does not rerun order admission or read quotes.
    private static void CheckTransition(LedgerAction a, ArchivedOrderState after, ArchivedOrderState? before)
    {
        if (a.Type == "submit")
        {
            Require(before is null && a.QuoteResult == "ready" && after ==
                new ArchivedOrderState(a.OrderId, a.Side!, a.Units!.Value, 0, 0, a.Units.Value, "open", false),
                "Archive submitted order did not start clean or match its recorded request.");
            return;
        }
        Require(before is { Outstanding: > 0 }, "Archive action has no previous working target order.");
        var prior = before!;
        if (a.Type == "requestCancel")
        {
            Require(!prior.CancelPending && after == prior with { CancelPending = true },
                "Cancel request did not remain pending on the same outstanding order.");
            return;
        }
        if (a.Type == "confirmCancel")
        {
            Require(prior.CancelPending && after == prior with
            {
                Canceled = prior.Outstanding, Outstanding = 0, Lifecycle = "canceled", CancelPending = false
            }, "Cancel confirmation did not cancel the prior outstanding order.");
            return;
        }
        int qty = a.Units!.Value;
        Require(qty <= prior.Outstanding, "Archive fill exceeded its prior outstanding order.");
        int remaining = prior.Outstanding - qty;
        Require(after == prior with
        {
            Filled = prior.Filled + qty, Outstanding = remaining, Lifecycle = remaining == 0 ? "filled" : "partial",
            CancelPending = remaining > 0 && prior.CancelPending
        }, "Archive fill did not reconcile with its prior order state.");
    }

    private static T ReadLine<T>(StreamReader text, string diagnostic) where T : class
    {
        var line = text.ReadLine() ?? throw new InvalidDataException("Archive ledger is incomplete.");
        try
        {
            return JsonSerializer.Deserialize<T>(line, SnapshotCodec.Json) ?? throw new InvalidDataException(diagnostic);
        }
        catch (JsonException error)
        {
            throw new InvalidDataException($"{diagnostic} {error.Message}", error);
        }
    }

    private static T Read<T>(byte[] bytes, string diagnostic) where T : class
    {
        Require(bytes[^1] == (byte)'\n' && bytes.AsSpan().Count((byte)'\n') == 1, "Expected a single archive JSON record.");
        T model;
        try
        {
            model = JsonSerializer.Deserialize<T>(bytes, SnapshotCodec.Json) ?? throw new InvalidDataException(diagnostic);
        }
        catch (JsonException error)
        {
            throw new InvalidDataException($"{diagnostic} {error.Message}", error);
        }
        Require(bytes.AsSpan(0, bytes.Length - 1).SequenceEqual(JsonSerializer.SerializeToUtf8Bytes(model, SnapshotCodec.Json)),
            "Expected a canonical archive JSON record.");
        return model;
    }

    private static byte[] Member(DirectoryInfo dir, string name, Artifact? item, int limit)
    {
        Require(item is not null && item.ByteCount > 0 && item.ByteCount <= limit && SnapshotCodec.IsDigest(item.Sha256),
            $"Invalid archive member bound for {name}.");
        var bytes = FileBytes(dir, name, item!.ByteCount);
        Require(bytes.Length == item.ByteCount && SnapshotCodec.Hash(bytes) == item.Sha256,
            $"Archive member digest or length mismatch for {name}.");
        return bytes;
    }

    private static byte[] FileBytes(DirectoryInfo dir, string name, int limit)
    {
        var path = Path.Combine(dir.FullName, name);
        var info = new FileInfo(path);
        Require((info.Attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint | FileAttributes.Device)) == 0,
            $"Expected an ordinary local archive file for {name}.");
        Require(info.Length > 0 && info.Length <= limit, $"Invalid archive member byte count for {name}.");
        using var file = File.OpenRead(path);
        Require(file.CanSeek, $"Expected a seekable local archive file for {name}.");
        var bytes = new byte[limit + 1];
        int n = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        Require(n is > 0 && n <= limit, $"Archive member byte limit or empty file for {name}.");
        return bytes[..n];
    }

    private static void Require(bool ok, string reason)
    {
        if (!ok) throw new InvalidDataException(reason);
    }
}
