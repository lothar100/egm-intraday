using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal sealed record StudyInput(int SchemaVersion, StudySession?[] Sessions);
internal sealed record StudySession(string Id, string Split, DateTimeOffset StartAtUtc, JsonElement[] Quotes);

internal static class StrategyStudy
{
    private const string Protocol = "synthetic-strategy-v1";
    private const string ProtocolSha256 = "e260a8dbbc9d8cd593b1fa7eca54214dd72e7baa1684a300a36f853a1976f634";
    private const int QuoteAgeMs = 250;
    private const decimal Fee = 0.01m;
    private const decimal Slippage = 0.01m;
    private const decimal TrailingThreshold = 0.04m;
    private static readonly string[] Arms = ["noTrade", "fixedEntry", "trailingBid"];

    internal static void Write(string path, Stream output)
    {
        var bytes = PaperScenario.ReadBounded(path, "studyByteLimit");
        using var document = JsonDocument.Parse(bytes, new JsonDocumentOptions { AllowDuplicateProperties = false });
        var input = document.RootElement.Deserialize<StudyInput>(QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Sessions.Length: >= 2 and <= 32 })
            throw new InvalidDataException("Expected study schemaVersion 1 and 2 to 32 sessions.");
        var sessions = new List<SessionResult>(input.Sessions.Length);
        var ids = new HashSet<string>(StringComparer.Ordinal);
        DateTimeOffset? previousEnd = null;
        bool sawDev = false, sawEval = false;
        var rawSessions = document.RootElement.GetProperty("sessions");
        for (int i = 0; i < input.Sessions.Length; ++i)
        {
            var session = input.Sessions[i];
            if (session is null || session.Id.Length is < 1 or > 32 ||
                session.Id.Any(c => !char.IsAsciiLetterOrDigit(c) && c is not ('-' or '_')) || !ids.Add(session.Id))
                throw new InvalidDataException("Expected unique short ASCII study session IDs.");
            if (session.Split == "dev" && !sawEval) sawDev = true;
            else if (session.Split == "eval") sawEval = true;
            else throw new InvalidDataException("Expected dev sessions followed by eval sessions.");
            if (!ExactTick(rawSessions[i].GetProperty("startAtUtc")))
                throw new InvalidDataException($"Session {session.Id}: timestamp precision exceeds a 100 ns tick.");
            if (session.StartAtUtc < previousEnd || session.StartAtUtc > DateTimeOffset.MaxValue.AddSeconds(-15))
                throw new InvalidDataException($"Session {session.Id}: invalid or overlapping window.");
            if (session.Quotes.Length is < 1 or > 128)
                throw new InvalidDataException($"Session {session.Id}: require 1 to 128 quotes.");
            var end = session.StartAtUtc.AddSeconds(15);
            previousEnd = end;
            var audits = ReadSession(session, end);
            var arms = Arms.Select(arm => Simulate(arm, session.StartAtUtc, audits)).ToArray();
            sessions.Add(new(session.Id, session.Split, session.StartAtUtc, end, audits.Length,
                audits.Count(q => q.EntryDataReady), arms));
        }
        if (!sawDev || !sawEval)
            throw new InvalidDataException("Both dev and eval must be nonempty.");

        var totals = from split in new[] { "dev", "eval" }
                     from arm in Arms
                     let results = sessions.Where(s => s.Split == split).Select(s => s.Arms.Single(r => r.Arm == arm)).ToArray()
                     select Summarize(split, arm, results);
        var report = new
        {
            schemaVersion = 1, kind = "syntheticStrategyStudy", protocol = Protocol, protocolSha256 = ProtocolSha256,
            inputSha256 = Convert.ToHexStringLower(SHA256.HashData(bytes)),
            syntheticOnly = true, quoteAgeMs = QuoteAgeMs, feePerFill = Fee, slippagePerFill = Slippage,
            sessions, totals = totals.ToArray()
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static QuoteAudit[] ReadSession(StudySession session, DateTimeOffset end)
    {
        var reader = new QuoteReplayReader(QuoteAgeMs);
        try
        {
            return reader.Read(session.Quotes.Select(q => q.GetRawText())).Select(audit =>
            {
                var q = audit.Quote;
                if (q.Source != "synthetic-strategy" || q.Instrument != "DEMO")
                    throw new InvalidDataException("Only synthetic-strategy / DEMO is supported.");
                if (audit.Line == 1 && q.Kind != QuoteKind.Snapshot)
                    throw new InvalidDataException("Session must begin with a snapshot.");
                if (q.ReceivedAtUtc < session.StartAtUtc || q.ReceivedAtUtc >= end ||
                    q.EventAtUtc < session.StartAtUtc || q.EventAtUtc >= end)
                    throw new InvalidDataException("Quote outside its half-open session window.");
                var raw = session.Quotes[checked((int)audit.Line - 1)];
                if (!ExactTick(raw.GetProperty("eventAtUtc")) || !ExactTick(raw.GetProperty("receivedAtUtc")))
                    throw new InvalidDataException("Timestamp precision exceeds a 100 ns tick.");
                if (!StudyPrice(q.Bid, raw.GetProperty("bid")) || !StudyPrice(q.Ask, raw.GetProperty("ask")))
                    throw new InvalidDataException("Unsupported study price; positive values must be penny ticks at most 10000.");
                return audit;
            }).ToArray();
        }
        catch (Exception e) when (e is JsonException or InvalidOperationException or InvalidDataException)
        {
            throw new InvalidDataException($"Session {session.Id}, quote line {reader.LineNumber}: {e.Message}", e);
        }
    }

    private static bool ExactTick(JsonElement token)
    {
        // The shared input converter validates ISO 8601 UTC but DateTimeOffset can truncate
        // extra precision. This study must not silently move an event across a boundary.
        var text = token.GetString().AsSpan();
        int point = text.IndexOf('.');
        if (point < 0) return true;
        for (int i = point + 8; i < text.Length && char.IsAsciiDigit(text[i]); ++i)
            if (text[i] != '0') return false;
        return true;
    }

    private static bool StudyPrice(decimal price, JsonElement token)
    {
        ReadOnlySpan<char> raw = token.GetRawText().AsSpan();
        if (raw[0] == '-') return true; // The existing gate blocks every nonpositive price.
        if (price > 10000) return false;
        int exponentStart = raw.IndexOfAny('e', 'E');
        var digits = exponentStart < 0 ? raw : raw[..exponentStart];
        int point = digits.IndexOf('.');
        int fraction = point < 0 ? 0 : digits.Length - point - 1;
        int trailing = 0;
        for (int i = digits.Length - 1; i >= 0; --i)
        {
            if (digits[i] == '0') { trailing++; continue; }
            if (digits[i] == '.') continue;
            // Check the original token. Decimal JSON decoding can otherwise round a sub-cent
            // fraction before this domain check, even when the rounded value looks exact.
            int exponent = 0;
            if (exponentStart >= 0 && !int.TryParse(raw[(exponentStart + 1)..],
                NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out exponent))
                return false;
            return (long)fraction - exponent - trailing <= 2;
        }
        return true;
    }

    private static ArmResult Simulate(string arm, DateTimeOffset start, QuoteAudit[] audits)
    {
        Signal? intent = null;
        Fill? entry = null, exit = null;
        DateTimeOffset? exitTarget = null;
        var history = new Queue<decimal>(3);
        var marks = new List<Mark>();
        decimal peak = 0, drawdown = 0;
        foreach (var a in audits)
        {
            if (arm == "noTrade" || exit is not null) break;
            var q = a.Quote;
            if (!a.EntryDataReady)
            {
                history.Clear();
                continue;
            }

            if (entry is not null)
            {
                if (q.Bid <= Slippage) continue;
                if (q.EventAtUtc > exitTarget!.Value && q.ReceivedAtUtc <= exitTarget.Value.AddSeconds(3))
                    exit = FillAt(a, q.Bid, buy: false);
            }
            else if (intent is not null)
            {
                if (q.EventAtUtc <= intent.ReceivedAtUtc || q.ReceivedAtUtc > intent.ReceivedAtUtc.AddSeconds(2))
                    continue;
                entry = FillAt(a, q.Ask, buy: true);
                exitTarget = q.ReceivedAtUtc.AddSeconds(4);
                if (q.Bid <= Slippage) continue;
            }
            else
            {
                if (history.Count == 3) history.Dequeue();
                history.Enqueue(q.Bid);
                if (q.ReceivedAtUtc >= start.AddSeconds(2) && q.ReceivedAtUtc <= start.AddSeconds(5) &&
                    (arm == "fixedEntry" || (history.Count == 3 && q.Bid - history.Peek() >= TrailingThreshold)))
                    intent = new(a.Line, q.EventAtUtc, q.ReceivedAtUtc, q.Bid);
                continue; // An intent never consumes the quote that produced it.
            }

            decimal liquidationNet = (exit?.Price ?? (q.Bid - Slippage)) - Fee - entry.Price - entry.Fee;
            peak = Math.Max(peak, liquidationNet);
            drawdown = Math.Max(drawdown, peak - liquidationNet);
            marks.Add(new(a.Line, q.ReceivedAtUtc, liquidationNet));
        }

        decimal cash = (exit is null ? 0 : exit.Price - exit.Fee) - (entry is null ? 0 : entry.Price + entry.Fee);
        int fills = (entry is null ? 0 : 1) + (exit is null ? 0 : 1);
        bool open = entry is not null && exit is null;
        return new(arm, intent, entry, exitTarget, exit, fills, entry is null ? 0 : 1, open ? 1 : 0,
            cash, Fee * fills, Slippage * fills, exit is null ? 0 : cash, open ? null : cash,
            drawdown, marks.ToArray(), marks.LastOrDefault());
    }

    private static Fill FillAt(QuoteAudit a, decimal quotedSide, bool buy) =>
        new(a.Line, a.Quote.EventAtUtc, a.Quote.ReceivedAtUtc, quotedSide, quotedSide + (buy ? Slippage : -Slippage), Fee);

    private static object Summarize(string split, string arm, ArmResult[] results)
    {
        int resolved = results.Count(r => r.ResolvedNet.HasValue);
        decimal subtotal = results.Sum(r => r.ResolvedNet ?? 0);
        return new
        {
            split, arm, sessionCount = results.Length, attempts = results.Count(r => r.Intent is not null),
            entries = results.Count(r => r.Entry is not null), exits = results.Count(r => r.Exit is not null),
            resolvedSessions = resolved, unresolvedSessions = results.Length - resolved, resolvedOnlySubtotal = subtotal,
            completeNet = resolved == results.Length ? (decimal?)subtotal : null,
            worstObservedDrawdown = results.Max(r => r.ObservedDrawdown), maxExposureUnits = results.Max(r => r.PeakExposureUnits)
        };
    }

    private sealed record SessionResult(string Id, string Split, DateTimeOffset StartAtUtc, DateTimeOffset EndAtUtc,
        int QuoteCount, int ReadyQuoteCount, ArmResult[] Arms);
    private sealed record Signal(long Line, DateTimeOffset EventAtUtc, DateTimeOffset ReceivedAtUtc, decimal Bid);
    private sealed record Fill(long Line, DateTimeOffset EventAtUtc, DateTimeOffset ReceivedAtUtc, decimal QuotedPrice,
        decimal Price, decimal Fee);
    private sealed record Mark(long Line, DateTimeOffset ReceivedAtUtc, decimal NetLiquidationPnl);
    private sealed record ArmResult(string Arm, Signal? Intent, Fill? Entry, DateTimeOffset? ExitTargetAtUtc, Fill? Exit,
        int FillCount, int PeakExposureUnits, int RemainingUnits, decimal CashMovement, decimal FeesPaid, decimal SlippagePaid,
        decimal RealizedNet, decimal? ResolvedNet, decimal ObservedDrawdown, Mark[] Marks, Mark? LastObservedMark);
}
