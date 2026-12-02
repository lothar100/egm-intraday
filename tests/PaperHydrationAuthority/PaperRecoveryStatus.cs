using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using static Egm.Replay.HydrationWire;

internal static partial class HydrationAuthority
{
    private const string RecoveryPlanKind = "syntheticPaperRecoveryViewPlan";
    private const string RecoveryR5 = "095c3833dc85f1a760d535704b5e1ae489c97d0e97b0f1f01fa05ba37fc1418b";
    private const string RecoveryR8 = "c8e30b6e6a4590e6633bb13eb26f4a3fa7fd8cfae5bec04e8c86f41ca83832a6";
    private const int RecoveryMaxReads = 7;

    private enum SavedRecoveryStatus { NoVerified, LastVerified, Verified }
    private enum RecoveryCancellation { Pending, Confirmed }
    private enum RecoveryQuoteStatus { NotRequested, SavedReadUnavailable, EvidenceUnavailable, SnapshotRequired, StaleQuote, Ready }

    private sealed record RecoveryRead(string Slot, int Generation, string QuoteRole);
    private sealed record RecoveryFill(string Id, string Order, string Side, int Units, int Cents);
    private sealed record RecoveryBook(int Generation, int Index, string Epoch, string? Predecessor,
        string RunId, string Owner, string Book, string Source, string Instrument, int Held, int Reserve,
        string? Working, PaperEntryControl Control, int FillCount, PaperOrder Order, RecoveryCancellation Cancellation,
        string CancelAction, RecoveryFill FirstFill, RecoveryFill SecondFill, StoredQuote Frontier)
    {
        internal bool WallCurrent => false;
        internal bool OperationalPermission => false;
    }

    private sealed record RecoveryCard(SavedRecoveryStatus Saved, RecoveryBook? Book, RecoveryQuoteStatus Quote);

    private static bool RecoveryInputFault(Exception exception) =>
        exception is IOException or InvalidDataException or JsonException or InvalidOperationException or
        ArgumentException or FormatException or OverflowException or UnauthorizedAccessException;

    private static RecoveryRead[] DecodeRecoveryPlan(byte[] raw)
    {
        Need(raw.Length is >= 2 and <= Limit && raw[^1] == (byte)'\n' &&
            Array.IndexOf(raw, (byte)'\n') == raw.Length - 1 &&
            raw.All(c => c == (byte)'\n' || c is >= 32 and <= 126));
        using var doc = JsonDocument.Parse(raw, new JsonDocumentOptions { MaxDepth = 4, AllowDuplicateProperties = false });
        var plan = doc.RootElement;
        Need(plan.ValueKind == JsonValueKind.Object &&
            plan.EnumerateObject().Select(x => x.Name).SequenceEqual(["schemaVersion", "kind", "runId", "reads"]));
        Need(plan.GetProperty("schemaVersion").GetRawText() == "1" &&
            plan.GetProperty("kind").GetString() == RecoveryPlanKind &&
            plan.GetProperty("runId").GetString() == HydrationWire.Run);
        var reads = plan.GetProperty("reads");
        Need(reads.ValueKind == JsonValueKind.Array && reads.GetArrayLength() is >= 1 and <= RecoveryMaxReads);
        var selected = new List<RecoveryRead>(reads.GetArrayLength());
        foreach (var rawRead in reads.EnumerateArray())
        {
            Need(rawRead.ValueKind == JsonValueKind.Array && rawRead.GetArrayLength() == 3);
            string? slot = rawRead[0].GetString(), quoteRole = rawRead[2].GetString();
            string generation = rawRead[1].GetRawText();
            Need(slot is "observed-r5" or "observed-r8" or "missing" or "mismatch" &&
                generation == (slot is "observed-r5" or "missing" ? "1" : "2") &&
                quoteRole is "none" or "updateOffer" or "staleSnapshotOffer" or "readySnapshotOffer" &&
                (generation == "1" || quoteRole == "none"));
            selected.Add(new(slot!, generation == "1" ? 1 : 2, quoteRole!));
        }
        var canonical = Wire(new { schemaVersion = 1, kind = RecoveryPlanKind, runId = HydrationWire.Run,
            reads = selected.Select(r => new object[] { r.Slot, r.Generation, r.QuoteRole }) });
        Need(raw.AsSpan().SequenceEqual(canonical));
        return selected.ToArray();
    }

    private static int RunRecoveryStatus(string[] args)
    {
        RecoveryRead[] plan;
        string root;
        try
        {
            Need(args.Length == 4);
            root = args[1];
            Canonical(root);
            Canonical(args[2]);
            plan = DecodeRecoveryPlan(PinnedSyntheticInput.Read(args[2], Limit, args[3], "paper recovery plan"));
        }
        catch (Exception e) when (RecoveryInputFault(e))
        {
            Console.Error.WriteLine("Synthetic paper recovery request declined.");
            return 2;
        }

        var cards = new List<RecoveryCard>(plan.Length);
        RecoveryBook? lastVerified = null;
        foreach (var request in plan)
        {
            var observed = ReadRecoveryBook(root, request);
            if (observed is null || lastVerified is { } prior && prior.Generation > observed.Generation)
            {
                cards.Add(new(lastVerified is null ? SavedRecoveryStatus.NoVerified : SavedRecoveryStatus.LastVerified,
                    lastVerified, RecoveryQuoteStatus.SavedReadUnavailable));
                continue;
            }
            lastVerified = observed;
            var quote = request.QuoteRole == "none" ? RecoveryQuoteStatus.NotRequested :
                ReadRecoveryQuote(root, request.QuoteRole, observed);
            cards.Add(new(SavedRecoveryStatus.Verified, observed, quote));
        }
        byte[] output = Encoding.UTF8.GetBytes(string.Join('\n', cards.Select((card, i) => FormatRecoveryCard(card, i + 1, plan.Length))));
        using var stream = Console.OpenStandardOutput();
        stream.Write(output);
        stream.Flush();
        return 0;
    }

    private static RecoveryBook? ReadRecoveryBook(string root, RecoveryRead request)
    {
        try
        {
            using var store = new StateStore(Path.Combine(root, request.Slot, "hydration-book"), readOnly: true);
            var bytes = store.ReadCommitted(request.Generation == 1 ? RecoveryR5 : RecoveryR8);
            var saved = ProjectRecoveryBook(Decode(bytes, request.Generation));
            return saved;
        }
        catch (Exception e) when (RecoveryInputFault(e))
        {
            return null;
        }
    }

    // No I/O or paper processor. Test the same typed lineage guard separately
    // from the fixed outer digest that protects ordinary recovery-status reads.
    private static RecoveryBook ProjectRecoveryBook(Head saved)
    {
        Need(saved.Generation switch
        {
            1 => saved.PredecessorSha256 is null,
            2 => saved.PredecessorSha256 == RecoveryR5,
            _ => false
        });
        var native = saved.Native;
        Need(native.Control == PaperEntryControl.Paused && saved.Fills.Length == 2
            && native.FillCount == saved.Fills.Length && native.Orders.Length == 1);
        var order = native.Orders[0];
        var pending = saved.Generation == 1;
        var cancellation = saved.Actions.Single(a => a.Outcome == "accepted" && a.Action.OrderId == order.OrderId &&
            a.Action.Type == (pending ? "requestCancel" : "confirmCancel"));
        Need(pending ? order is { CancelPending: true, Outstanding: > 0 } && native.WorkingId == order.OrderId :
            order is { CancelPending: false, Outstanding: 0, Canceled: > 0, Lifecycle: "canceled" } && native.WorkingId is null);
        static RecoveryFill FromFill(StoredFill fill) => new(fill.Id, fill.Order, fill.Side, fill.Units, fill.Cents);
        return new(saved.Generation, saved.Actions.Length, saved.AuthorityEpoch, saved.PredecessorSha256,
            HydrationWire.Run, HydrationWire.Owner, HydrationWire.Book, HydrationWire.Source, HydrationWire.Instrument,
            native.Position, native.Orders.Where(o => o.Side == "buy").Sum(o => o.Outstanding), native.WorkingId,
            native.Control, native.FillCount, order, pending ? RecoveryCancellation.Pending : RecoveryCancellation.Confirmed,
            cancellation.Action.Id, FromFill(saved.Fills[0]), FromFill(saved.Fills[1]), saved.Frontier);
    }

    private static RecoveryQuoteStatus ReadRecoveryQuote(string root, string quoteRole, RecoveryBook saved)
    {
        Need(saved.Generation == 1);
        try
        {
            string controls = Path.Combine(root, "quote-controls");
            _ = Read(controls, new("gate-comparison-enrollment.json", 805, ControlEnrollment));
            var role = Controls.Single(c => c.Market == quoteRole);
            var observed = RecoveryQuoteObservations(saved, Read(controls, role.Quotes), role.Count);
            return observed[^1].Audit.Result switch
            {
                QuoteResult.SnapshotRequired => RecoveryQuoteStatus.SnapshotRequired,
                QuoteResult.StaleQuote => RecoveryQuoteStatus.StaleQuote,
                QuoteResult.Ready => RecoveryQuoteStatus.Ready,
                _ => RecoveryQuoteStatus.EvidenceUnavailable
            };
        }
        catch (Exception e) when (RecoveryInputFault(e))
        {
            return RecoveryQuoteStatus.EvidenceUnavailable;
        }
    }

    // A fresh quote reader owns a fresh QuoteGate. This has no action offers
    // or paper owner; only complete quote observations leave the method.
    private static QuoteCut[] RecoveryQuoteObservations(RecoveryBook saved, byte[] raw, int count)
    {
        Need(saved.Generation == 1);
        var rows = QuoteRows(raw, count);
        var observed = new QuoteReplayReader(Age).Read(rows.Select(r => r.Raw)).ToArray();
        Need(observed.Length == rows.Length && observed.Select((a, i) =>
            a.Line == i + 1 && a.Quote.Source == saved.Source && a.Quote.Instrument == saved.Instrument &&
            a.Quote.Sequence > saved.Frontier.Sequence && a.Quote.EventAtUtc > saved.Frontier.Event &&
            a.Quote.ReceivedAtUtc > saved.Frontier.Received).All(valid => valid));
        return observed.Select((a, i) => new QuoteCut(a, rows[i].Pin)).ToArray();
    }

    private static string FormatRecoveryCard(RecoveryCard card, int number, int count)
    {
        static string F(FormattableString s) => s.ToString(CultureInfo.InvariantCulture);
        var book = card.Book;
        string saved = card.Saved switch
        {
            SavedRecoveryStatus.Verified when book is not null => F($"Verified saved paper book (r{book.Index})."),
            SavedRecoveryStatus.LastVerified when book is not null => F($"Saved paper book unavailable; showing last verified r{book.Index}."),
            _ => "No verified saved paper book."
        };
        string exposure = "Unknown.";
        if (book is not null)
        {
            string disposition = book.Cancellation == RecoveryCancellation.Pending ? "pending" : "confirmed";
            exposure = F($"{book.Held} held, {book.Reserve} reserved; cancellation {disposition} for {book.Order.OrderId} ({book.CancelAction}); {book.FillCount} fills.") +
                (book.Cancellation == RecoveryCancellation.Confirmed && book.Held > 0 ? " Position remains open." : "");
        }
        string control = book is null ? "Unknown." : "Paused. Historical paper state, not live authority.";
        string quote = card.Quote switch
        {
            RecoveryQuoteStatus.SnapshotRequired => "Waiting for a fresh snapshot.",
            RecoveryQuoteStatus.StaleQuote => "Fresh snapshot rejected: too old.",
            RecoveryQuoteStatus.Ready => "Quote check passed in this rehearsal; entries still paused.",
            RecoveryQuoteStatus.EvidenceUnavailable => "Requested quote evidence was not verified.",
            RecoveryQuoteStatus.SavedReadUnavailable => "Not checked because the requested saved book was not verified.",
            _ => "Fresh quote not verified."
        };
        return F($"Paper recovery · synthetic rehearsal [{number}/{count}]\nSaved book: {saved}\nPaper exposure: {exposure}\nEntry control: {control}\nQuote check: {quote}\n");
    }
}
