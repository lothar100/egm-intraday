using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// Not an authority or adapter: inspect one fictional account observation stream and its overlap witnesses.
internal static class AccountContinuityRehearsal
{
    private const int MaxSourceAge = 20;
    private const int MaxReceiptAge = 12;
    private const int MaxRows = 128;
    private const string Account = "PAPER-DEMO";
    private const string Instrument = "DEMO";
    private const string Epoch = "fixture-epoch-v1";

    private sealed record Input(int SchemaVersion, Case[] Cases);
    private sealed record Case(string Id, Observation Baseline, Step[] Steps);
    private sealed record Step(string Kind, long AtTick, Observation? Observation);
    private sealed record Observation(string CaptureId, string Account, string Instrument, string Epoch,
        int Cursor, long SourceTick, long ReceivedTick, State? State);
    private sealed record State(int? HeldUnits, Working[]? WorkingOrders);
    private sealed record Working(string Id, string Side, int Leaves);
    private sealed record Normalized(int HeldUnits, Working[] WorkingOrders);
    private sealed record Row(Observation Wire, Normalized? State);
    private sealed record View(int Cursor, long SourceTick, long OriginalReceivedTick, Normalized State);
    private sealed record Frame(int Index, string InputKind, long AtTick, string Result, int ObservedStreamHighWater,
        int[] ContestedCursors, bool RecoveryLock, View? Current, View LastKnown, bool LastKnownIsHistorical);
    private sealed record CaseResult(string Id, Frame[] History);

    internal static void Write(string path, Stream output)
    {
        var raw = PaperScenario.ReadBounded(path, "accountContinuityByteLimit", 128 << 10);
        var cases = Evaluate(raw).Select(x => x.Results).ToArray();
        var result = new
        {
            schemaVersion = 1, kind = "syntheticAccountContinuity", syntheticOnly = true, fixtureAccount = Account,
            instrument = Instrument, fixtureEpoch = Epoch, sourceAgeLimitTicks = MaxSourceAge, localAgeLimitTicks = MaxReceiptAge,
            fixtureSha256 = Convert.ToHexStringLower(SHA256.HashData(raw)), actualAuthorityVerified = false,
            newEntriesAllowed = false, transfersAllowed = false, reservationsReleased = false, cases
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(result, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static List<(Case Source, CaseResult Results)> Evaluate(byte[] raw)
    {
        var data = JsonSerializer.Deserialize<Input>(raw, QuoteReplayReader.Json);
        if (data is not { SchemaVersion: 1, Cases.Length: >= 1 and <= 32 })
            throw new InvalidDataException("Expected bounded account continuity fixture.");
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var cases = new List<(Case Source, CaseResult Results)>(data.Cases.Length);
        foreach (var row in data.Cases)
        {
            if (row is null || !Tag(row.Id) || !ids.Add(row.Id) || row.Steps.Length > MaxRows)
                throw new InvalidDataException("Invalid account continuity case.");
            cases.Add((row,RunCase(row)));
        }
        return cases;
    }

    internal sealed record PreflightWorking(string Id, string Side, int Leaves);
    internal sealed record PreflightView(int Cursor, long SourceTick, long OriginalReceivedTick, int HeldUnits, PreflightWorking[] WorkingOrders);
    internal sealed record PreflightEvidence(string Account, string Instrument, string Epoch, int StreamHighWater,
        long EvaluationCutTick, bool RecoveryLock, PreflightView? Current, PreflightView LastKnown,
        PreflightWorking[] HistoricalWorking);

    internal static PreflightEvidence TerminalForReservation(byte[] raw, string exactCase)
    {
        var pair = Evaluate(raw).SingleOrDefault(x => x.Source.Id == exactCase);
        if (pair.Source is null) throw new InvalidDataException("Preflight case is not present in captured continuity evidence.");
        var terminal = pair.Results.History[^1];
        static PreflightWorking ConvertWorking(Working o) => new(o.Id,o.Side,o.Leaves);
        static PreflightView ConvertView(View v) => new(v.Cursor,v.SourceTick,v.OriginalReceivedTick,v.State.HeldUnits,
            v.State.WorkingOrders.Select(ConvertWorking).ToArray());
        var history = pair.Source.Steps.Where(s => s.Kind == "stream" && Scope(s.Observation!))
            .Select(s => s.Observation!).Prepend(pair.Source.Baseline)
            .Select(Validate).Where(r => r.State is not null)
            .SelectMany(r => r.State!.WorkingOrders).Select(ConvertWorking).Distinct()
            .OrderBy(x => x.Id,StringComparer.Ordinal).ThenBy(x => x.Side,StringComparer.Ordinal).ThenBy(x => x.Leaves).ToArray();
        return new(Account, Instrument, Epoch, terminal.ObservedStreamHighWater, terminal.AtTick, terminal.RecoveryLock,
            terminal.Current is {} current ? ConvertView(current) : null, ConvertView(terminal.LastKnown), history);
    }

    private static CaseResult RunCase(Case input)
    {
        var baseline = Validate(input.Baseline);
        if (!Scope(baseline.Wire) || baseline.State is null || !Fresh(baseline.Wire, baseline.Wire.ReceivedTick))
            throw new InvalidDataException("Invalid known fixture baseline.");
        var current = baseline;
        bool locked = false, foreignStream = false;
        var firstAtCursor = new Dictionary<int, Row> { [baseline.Wire.Cursor] = baseline };
        var streamCaptureIds = new Dictionary<string, Row>(StringComparer.Ordinal) { [baseline.Wire.CaptureId] = baseline };
        var snapshotCaptureIds = new Dictionary<string, Row>(StringComparer.Ordinal);
        var contested = new SortedSet<int>();
        var admissibleSnapshotClaims = new Dictionary<int, List<Row>>();
        var aheadSnapshotCursors = new HashSet<int>();
        int highWater = baseline.Wire.Cursor;
        long lastCut = baseline.Wire.ReceivedTick;
        bool evaluatedAtCut = false;

        Frame Make(int i, string kind, long at, string reason)
        {
            var known = new View(current.Wire.Cursor, current.Wire.SourceTick, current.Wire.ReceivedTick, current.State!);
            return new(i, kind, at, reason, highWater, contested.ToArray(), locked, locked ? null : known, known, locked);
        }
        var frames = new List<Frame> { Make(0, "baseline", lastCut, "knownFixtureBaseline") };

        string AddStream(Row r, long localCut)
        {
            var o = r.Wire;
            if (!Scope(o))
            {
                foreignStream = true;
                locked = true;
                return "foreignStreamScope";
            }
            highWater = Math.Max(highWater, o.Cursor);
            if (streamCaptureIds.TryGetValue(o.CaptureId, out var sameCapture))
            {
                if (SameCapture(sameCapture, r)) return "streamRetryNoRefresh";
                contested.Add(o.Cursor);
                contested.Add(sameCapture.Wire.Cursor);
                locked = true;
                return "changedStreamCapture";
            }
            if (snapshotCaptureIds.ContainsKey(o.CaptureId))
            {
                contested.Add(o.Cursor);
                locked = true;
                return "crossLaneCaptureIdConflict";
            }
            streamCaptureIds.Add(o.CaptureId, r);
            if (firstAtCursor.TryGetValue(o.Cursor, out var prior))
            {
                if (SameState(prior,r)) return "streamRetryNoRefresh";
                contested.Add(o.Cursor);
                locked = true;
                return "conflictingStreamCursor";
            }
            firstAtCursor.Add(o.Cursor,r);
            if (r.State is null)
            {
                contested.Add(o.Cursor);
                locked = true;
                return "incompleteStreamCursor";
            }
            if (admissibleSnapshotClaims.TryGetValue(o.Cursor, out var claims) && claims.Any(claim => !SameState(r,claim)))
            {
                contested.Add(o.Cursor);
                locked = true;
                return "streamConflictsWithPriorSnapshot";
            }
            if (o.Cursor <= current.Wire.Cursor)
            {
                contested.Add(o.Cursor);
                locked = true;
                return "unmatchedRegressingCursor";
            }
            if (firstAtCursor.Values.Any(previous => (previous.Wire.Cursor < o.Cursor && previous.Wire.SourceTick > o.SourceTick)
                || (previous.Wire.Cursor > o.Cursor && previous.Wire.SourceTick < o.SourceTick)))
            {
                contested.Add(o.Cursor);
                locked = true;
                return "regressingStreamSource";
            }
            if (!Fresh(o, localCut))
            {
                locked = true;
                return "staleStreamObservation";
            }
            if (locked) return "bufferedWhileLocked";
            if (o.Cursor != current.Wire.Cursor + 1)
            {
                locked = true;
                return "streamCursorGap";
            }
            current = r;
            return "contiguousFixtureStream";
        }

        string Recover(Row snapshot, long localCut)
        {
            var o = snapshot.Wire;
            // Every well-formed snapshot attempt consumes its ID, even when it cannot witness recovery.
            if (snapshotCaptureIds.TryGetValue(o.CaptureId, out var prior))
                return SameCapture(prior,snapshot) ? "snapshotRetryNoRefresh" : "changedSnapshotCapture";
            snapshotCaptureIds.Add(o.CaptureId,snapshot);
            if (!Scope(o)) return "foreignSnapshotScope";
            if (streamCaptureIds.ContainsKey(o.CaptureId)) return "snapshotSharesStreamCapture";
            if (snapshot.State is null) return "incompleteSnapshot";
            if (!Fresh(o, localCut)) return "staleSnapshot";
            if (!admissibleSnapshotClaims.TryGetValue(o.Cursor, out var claims))
                admissibleSnapshotClaims.Add(o.Cursor, claims = []);
            bool agreesWithPriorSnapshots = claims.All(claim => SameState(claim,snapshot));
            claims.Add(snapshot);
            if (!agreesWithPriorSnapshots)
            {
                contested.Add(o.Cursor);
                locked = true;
                return "conflictingAdmissibleSnapshots";
            }
            if (firstAtCursor.TryGetValue(o.Cursor, out var observed) && observed.State is not null && !SameState(observed,snapshot))
            {
                contested.Add(o.Cursor);
                locked = true;
                return o.Cursor == current.Wire.Cursor ? "conflictingSnapshotAtCurrentCursor" : "conflictingSnapshotAtObservedCursor";
            }
            if (o.Cursor > highWater)
            {
                aheadSnapshotCursors.Add(o.Cursor);
                locked = true;
                return "aheadSnapshotAwaitingStream";
            }
            if (!locked) return "alreadyFixtureContinuous";
            if (foreignStream || contested.Count != 0) return "contestedStreamEvidence";
            if (aheadSnapshotCursors.Any(cursor => !firstAtCursor.TryGetValue(cursor, out var witness) || witness.State is null))
                return "missingAheadStreamWitness";
            if (o.Cursor < current.Wire.Cursor || o.Cursor > highWater ||
                !firstAtCursor.TryGetValue(o.Cursor,out var matching))
                return "missingSnapshotOverlap";
            if (!SameState(matching,snapshot)) return "snapshotOverlapMismatch";
            if (!Fresh(matching.Wire, localCut)) return "staleStreamOverlap";
            if (o.Cursor == highWater) return "missingPostOverlapEvidence";

            var priorRow = matching;
            // Walk only the observed bounded map. A far-ahead cursor cannot force an unbounded loop.
            foreach (var row in firstAtCursor.Values.Where(row => row.Wire.Cursor > o.Cursor).OrderBy(row => row.Wire.Cursor))
            {
                if (row.Wire.Cursor != priorRow.Wire.Cursor + 1)
                    return "missingBufferedCursor";
                if (row.State is null || row.Wire.SourceTick < priorRow.Wire.SourceTick)
                    return "contradictoryBufferedCursor";
                if (!Fresh(row.Wire,localCut)) return "staleBufferedCursor";
                priorRow = row;
            }
            if (priorRow.Wire.Cursor != highWater) return "missingStreamHighWater";
            current = priorRow; // Publish only the complete suffix's final evidence. Never publish the overlap separately.
            locked = false;
            aheadSnapshotCursors.Clear();
            return "fixtureContinuityRestored";
        }

        foreach (var (step,index) in input.Steps.Select((s,i) => (s,i+1)))
        {
            if (step is null || step.AtTick < lastCut || step.AtTick > 1_000_000
                || step.Kind is not ("stream" or "snapshot" or "inspect")
                || (step.Observation is null) != (step.Kind == "inspect"))
                throw new InvalidDataException($"Invalid observation sequence in {input.Id}.");
            var now = step.AtTick;
            if (now > lastCut) evaluatedAtCut = false;
            lastCut = now;
            if (!Fresh(current.Wire, now)) locked = true;
            string status;
            if (step.Observation is null)
                status = locked ? "inspectionRecoveryLocked" : "inspectionFixtureCurrent";
            else
            {
                var evidence = Validate(step.Observation);
                if (evidence.Wire.ReceivedTick > now)
                    throw new InvalidDataException("An observation cannot be evaluated before its local receipt.");
                if (step.Kind == "stream")
                {
                    bool exactRetry = streamCaptureIds.TryGetValue(evidence.Wire.CaptureId, out var stored)
                        && Scope(evidence.Wire) && SameCapture(stored,evidence);
                    if (!exactRetry && (evidence.Wire.ReceivedTick != now || evaluatedAtCut))
                        throw new InvalidDataException("New stream capture must be present at its receipt before an evaluation cut.");
                    status = AddStream(evidence,now);
                }
                else status = Recover(evidence,now);
            }
            if (step.Kind != "stream") evaluatedAtCut = true;
            frames.Add(Make(index,step.Kind,now,status));
        }
        return new(input.Id,frames.ToArray());
    }

    private static Row Validate(Observation o)
    {
        if (o is null || !Tag(o.CaptureId) || !Tag(o.Account) || !Tag(o.Instrument) || !Tag(o.Epoch) ||
            o.Cursor is < 1 or > 1_000_000 || o.SourceTick < 0 || o.ReceivedTick > 1_000_000 || o.SourceTick > o.ReceivedTick ||
            o.State?.HeldUnits < 0 || o.State?.WorkingOrders is { Length: > 32 })
            throw new InvalidDataException("Invalid normalized account observation.");
        if (o.State?.WorkingOrders is { } orders)
        {
            var ids = new HashSet<string>(StringComparer.Ordinal);
            if (orders.Any(x => x is null || !Tag(x.Id) || x.Side is not ("buy" or "sell") || x.Leaves <= 0 || !ids.Add(x.Id)))
                throw new InvalidDataException("Invalid or duplicate working order evidence.");
            if (o.State.HeldUnits is { } held)
                return new(o, new(held,orders.OrderBy(x => x.Id, StringComparer.Ordinal).ToArray()));
        }
        return new(o,null);
    }

    private static bool Scope(Observation o) => o.Account == Account && o.Instrument == Instrument && o.Epoch == Epoch;
    private static bool Fresh(Observation o,long cut) => cut >= o.ReceivedTick
        && cut-o.SourceTick <= MaxSourceAge && cut-o.ReceivedTick <= MaxReceiptAge;
    private static bool SameState(Row a,Row b) => a.Wire.Cursor == b.Wire.Cursor && a.Wire.SourceTick == b.Wire.SourceTick
        && a.State is {} s && b.State is {} t && s.HeldUnits == t.HeldUnits && s.WorkingOrders.SequenceEqual(t.WorkingOrders);
    private static bool SameCapture(Row a,Row b) => a.Wire.ReceivedTick == b.Wire.ReceivedTick
        && a.Wire.Account == b.Wire.Account && a.Wire.Instrument == b.Wire.Instrument && a.Wire.Epoch == b.Wire.Epoch &&
        (SameState(a,b) || (a.State is null && b.State is null && a.Wire.Cursor == b.Wire.Cursor && a.Wire.SourceTick == b.Wire.SourceTick
        && (a.Wire.State is null) == (b.Wire.State is null) && a.Wire.State?.HeldUnits == b.Wire.State?.HeldUnits && OrdersEqual(a.Wire.State?.WorkingOrders,b.Wire.State?.WorkingOrders)));
    private static bool OrdersEqual(Working[]? a, Working[]? b) => a is null ? b is null :
        b is not null && a.OrderBy(x=>x.Id,StringComparer.Ordinal).SequenceEqual(b.OrderBy(x=>x.Id,StringComparer.Ordinal));
    private static bool Tag(string s) => s.Length is >=1 and <=32 && char.IsAsciiLetter(s[0])
        && s.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
}
