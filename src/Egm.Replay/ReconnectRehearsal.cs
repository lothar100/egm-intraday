using System.Text.Json;

namespace Egm.Replay;

internal static class ReconnectRehearsal
{
    internal static bool TryBoundary(string value, out DateTimeOffset boundary)
    {
        boundary = default;
        try
        {
            var token = JsonSerializer.SerializeToElement(value);
            if (!ExactInput.UtcHasExactTick(token)) return false;
            boundary = token.Deserialize<DateTimeOffset>(QuoteReplayReader.Json);
            return true;
        }
        catch (JsonException) { return false; }
    }

    internal static void Write(string beforePath, string afterPath, DateTimeOffset boundary, int age, Stream output)
    {
        var before = LoadSynthetic(beforePath);
        var after = LoadSynthetic(afterPath);
        if (before.Input.Source != after.Input.Source || before.Input.Instrument != after.Input.Instrument ||
            before.Input.CaptureId == after.Input.CaptureId)
            throw new InvalidDataException("Expected same source and instrument, with distinct capture IDs.");

        var lastBefore = before.Rows[^1].ReceivedAtUtc!.Value;
        var firstAfter = after.Rows[0].ReceivedAtUtc!.Value;
        if (!(lastBefore < boundary && boundary <= firstAfter))
            throw new InvalidDataException("Boundary must be after the last pre receipt and at or before the first post receipt.");

        var baseline = CaptureReadiness.Replay(before, age);
        var rows = ReadPost(after, boundary, age);
        var firstReady = rows.FirstOrDefault(row => row.Decision == "ready");
        if (firstReady is not null && firstReady.QuoteKind != QuoteKind.Snapshot)
            throw new InvalidDataException("Unexpected post-boundary readiness before a snapshot.");
        var report = new
        {
            schemaVersion = 1, kind = "syntheticReconnectRehearsal", before.Input.Source, before.Input.Instrument,
            boundaryAtUtc = boundary, maxQuoteAgeMs = age, durationUnit = "100nsTicks",
            before = new
            {
                before.Input.CaptureId, captureSha256 = before.Sha256, quoteCount = baseline.Length,
                lastReceiptAtUtc = lastBefore, lastDecision = baseline[^1].Result,
                anyReadyObserved = baseline.Any(x => x.EntryDataReady)
            },
            after = new
            {
                after.Input.CaptureId, captureSha256 = after.Sha256, quoteCount = after.Rows.Length,
                firstReceiptAtUtc = firstAfter, lastReceiptAtUtc = after.Rows[^1].ReceivedAtUtc,
                beforeToAfterReceiptTicks = (firstAfter - lastBefore).Ticks,
                boundaryToFirstReceiptTicks = (firstAfter - boundary).Ticks,
                boundaryToFirstReadyReceiptTicks = firstReady is null ? (long?)null : (firstReady.ReceivedAtUtc - boundary).Ticks,
                firstReadySnapshot = firstReady, lastDecision = rows[^1].Decision,
                delayedPreBoundaryCount = rows.Count(r => r.Decision == "preBoundarySourceEvent"),
                readyQuoteCount = rows.Count(r => r.Decision == "ready"),
                disposition = firstReady is null ? "noReadySnapshotObserved" : "firstReadySnapshotObserved",
                rows
            }
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static CaptureSnapshot LoadSynthetic(string path)
    {
        var snapshot = CaptureReadiness.Load(path);
        if (snapshot.Input.Origin != "syntheticStandIn" || snapshot.Input.Provenance.ReceiptClock != "syntheticUtc" ||
            CaptureReadiness.Blockers(snapshot).Length != 0)
            throw new InvalidDataException("Reconnect rehearsal requires a complete replay-eligible synthetic capture.");
        return snapshot;
    }

    private static PostRow[] ReadPost(CaptureSnapshot after, DateTimeOffset boundary, int age)
    {
        var rows = new PostRow[after.Rows.Length];
        var eligible = new List<int>();
        for (int i = 0; i < rows.Length; i++)
        {
            var q = after.Rows[i];
            if (q.EventAtUtc <= boundary)
                rows[i] = Post(i, q, q.EventAtUtc == boundary ? "atBoundarySourceEvent" : "preBoundarySourceEvent");
            else eligible.Add(i);
        }
        if (eligible.Count == 0) return rows;
        // Keep the original ordinal to expose exactly which rows did not reach the new gate.
        var reader = new QuoteReplayReader(age);
        foreach (var audit in reader.Read(eligible.Select(i => after.Input.Quotes[i].GetRawText())))
        {
            int ordinal = eligible[(int)audit.Line - 1];
            string decision = JsonNamingPolicy.CamelCase.ConvertName(audit.Result.ToString());
            rows[ordinal] = Post(ordinal, after.Rows[ordinal], decision);
        }
        return rows;
    }

    private static PostRow Post(int ordinal, CaptureQuote q, string decision) =>
        new(ordinal + 1, q.Sequence!.Value, q.Kind!.Value, q.EventAtUtc, q.ReceivedAtUtc!.Value, decision);

    private sealed record PostRow(int Line, long Sequence, QuoteKind QuoteKind, DateTimeOffset EventAtUtc,
        DateTimeOffset ReceivedAtUtc, string Decision);
}
