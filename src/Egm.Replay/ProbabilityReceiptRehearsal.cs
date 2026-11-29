using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

// A captured-envelope validator for one teaching task. Does not make a forecast or a trading decision.
internal static class ProbabilityReceiptRehearsal
{
    private const string Task = "demo-long-competing-outcomes-v1";
    private const string Basis = "exclusive-target-stop-timeout-v1";
    private const string Origin = "observer-receipt";
    private const string Prompt = "fixture-prompt-v1";
    private const string Artifact = "fixture-artifact-v1";
    private const string Profile = "fixture-compatibility-v1";
    private const string SnapshotHash = "5497983ced014cc45b25d94b5a52fe35139514ee978fada28d1dad5e00ae4c1d";
    private const int Horizon = 20;
    private const int OldestInput = 15;
    private const int ValidFrom = 100;
    private const int ValidUntil = 115;
    private const int PacketByteLimit = 4096;
    private const int FileLimit = 128 << 10;
    private const int MaxCases = 64;
    private static readonly UTF8Encoding Utf8 = new(false, true);

    private sealed record Input(int SchemaVersion, string SnapshotUtf8, string SnapshotSha256, Case[] Cases);
    private sealed record Case(string RequestId, long SourceAvailableTick, long RequestTick, long DeadlineTick,
        long AsOfTick, Capture? Capture);
    private sealed record Capture(long ObserverReceivedTick, string RawPayload);
    internal sealed record Probability(int TargetFirst, int StopFirst, int Timeout);
    private sealed record Payload(int SchemaVersion, string RequestId, string InputSha256, string Task, string Basis,
        string Origin, string Instrument, string Side, string Prompt, string Artifact, string? CalibrationProfile,
        int HorizonTicks, JsonElement DistributionPpm);
    internal sealed record Result(string RequestId, long SourceAvailableTick, long RequestTick, long DeadlineTick, long AsOfTick,
        long? ObserverReceivedTick, long? LatencyTicks, long? SourceAgeTicks, string? ObservedPayloadSha256,
        string DistributionState, string EvidenceStatus, string? AbstainReason, Probability? EvidencePpm);

    internal static void Write(string path, Stream output)
    {
        var bytes = PaperScenario.ReadBounded(path, "probabilityFixtureByteLimit", FileLimit);
        var input = JsonSerializer.Deserialize<Input>(bytes, QuoteReplayReader.Json)
            ?? throw new InvalidDataException("Expected a synthetic probability receipt fixture.");
        if (input.SchemaVersion != 1)
            throw new InvalidDataException("Expected the pinned synthetic snapshot and bounded case envelope.");
        RequirePinnedSnapshot(input.SnapshotUtf8, input.SnapshotSha256);
        if (input.Cases.Length is < 1 or > MaxCases)
            throw new InvalidDataException("Expected the pinned synthetic snapshot and bounded case envelope.");

        var ids = new HashSet<string>(StringComparer.Ordinal);
        foreach (var row in input.Cases)
        {
            if (row is null || !ids.Add(row.RequestId))
                throw new InvalidDataException("Contradictory outer fixture clock or request identity.");
            RequireRequestClock(row.RequestId, row.SourceAvailableTick, row.RequestTick, row.DeadlineTick,
                row.AsOfTick, row.Capture?.ObserverReceivedTick);
        }

        var report = new
        {
            schemaVersion = 1, kind = "syntheticProbabilityReceiptRehearsal", syntheticOnly = true,
            tradingAuthority = false, calibrationMeasured = false,
            snapshotSha256 = SnapshotHash, task = Task, basis = Basis, origin = Origin,
            prompt = Prompt, artifact = Artifact, instrument = "DEMO", side = "long", horizonTicks = Horizon,
            maxSourceAgeTicks = OldestInput, calibrationFixture = new { id = Profile, fromInclusiveTick = ValidFrom, untilExclusiveTick = ValidUntil },
            cases = input.Cases.Select(Check).ToArray()
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    internal static void RequirePinnedSnapshot(string snapshotUtf8, string expectedSnapshotSha)
    {
        if (expectedSnapshotSha != SnapshotHash || Digest(snapshotUtf8) != SnapshotHash)
            throw new InvalidDataException("Expected the pinned synthetic snapshot and bounded case envelope.");
    }

    internal static void RequireRequestClock(string requestId, long source, long request, long deadline, long asOf, long? received)
    {
        if (!Id(requestId) || source < 0 || source > request || request >= deadline || asOf < request || received < 0)
            throw new InvalidDataException("Contradictory outer fixture clock or request identity.");
    }

    internal static bool UsesFixtureContract(string artifact, string prompt, string snapshot, string task, string basis,
        string origin, string instrument, string side, int horizon) =>
        artifact == Artifact && prompt == Prompt && snapshot == SnapshotHash && task == Task && basis == Basis &&
        origin == Origin && instrument == "DEMO" && side == "long" && horizon == Horizon;

    internal static Result CheckFrozenLookup(string requestId, long source, long request, long deadline, long asOf,
        long? received, string? rawPayload)
    {
        RequireRequestClock(requestId, source, request, deadline, asOf, received);
        if (received.HasValue != (rawPayload is not null))
            throw new InvalidDataException("Fixture capture bytes and observer receipt must be recorded together.");
        return Check(new(requestId, source, request, deadline, asOf,
            received is { } tick ? new Capture(tick, rawPayload!) : null));
    }

    // Separate closed fixture contract: the expected digest is computed from the recorder's actual
    // immutable prior frame + exact native quote audit + original declared paper candidate and cut.
    // Neither the observed response nor a caller chooses any expectation or the active time band.
    internal const string SameRunTask = "paper-candidate-competing-outcomes-fixture-v1";
    internal const string SameRunBasis = Basis;
    internal const string SameRunOrigin = "synthetic-observer-receipt";
    internal const string SameRunPrompt = "paper-candidate-fixture-prompt-v1";
    internal const string SameRunArtifact = "authored-paper-candidate-fixture-v1";
    internal const string SameRunProfile = "same-run-synthetic-compatibility-v1";
    internal const int SameRunHorizon = 20;
    internal const int SameRunMaxSourceAge = 100;
    internal const int SameRunProfileTicks = 101;

    internal static Result CheckSameRun(string requestId, string inputSha, long source, long request,
        long deadline, long cut, long? received, string? rawPayload)
    {
        RequireRequestClock(requestId, source, request, deadline, cut, received);
        if (deadline > cut || received.HasValue != (rawPayload is not null))
            throw new InvalidDataException("Contradictory same-run capture envelope.");
        var c = new Case(requestId, source, request, deadline, cut, received is { } tick ? new(tick, rawPayload!) : null);
        return Check(c, p => p.SchemaVersion == 1 && p.RequestId == requestId && p.InputSha256 == inputSha &&
            p.Task == SameRunTask && p.Basis == SameRunBasis && p.Origin == SameRunOrigin &&
            p.Instrument == "DEMO" && p.Side == "long" && p.Prompt == SameRunPrompt && p.Artifact == SameRunArtifact &&
            p.HorizonTicks == SameRunHorizon, SameRunMaxSourceAge, SameRunProfile, source, checked(source + SameRunProfileTicks));
    }

    private static Result Check(Case c) => Check(c, p => Matches(c.RequestId, p), OldestInput, Profile, ValidFrom, ValidUntil);

    private static Result Check(Case c, Func<Payload, bool> matches, int oldestInput, string profile,
        long validFrom, long validUntil)
    {
        // Use the locally recorded clock only. At this as-of time, a future packet is indistinguishable from no capture.
        if (c.Capture is not { } packet || packet.ObserverReceivedTick > c.AsOfTick)
            return new(c.RequestId, c.SourceAvailableTick, c.RequestTick, c.DeadlineTick, c.AsOfTick,
                null, null, null, null, "not-observed", "abstain",
                c.AsOfTick < c.DeadlineTick ? "notObservedAtAsOf" : "missingAtDeadline", null);

        long received = packet.ObserverReceivedTick;
        long? latency = received >= c.RequestTick ? received - c.RequestTick : null;
        long? age = received >= c.SourceAvailableTick ? received - c.SourceAvailableTick : null;
        var (digest, metadata, ppm) = Inspect(packet.RawPayload);
        string? reason = received < c.RequestTick ? "receiptBeforeRequest"
            : received >= c.DeadlineTick ? "lateReceipt"
            : age > oldestInput ? "staleSource"
            : metadata is null ? "invalidPayload"
            : !matches(metadata) ? "identityMismatch"
            : metadata.CalibrationProfile != profile || received < validFrom || received >= validUntil ? "incompatibleCalibrationFixture"
            : ppm is null ? "invalidDistribution" : null;

        return new(c.RequestId, c.SourceAvailableTick, c.RequestTick, c.DeadlineTick, c.AsOfTick,
            received, latency, age, digest, ppm is null ? "invalid" : "valid",
            reason is null ? "eligibleSyntheticEvidence" : "abstain", reason, reason is null ? ppm : null);
    }

    private static (string? Digest, Payload? Metadata, Probability? Ppm) Inspect(string raw)
    {
        try
        {
            var bytes = Utf8.GetBytes(raw);
            var hash = Hash(bytes);
            if (bytes.Length is 0 or > PacketByteLimit) return (hash, null, null);
            try
            {
                using var doc = JsonDocument.Parse(bytes, new JsonDocumentOptions { AllowDuplicateProperties = false, MaxDepth = 8 });
                if (doc.RootElement.ValueKind != JsonValueKind.Object) return (hash, null, null);
                RequireDecodableStrings(doc.RootElement);
                var dist = doc.RootElement.TryGetProperty("distributionPpm", out var vector) ? Decode(vector) : null;
                try
                {
                    return (hash, doc.RootElement.Deserialize<Payload>(QuoteReplayReader.Json), dist);
                }
                catch (JsonException) { return (hash, null, dist); }
            }
            catch (Exception error) when (error is JsonException or InvalidOperationException)
            {
                return (hash, null, null);
            }
        }
        catch (EncoderFallbackException) { return (null, null, null); }
    }

    private static void RequireDecodableStrings(JsonElement node)
    {
        // JsonDocument validates structure eagerly but may defer unescaping strings/names
        // (including invalid Unicode) until access. Keep that failure in the captured case.
        switch (node.ValueKind)
        {
            case JsonValueKind.Object:
                foreach (var member in node.EnumerateObject())
                {
                    _ = member.Name;
                    RequireDecodableStrings(member.Value);
                }
                break;
            case JsonValueKind.Array:
                foreach (var item in node.EnumerateArray()) RequireDecodableStrings(item);
                break;
            case JsonValueKind.String:
                _ = node.GetString();
                break;
        }
    }

    private static bool Matches(string id, Payload p) => p.SchemaVersion == 1 && p.RequestId == id &&
        UsesFixtureContract(p.Artifact, p.Prompt, p.InputSha256, p.Task, p.Basis, p.Origin, p.Instrument, p.Side, p.HorizonTicks);

    internal static Probability? Decode(JsonElement e)
    {
        if (e.ValueKind != JsonValueKind.Object || e.EnumerateObject().Count() != 3) return null;
        int Ppm(string key)
        {
            if (!e.TryGetProperty(key, out var v) || v.ValueKind != JsonValueKind.Number ||
                !v.TryGetInt32(out int n) || n is < 0 or > 1_000_000 ||
                v.GetRawText() != n.ToString(System.Globalization.CultureInfo.InvariantCulture))
                return -1;
            return n;
        }

        int target = Ppm("targetFirst"), stop = Ppm("stopFirst"), timeout = Ppm("timeout");
        return target >= 0 && stop >= 0 && timeout >= 0 && target + stop + timeout == 1_000_000
            ? new(target, stop, timeout) : null;
    }

    private static string Digest(string value) => Hash(Utf8.GetBytes(value));
    private static string Hash(byte[] value) => Convert.ToHexStringLower(SHA256.HashData(value));
    private static bool Id(string id) => id.Length is >= 1 and <= 32 && char.IsAsciiLetter(id[0]) &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
}
