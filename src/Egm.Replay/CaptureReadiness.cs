using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal sealed record CaptureInput(int SchemaVersion, string CaptureId, string Source, string Instrument,
    string Origin, CaptureProvenance Provenance, JsonElement Quotes);

internal sealed record CaptureProvenance(string Reference, string ReplayRights, string SequenceBasis,
    string SnapshotBasis, string EventClock, string ReceiptClock, string ClockRelation);

internal sealed record CaptureQuote(int SchemaVersion, string Source, string Instrument, long? Sequence, QuoteKind? Kind,
    DateTimeOffset EventAtUtc, DateTimeOffset? ReceivedAtUtc, decimal Bid, decimal Ask, MarketStatus MarketStatus);

internal sealed record CaptureSnapshot(CaptureInput Input, string Sha256, CaptureQuote[] Rows);

internal static class CaptureReadiness
{
    internal static CaptureSnapshot Load(string path)
    {
        var bytes = PaperScenario.ReadBounded(path, "captureByteLimit");
        var input = JsonSerializer.Deserialize<CaptureInput>(bytes, QuoteReplayReader.Json);
        if (input is not { SchemaVersion: 1, Quotes.ValueKind: JsonValueKind.Array } ||
            input.Quotes.GetArrayLength() is < 1 or > 1000)
            throw new InvalidDataException("Expected capture schemaVersion 1 and 1 to 1000 quotes.");
        if (!(Identity(input.CaptureId) && Identity(input.Source) && Identity(input.Instrument)))
            throw new InvalidDataException("Invalid capture identity.");
        CheckProvenance(input);
        var rows = new CaptureQuote[input.Quotes.GetArrayLength()];
        DateTimeOffset? previousReceipt = null;
        for (var i = 0; i < rows.Length; i++)
        {
            try
            {
                var raw = input.Quotes[i];
                var q = raw.Deserialize<CaptureQuote>(QuoteReplayReader.Json)
                    ?? throw new InvalidDataException("Expected a quote object.");
                if (q.SchemaVersion != 1 || q.Source != input.Source || q.Instrument != input.Instrument || q.Sequence < 1)
                    throw new InvalidDataException("Quote schema, source, instrument or sequence mismatch.");
                if (input.Provenance.ReceiptClock == "unavailable" && q.ReceivedAtUtc.HasValue)
                    throw new InvalidDataException("Quote has a receipt despite unavailable provenance.");
                if (input.Provenance.SnapshotBasis == "unavailable" && q.Kind == QuoteKind.Snapshot)
                    throw new InvalidDataException("Quote asserts a snapshot despite unavailable provenance.");
                if (!ExactInput.UtcHasExactTick(raw.GetProperty("eventAtUtc")) ||
                    (q.ReceivedAtUtc.HasValue && !ExactInput.UtcHasExactTick(raw.GetProperty("receivedAtUtc"))))
                    throw new InvalidDataException("Timestamp precision exceeds a 100 ns tick.");
                if (q.Bid is < -1_000_000_000m or > 1_000_000_000m || q.Ask is < -1_000_000_000m or > 1_000_000_000m ||
                    !ExactInput.HasDecimalScale(raw.GetProperty("bid"), 8) ||
                    !ExactInput.HasDecimalScale(raw.GetProperty("ask"), 8))
                    throw new InvalidDataException("Price outside exact capture range or precision.");
                if (q.ReceivedAtUtc.HasValue)
                {
                    if (q.ReceivedAtUtc < previousReceipt)
                        throw new InvalidDataException("receivedAtUtc regressed; input order must be arrival order.");
                    previousReceipt = q.ReceivedAtUtc;
                }
                rows[i] = q;
            }
            catch (Exception ex) when (ex is JsonException or InvalidDataException or InvalidOperationException)
            {
                throw new InvalidDataException($"Capture quote line {i + 1}: {ex.Message}", ex);
            }
        }
        return new(input, Convert.ToHexStringLower(SHA256.HashData(bytes)), rows);
    }

    internal static string[] Blockers(CaptureSnapshot snapshot)
    {
        var p = snapshot.Input.Provenance;
        var reasons = new List<string>();
        if (p.ReplayRights is not ("syntheticFixture" or "operatorAuthorized")) reasons.Add("replayRightsUnconfirmed");
        if (p.SequenceBasis != "perInstrumentContiguous") reasons.Add("sequenceBasisUnsupported");
        if (snapshot.Rows.Any(q => q.Sequence is null)) reasons.Add("sequenceIncomplete");
        if (p.SnapshotBasis != "sourceDeclared") reasons.Add("snapshotBasisUnsupported");
        if (snapshot.Rows.Any(q => q.Kind is null)) reasons.Add("quoteKindIncomplete");
        if (p.ClockRelation != "declaredComparableUtc") reasons.Add("clockRelationUnverified");
        if (snapshot.Rows.Any(q => q.ReceivedAtUtc is null)) reasons.Add("missingReceipt");
        return reasons.ToArray();
    }

    internal static QuoteAudit[] Replay(CaptureSnapshot snapshot, int age) =>
        new QuoteReplayReader(age).Read(snapshot.Input.Quotes.EnumerateArray().Select(q => q.GetRawText())).ToArray();

    internal static void Write(string path, int age, Stream output)
    {
        var snapshot = Load(path);
        var input = snapshot.Input;
        var blockers = Blockers(snapshot);
        var status = blockers.Length != 0 ? "notReplayable" : input.Provenance.ReceiptClock switch
        {
            "syntheticUtc" => "syntheticReplay",
            "localObservedUtc" => "declaredLocalReplay",
            "providerCaptureUtc" => "providerCaptureDiagnostic",
            _ => throw new InvalidDataException("Unsupported compatible receipt clock.")
        };
        var audit = blockers.Length == 0 ? Replay(snapshot, age) : null;
        var histogram = audit?.GroupBy(q => q.Result).OrderBy(g => g.Key)
            .Select(g => new { result = g.Key, count = g.Count() }).ToArray();
        var report = new
        {
            schemaVersion = 1, kind = "captureReadiness", input.CaptureId, input.Source, input.Instrument, input.Origin,
            input.Provenance, captureSha256 = snapshot.Sha256, maxQuoteAgeMs = age, status,
            replayEligible = status is "syntheticReplay" or "declaredLocalReplay", blockers,
            quoteCount = snapshot.Rows.Length, receivedCount = snapshot.Rows.Count(q => q.ReceivedAtUtc.HasValue),
            readyUnderDeclaredClock = audit?.Count(q => q.EntryDataReady), histogram,
            audit = status == "providerCaptureDiagnostic" ? null : audit
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static bool Identity(string x) =>
        x.Length is >= 1 and <= 64 && x.All(c => char.IsAsciiLetterOrDigit(c) || c is '.' or '_' or '-' or ':');

    private static void CheckProvenance(CaptureInput input)
    {
        var p = input.Provenance;
        if (p.Reference.Length is < 1 or > 256 || string.IsNullOrWhiteSpace(p.Reference) || p.Reference.Any(char.IsControl) ||
            p.ReplayRights is not ("syntheticFixture" or "operatorAuthorized" or "unknown" or "prohibited") ||
            p.SequenceBasis is not ("perInstrumentContiguous" or "other" or "unknown") ||
            p.SnapshotBasis is not ("sourceDeclared" or "unavailable") ||
            p.EventClock is not ("syntheticUtc" or "sourceUtc" or "unknown") ||
            p.ReceiptClock is not ("syntheticUtc" or "localObservedUtc" or "providerCaptureUtc" or "unknown" or "unavailable") ||
            p.ClockRelation is not ("declaredComparableUtc" or "unverified"))
            throw new InvalidDataException("Invalid capture provenance.");
        if (p.ClockRelation == "declaredComparableUtc" &&
            (p.EventClock == "unknown" || p.ReceiptClock is "unknown" or "unavailable"))
            throw new InvalidDataException("Comparable clocks require known event and receipt types.");
        bool valid = input.Origin switch
        {
            "syntheticStandIn" => p.ReplayRights == "syntheticFixture" && p.EventClock == "syntheticUtc" &&
                                  p.ReceiptClock is "syntheticUtc" or "unavailable",
            "operatorDeclaredRecording" => p.ReplayRights != "syntheticFixture" && p.EventClock != "syntheticUtc" &&
                                           p.ReceiptClock != "syntheticUtc",
            _ => false
        };
        if (!valid) throw new InvalidDataException("Capture origin contradicts its rights or clocks.");
    }
}
