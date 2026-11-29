using System.Runtime.CompilerServices;
using System.Text;
using System.Text.Json;
using Egm.Replay;
using Egm.Snapshot;

[assembly: InternalsVisibleTo("Egm.FlattenEvidence.Tests")]

namespace Egm.FlattenEvidence;

internal static class FlattenDossier
{
    private const string Domain = "egm-synthetic-flatten-evidence-v1";
    private const string Mode = "paper-fixture", Scope = "fixture-book", Instrument = "DEMO", Source = "synthetic";
    private const string CommandKind = "fixtureFlatten", OrderId = "S", Epoch = "incremental-fixture-epoch";
    private const string QuotePin = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioPin = "e5290663341b38470a7427c8e1c55a4abc8b3fc7a87bd2f5f40e5fb980788193";
    private const string PolicyPin = "ad5d6879f683adcafd8a92cf70ff18202e66ca10fb3faa85bc14d3bc9f6f4452";
    private const string TrustPin = "5fe53d1f337059faa7e77fc765c19f3066f90f60da75f70845f210e594a04086";
    private const string Run = "07e66f91c03eeb222cfe2c2695e39dcc5407ffb48be9e1aa9d2af6487addfbe8";
    private const string OpeningPin = "3c84aeb499523f480c2cce519228c0866b59c995d9b7b6316b428244d0831870";
    private const int QuoteAgeMs = 250, MaxFixtureUnits = 4, Held = 3, NativeCut = 2;
    private const long PreviewAt = 3_010_000, ConfirmFrom = 3_050_000, ConfirmUntil = 3_150_000, ProofAgeTicks = 640_000;
    private static readonly DateTimeOffset ClockOrigin = new(2026, 1, 5, 14, 30, 0, TimeSpan.Zero);
    private static readonly JsonSerializerOptions Json = new(QuoteReplayReader.Json) { MaxDepth = 16 };
    private static readonly byte[] PreviewPrefix = "egm:synthetic-flatten-preview:v1\0"u8.ToArray();
    private static readonly byte[] ReceiptPrefix = "egm:synthetic-flatten-receipt:v1\0"u8.ToArray();
    private static readonly Head PairedHead = new(Run, Epoch, NativeCut, OpeningPin);
    private static readonly Position PairedPosition = new(PairedHead, PaperEntryControl.Open, Held, 0, false, null);
    private static readonly ReconciledBook PairedBook = new("authored-scope-observer", Mode, Scope, Instrument,
        3_000_001, PairedPosition);
    private static readonly PaperAction[] Roster =
    [
        new(2, "submit", "seed", "B", "buy", Held),
        new(3, "fill", "seed-fill", "B", null, Held),
        new(3, "submit", "flatten-once", OrderId, "sell", Held),
        new(7, "fill", "partial", OrderId, null, 1),
        new(11, "fill", "halted", OrderId, null, 2),
        new(14, "fill", "stale", OrderId, null, 2),
        new(18, "fill", "finish", OrderId, null, 2)
    ];

    private sealed record Head(string RunId, string Epoch, int Revision, string SnapshotSha256);
    private sealed record Position(Head Head, PaperEntryControl EntryControl, int HeldUnits, int ReservedBuyUnits,
        bool Complete, PaperOrder? WorkingOrder);
    private sealed record ReconciledBook(string ObserverId, string Mode, string Scope, string Instrument, long ObservedAtTick,
        Position State);
    private sealed record ViewedQuote(long Line, long Sequence, long OriginalSourceTick, long OriginalReceiptTick,
        long NextPhysicalReceiptTick, string RawQuoteSha256);
    private sealed record PreviewBody(string Domain, string Action, string Mode, string Scope, string Instrument, string Side,
        int Units, string OrderId, Position Opening, ReconciledBook Reconciliation, ViewedQuote Quote, PaperAction AdjacentFixtureAction,
        long ViewedAtTick, long ConfirmationExpiresAtTick);
    private sealed record Preview(PreviewBody Body, string PreviewSha256);
    private sealed record Intent(string CommandId, string Action, string Mode, string Scope, string Instrument, string Side,
        int Units, string OrderId, Head ExpectedNative, string PreviewSha256);
    private sealed record Command(string ConfirmationId, Intent Intent);
    private sealed record Approval(string Id, string LabCaseId, string DispatchSlotId, Intent Intent, long FirstEligibleTick,
        long ExpiresAtTick);
    private sealed record Trust(int SchemaVersion, string Domain, string ScenarioSha256, Approval[] Approvals, LabCase[] Cases);
    private sealed record LabCase(string Id, int OpeningRevision, ReconciledBook? Reconciliation, string Interference,
        long PreviewTick, Slot[] Slots);
    private sealed record Slot(string Id, long ObserverTick, int ObserveAfterRevision, string Provenance, bool GrantCurrent, bool AckObserved);
    private sealed record Requests(int SchemaVersion, string Domain, RequestCase[] Cases);
    private sealed record RequestCase(string Id, Attempt[] Attempts);
    private sealed record Attempt(string SlotId, string ClaimedProvenance, Command Request);
    private sealed record NativeInputs(PaperScenario Scenario, RiskPolicy Policy, ViewedQuote CutQuote, long[] NativeObservationTicks);
    private sealed record Step(Position Before, PaperAction Action, QuoteResult QuoteResult, string Outcome, bool FillApplied,
        Position After);
    private sealed record ReceiptBody(string Statement, Intent Intent, Step AdjacentStep);
    private sealed record Receipt(ReceiptBody Body, string ReceiptSha256);
    private sealed record Reply(string Outcome, Receipt? HistoricalReceipt);
    private sealed record LabOutput(string Id, Position Start, Preview? Preview, Position AfterPreview, Position BeforeFirstAttempt,
        Reply[] Replies, Step[] ObservedActionsAfterPreview, Position End, int AdjacentSellCalls, string? FinalNativeRiskSha256,
        string Disposition);
    private static readonly Reply Unavailable = new("unavailable", null);

    internal static void Write(string[] args, Stream output, Action<string>? observeActualAdvance = null)
    {
        var quotes = PinnedSyntheticInput.Read(args[1], 8192, QuotePin, "fixed flatten quote");
        var scenario = PinnedSyntheticInput.Read(args[2], 4096, ScenarioPin, "fixed flatten scenario");
        var policy = PinnedSyntheticInput.Read(args[3], 4096, PolicyPin, "fixed flatten policy");
        var input = Prepare(quotes, scenario, policy);
        if (args[0] == "preview")
        {
            using var run = Open(input, NativeCut, observeActualAdvance);
            var before = Observe(run);
            var preview = BuildPreview(input, before, PairedBook, PreviewAt) ?? throw Refuse();
            if (before != Observe(run)) throw Refuse();
            Emit(output, new
            {
                schemaVersion = 1, kind = "syntheticFlattenPreview", syntheticOnly = true,
                tradingAuthority = false, noSellApplied = true, preview
            });
            return;
        }

        byte[] trustRaw = PinnedSyntheticInput.Read(args[4], 16 << 10, TrustPin, "fixed authored flatten trust");
        var requestsRaw = PinnedSyntheticInput.Read(args[5], 24 << 10, args[6], "authored flatten requests");
        RehearseCaptured(input, trustRaw, requestsRaw, args[6], output, observeActualAdvance);
    }

    // The additional trusted-input seam is only for the independent fixture
    // observer. The CLI above always checks the compiled trust bytes first.
    internal static void RehearseCapturedForTest(byte[] quotes, byte[] scenario, byte[] policy, byte[] trust, byte[] requests,
        Stream output, Action<string>? observeActualAdvance)
    {
        if (SnapshotCodec.Hash(quotes) != QuotePin || SnapshotCodec.Hash(scenario) != ScenarioPin ||
            SnapshotCodec.Hash(policy) != PolicyPin || trust.Length is < 1 or > (16 << 10) ||
            requests.Length is < 1 or > (24 << 10)) throw Refuse();
        RehearseCaptured(Prepare(quotes, scenario, policy), trust, requests, SnapshotCodec.Hash(requests), output,
            observeActualAdvance);
    }

    private static void RehearseCaptured(NativeInputs input, byte[] trustRaw, byte[] requestsRaw, string requestPin,
        Stream output, Action<string>? observeActualAdvance)
    {
        var trust = Decode<Trust>(trustRaw);
        var requests = Decode<Requests>(requestsRaw);
        var approval = CheckAll(input, trust, requests);
        // No dry-run into any sell: complete pins, physical quote audits and typed
        // roster/authority/requests (including the last arm) are checked above.
        var cases = new LabOutput[trust.Cases.Length];
        for (int i = 0; i < cases.Length; i++)
            cases[i] = Execute(input, trust.Cases[i], requests.Cases[i], approval, observeActualAdvance);
        if (cases.Sum(c => c.AdjacentSellCalls) > 1) throw Refuse();
        Emit(output, new
        {
            schemaVersion = 1, kind = "syntheticFlattenRehearsal", domain = Domain,
            syntheticOnly = true, tradingAuthority = false, externalAuthentication = false,
            actualBrokerActions = false, offProcessDurability = false,
            quoteSha256 = QuotePin, scenarioSha256 = ScenarioPin, policySha256 = PolicyPin,
            fixtureTrustSha256 = SnapshotCodec.Hash(trustRaw), requestsSha256 = requestPin,
            cases
        });
    }

    private static NativeInputs Prepare(byte[] quotes, byte[] scenario, byte[] policy)
    {
        var decoded = PaperScenario.DecodeCaptured(quotes, scenario);
        var rules = RiskPolicy.DecodeCaptured(policy);
        if (decoded.ScenarioSha256 != ScenarioPin || decoded.QuoteSha256 != QuotePin || rules.PolicySha256 != PolicyPin ||
            rules.QuoteSha256 != QuotePin || rules.ScenarioSha256 != ScenarioPin || rules.MaxPotentialUnits != MaxFixtureUnits ||
            decoded.Quotes.Length != 23 || !decoded.Actions.SequenceEqual(Roster))
            throw Refuse();
        var audited = new QuoteReplayReader(QuoteAgeMs).Read(decoded.Quotes).ToArray();
        if (audited.Length != 23 || audited.Any(a => a.Quote.Source != Source || a.Quote.Instrument != Instrument) ||
            audited[1].Result != QuoteResult.Ready || audited[2].Result != QuoteResult.Ready ||
            audited[6].Result != QuoteResult.Ready || audited[10].Result != QuoteResult.MarketHalted ||
            audited[13].Result != QuoteResult.StaleQuote || audited[17].Result != QuoteResult.Ready)
            throw Refuse();
        var q = audited[2];
        var cut = new ViewedQuote(q.Line, q.Quote.Sequence, Tick(q.Quote.EventAtUtc), Tick(q.Quote.ReceivedAtUtc),
            Tick(audited[3].Quote.ReceivedAtUtc), SnapshotCodec.Hash(Encoding.UTF8.GetBytes(decoded.Quotes[2])));
        if (cut is not { Line: 3, Sequence: 3, OriginalSourceTick: 2_500_000, OriginalReceiptTick: 3_000_000,
            NextPhysicalReceiptTick: 3_500_000 }) throw Refuse();
        // Genuine receipt lower bounds for every predeclared observation, not
        // a claim that a quote timestamp proves an action or an EOF occurred.
        var minimumObservation = new long[Roster.Length + 2];
        for (int i = 0; i < Roster.Length; i++)
            minimumObservation[i + 1] = Tick(audited[checked((int)Roster[i].Line - 1)].Quote.ReceivedAtUtc);
        minimumObservation[^1] = Tick(audited[^1].Quote.ReceivedAtUtc);
        return new(decoded, rules, cut, minimumObservation);
    }

    private static T Decode<T>(byte[] bytes) where T : class =>
        JsonSerializer.Deserialize<T>(bytes, Json) ?? throw Refuse();

    private static Approval CheckAll(NativeInputs input, Trust trust, Requests requests)
    {
        if (trust is not { SchemaVersion: 1, Domain: Domain, ScenarioSha256: ScenarioPin, Approvals.Length: 1,
                Cases.Length: >= 2 and <= 16 } ||
            requests is not { SchemaVersion: 1, Domain: Domain } || trust.Cases.Length != requests.Cases.Length ||
            trust.Approvals[0] is not { FirstEligibleTick: >= ConfirmFrom and < ConfirmUntil, ExpiresAtTick: <= ConfirmUntil } approved ||
            approved.ExpiresAtTick <= approved.FirstEligibleTick || !Tag(approved.Id) || !Tag(approved.LabCaseId) || !Tag(approved.DispatchSlotId) || !WellFormed(approved.Intent))
            throw Refuse();
        var expectedPreview = BuildPreview(input, PairedPosition, PairedBook, PreviewAt)
            ?? throw Refuse();
        if (!ExactIntent(approved.Intent, expectedPreview)) throw Refuse();

        var cases = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var slots = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        for (int i = 0; i < trust.Cases.Length; i++)
        {
            var c = trust.Cases[i];
            var r = requests.Cases[i];
            if (c is null || r is null || !Tag(c.Id) || !cases.Add(c.Id) || c.Id != r.Id ||
                c.OpeningRevision is < 0 or > NativeCut || c.PreviewTick is < 0 or > 25_000_000 ||
                c.PreviewTick < input.NativeObservationTicks[c.OpeningRevision] ||
                c.Reconciliation is { } book && !WellFormed(book) ||
                c.Interference is not ("none" or "nativeEpochRebind" or "nativePause" or "nativeDrain") ||
                c.Interference is ("nativePause" or "nativeEpochRebind") && c.OpeningRevision != NativeCut ||
                c.Interference == "nativeDrain" && c.OpeningRevision != 1 ||
                c.Slots.Length > 12 || c.Slots.Length != r.Attempts.Length)
                throw Refuse();
            long lastTick = c.PreviewTick;
            int observed = c.OpeningRevision;
            for (int j = 0; j < c.Slots.Length; j++)
            {
                var s = c.Slots[j];
                var a = r.Attempts[j];
                if (s is null || a is null || !Tag(s.Id) || !slots.Add(s.Id) || s.Id != a.SlotId ||
                    s.Provenance is not ("pinnedOperator" or "model" or "chat" or "unavailable") ||
                    s.ObserverTick < lastTick || s.ObserverTick > 25_000_000 ||
                    s.ObserveAfterRevision < observed || s.ObserveAfterRevision > Roster.Length + 1 ||
                    s.ObserverTick < input.NativeObservationTicks[s.ObserveAfterRevision] ||
                    a.ClaimedProvenance is not ("operator" or "model" or "chat") ||
                    a.Request is null || !Tag(a.Request.ConfirmationId) || !WellFormed(a.Request.Intent))
                    throw Refuse();
                lastTick = s.ObserverTick;
                observed = s.ObserveAfterRevision;
            }
        }
        var bound = trust.Cases.SingleOrDefault(c => c.Id == approved.LabCaseId);
        if (bound is null || bound.Slots.SingleOrDefault(s => s.Id == approved.DispatchSlotId)
            is not { ObserveAfterRevision: NativeCut }) throw Refuse();
        return approved;
    }

    private static bool Tag(string value) => value is { Length: >= 1 and <= 64 } && SnapshotCodec.IsId(value);
    private static bool WellFormed(ReconciledBook book) => Tag(book.ObserverId) && Tag(book.Mode) && Tag(book.Scope) &&
        Tag(book.Instrument) && book.ObservedAtTick is >= 0 and <= 25_000_000 &&
        book.State is { HeldUnits: >= 0 and <= MaxFixtureUnits, ReservedBuyUnits: >= 0 and <= MaxFixtureUnits,
            Head: { RunId: not null, SnapshotSha256: not null, Revision: >= 0 and <= 8 } h } &&
        Tag(h.Epoch) && PinnedSyntheticInput.IsPin(h.RunId) && PinnedSyntheticInput.IsPin(h.SnapshotSha256);

    private static bool WellFormed(Intent i) => i is not null && Tag(i.CommandId) && Tag(i.Action) && Tag(i.Mode) &&
        Tag(i.Scope) && Tag(i.Instrument) && Tag(i.OrderId) && i.Side is ("buy" or "sell") && i.Units is >= 1 and <= MaxFixtureUnits &&
        i.PreviewSha256 is not null && PinnedSyntheticInput.IsPin(i.PreviewSha256) &&
        i.ExpectedNative is { RunId: not null, SnapshotSha256: not null, Revision: >= 0 and <= 8 } h &&
        PinnedSyntheticInput.IsPin(h.RunId) && PinnedSyntheticInput.IsPin(h.SnapshotSha256) && Tag(h.Epoch);

    private static bool ExactIntent(Intent i, Preview p) => i.Action == CommandKind && i.Mode == Mode &&
        i.Scope == Scope && i.Instrument == Instrument && i.Side == "sell" && i.Units == Held && i.OrderId == OrderId &&
        i.ExpectedNative == p.Body.Opening.Head && i.PreviewSha256 == p.PreviewSha256;

    private static IncrementalRiskAuthority Open(NativeInputs input, int revision, Action<string>? observeActualAdvance)
    {
        var run = new IncrementalRiskAuthority(input.Scenario, input.Policy, QuoteAgeMs);
        try
        {
            for (int i = 0; i < revision; i++) _ = Advance(run, i, "openingAction", observeActualAdvance);
            var opening = Observe(run);
            if (revision == NativeCut && (opening is not { HeldUnits: Held, ReservedBuyUnits: 0, Complete: false, WorkingOrder: null }
                || opening.Head != PairedHead)) throw Refuse();
            return run;
        }
        catch
        {
            run.Dispose();
            throw;
        }
    }

    private static Position Observe(IncrementalRiskAuthority run)
    {
        var f = SnapshotCodec.Decode(run.Read() ?? throw Refuse());
        var s = f.Snapshot.State;
        var c = run.ReadFixtureControlState();
        if (c.HeldUnits != s.HeldUnits || c.WorkingOrder?.OrderId != s.WorkingOrderId ||
            (c.WorkingOrder is { Side: "buy" } buy ? buy.Outstanding : 0) != s.ContingentBuyUnits ||
            s.QuoteSha256 != QuotePin || s.ScenarioSha256 != ScenarioPin || s.MaxPotentialUnits != MaxFixtureUnits ||
            f.Snapshot.RunId != Run)
            throw Refuse();
        return new(new(f.Snapshot.RunId, f.Snapshot.Epoch, f.Snapshot.Revision, f.SnapshotSha256),
            c.EntryControl, s.HeldUnits, s.ContingentBuyUnits, s.Complete, c.WorkingOrder);
    }

    private static long Tick(DateTimeOffset time) => (time - ClockOrigin).Ticks;

    private static bool CurrentCut(ViewedQuote q, long t) => q.OriginalSourceTick <= q.OriginalReceiptTick &&
        q.OriginalReceiptTick < t && t < q.NextPhysicalReceiptTick && t - q.OriginalSourceTick <= ProofAgeTicks;

    private static bool FreshBook(ReconciledBook? book, ViewedQuote quote, long tick) =>
        book is { ObserverId: "authored-scope-observer", Mode: Mode, Scope: Scope, Instrument: Instrument } &&
        book.ObservedAtTick <= tick && CurrentCut(quote, book.ObservedAtTick);

    private static Preview? BuildPreview(NativeInputs input, Position opening, ReconciledBook? book, long tick)
    {
        if (!FreshBook(book, input.CutQuote, tick) || book!.State != opening || opening is not { EntryControl: PaperEntryControl.Open, HeldUnits: Held, ReservedBuyUnits: 0,
                WorkingOrder: null, Complete: false } || opening.Head != PairedHead ||
            !CurrentCut(input.CutQuote, tick) || tick >= ConfirmFrom)
            return null;
        var body = new PreviewBody(Domain, CommandKind, Mode, Scope, Instrument, "sell", Held, OrderId, opening,
            book, input.CutQuote, Roster[NativeCut], tick, ConfirmUntil);
        return new(body, Digest(PreviewPrefix, body));
    }

    private static LabOutput Execute(NativeInputs input, LabCase c, RequestCase r, Approval approved,
        Action<string>? observeActualAdvance)
    {
        using var run = Open(input, c.OpeningRevision, observeActualAdvance);
        if (c.Interference == "nativeDrain") run.ApplyFixtureEntryControl(PaperEntryControl.Draining);
        var start = Observe(run);
        var preview = BuildPreview(input, start, c.Reconciliation, c.PreviewTick);
        var afterPreview = Observe(run);
        if (start != afterPreview) throw Refuse();
        if (c.Interference == "nativePause") run.ApplyFixtureEntryControl(PaperEntryControl.Paused);
        if (c.Interference == "nativeEpochRebind") run.RebindEpoch("flatten-fixture-epoch-rebound");
        var beforeAttempt = Observe(run);
        int applied = 0;
        Receipt? cached = null;
        var replies = new List<Reply>();
        var trail = new List<Step>();
        for (int i = 0; i < c.Slots.Length; i++)
        {
            var slot = c.Slots[i];
            // These are later native observations of an already started fixture,
            // not a reissued order or permission to advance after a denial.
            if (applied != 0) ObserveTail(run, slot.ObserveAfterRevision, trail, observeActualAdvance);
            var current = Observe(run);
            var packet = r.Attempts[i].Request;
            if (preview is null || !FreshBook(c.Reconciliation, input.CutQuote, slot.ObserverTick) || slot.Provenance != "pinnedOperator" || !slot.GrantCurrent ||
                c.Id != approved.LabCaseId || packet.ConfirmationId != approved.Id || packet.Intent != approved.Intent ||
                !ExactIntent(packet.Intent, preview) ||
                slot.ObserverTick < approved.FirstEligibleTick || slot.ObserverTick >= approved.ExpiresAtTick ||
                !CurrentCut(input.CutQuote, slot.ObserverTick) ||
                current.Head.Epoch != preview.Body.Opening.Head.Epoch || current.Head.RunId != preview.Body.Opening.Head.RunId ||
                current.EntryControl != preview.Body.Opening.EntryControl)
            {
                replies.Add(Unavailable);
                continue;
            }
            if (cached is not null)
            {
                replies.Add(slot.AckObserved ? new("historicalReceipt", cached) : new("unobserved", null));
                continue;
            }
            if (applied != 0 || slot.Id != approved.DispatchSlotId || current != preview.Body.Opening || current != c.Reconciliation!.State ||
                slot.ObserveAfterRevision != NativeCut ||
                run.LastQuoteLine != preview.Body.Quote.Line)
            {
                replies.Add(Unavailable);
                continue;
            }
            // Same synchronous turn on the same incremental authority. One exact
            // already-sealed adjacent action. Do not construct or inject an order.
            applied++;
            var step = Advance(run, NativeCut, "conditionalAdjacentSell", observeActualAdvance);
            trail.Add(step);
            var body = new ReceiptBody("historicalSyntheticSubmitNotFill", packet.Intent, step);
            cached = new(body, Digest(ReceiptPrefix, body));
            replies.Add(slot.AckObserved ? new("historicalReceipt", cached) : new("unobserved", null));
        }
        if (applied != 0) ObserveTail(run, Roster.Length + 1, trail, observeActualAdvance);
        var end = Observe(run);
        return new(c.Id, start, preview, afterPreview, beforeAttempt, replies.ToArray(), trail.ToArray(), end, applied,
            run.FinalRiskReportSha256, applied == 0 ? "notAppliedFixtureUnchangedByConfirmation" :
                end is { Complete: true, HeldUnits: 0, WorkingOrder: null } ? "noHeldOrWorkingUnitsInThisFixture" :
                "remainingOrUnresolvedFixtureExposure");
    }

    private static void ObserveTail(IncrementalRiskAuthority run, int through, List<Step> trail,
        Action<string>? observeActualAdvance)
    {
        while (run.Current.Revision < through)
        {
            int at = run.Current.Revision;
            if (at < NativeCut + 1 || at > Roster.Length) throw Refuse();
            if (at < Roster.Length)
                trail.Add(Advance(run, at, "laterNativeAction", observeActualAdvance));
            else
            {
                observeActualAdvance?.Invoke("laterNativeCompletion");
                if (run.Advance(out var noAction) != EngineStep.Completed || noAction is not null) throw Refuse();
            }
        }
    }

    private static Step Advance(IncrementalRiskAuthority run, int at, string stage, Action<string>? observeActualAdvance)
    {
        var before = Observe(run);
        observeActualAdvance?.Invoke(stage);
        if (run.Advance(out var value) != EngineStep.ActionPublished || value is not { } actual ||
            actual.Index != at + 1 || actual.Action != Roster[at] || actual.Audit.Line != actual.Action.Line)
            throw Refuse();
        var after = Observe(run);
        var expected = at switch
        {
            0 => (QuoteResult.Ready, "accepted", false, 0, 3),
            1 => (QuoteResult.Ready, "accepted", true, 3, 0),
            2 => (QuoteResult.Ready, "accepted", false, 3, 3),
            3 => (QuoteResult.Ready, "accepted", true, 2, 2),
            4 => (QuoteResult.MarketHalted, "rejected", false, 2, 2),
            5 => (QuoteResult.StaleQuote, "rejected", false, 2, 2),
            6 => (QuoteResult.Ready, "accepted", true, 0, 0),
            _ => throw Refuse()
        };
        if ((actual.Audit.Result, actual.Outcome, actual.Filled, after.HeldUnits, after.WorkingOrder?.Outstanding ?? 0)
            != expected || after.Head.Revision != at + 1 ||
            at == 0 && after.WorkingOrder is not { Side: "buy", OrderId: "B" } ||
            at is >= 2 and <= 5 && after.WorkingOrder is not { Side: "sell", OrderId: OrderId } ||
            at is 4 or 5 && (before.HeldUnits != after.HeldUnits || before.WorkingOrder != after.WorkingOrder))
            throw Refuse();
        return new(before, actual.Action, actual.Audit.Result, actual.Outcome, actual.Filled, after);
    }

    private static string Digest<T>(byte[] prefix, T body) =>
        SnapshotCodec.Hash([.. prefix, .. JsonSerializer.SerializeToUtf8Bytes(body, Json)]);

    private static void Emit<T>(Stream output, T data)
    {
        byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(data, Json);
        if (bytes.Length > 128 << 10) throw Refuse();
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static InvalidDataException Refuse() => new("Invalid closed synthetic flatten evidence.");
}
