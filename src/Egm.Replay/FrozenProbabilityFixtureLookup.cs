using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// A sealed authored lookup, not a provider, inference, live cache or trading input.
internal static class FrozenProbabilityFixtureLookup
{
    private const string CatalogPin = "38d5d17f1e4e3bee3a678792b8c3936db9ef9b838175b78447aea11acb257dc9";
    private const string FutureOmittedPin = "34126f9fd9c62dc7d73c53a303fec6c2438ea0f700e294a8087f3323e41e9355";
    private const string ResponseSchema = "probability-ppm-response-v1";
    private const int ByteLimit = 128 << 10;
    private const int MaxRows = 64;
    private static ReadOnlySpan<byte> KeyDomain => "egm:frozen-probability-request:v1\0"u8;

    // This declaration order is part of the exact, ASCII-input canonical identity wire.
    private sealed record Key(string FixtureRoute, string ModelRevision, string ModelArtifact, string PromptVersion,
        string OutputSchema, string InferenceOptionsSha256, string RunIdentity, string StrategyRevision,
        string StrategyBuildSha256, string InputSha256, string Task, string Basis, string HorizonOrigin,
        string Instrument, string Side, int HorizonTicks, string RequestId, long SourceAvailableTick, long RequestTick,
        long DeadlineTick);
    private sealed record Capture(long ObserverReceivedTick, string RawPayload);
    private sealed record Entry(Key Key, Capture? Capture);
    private sealed record Catalog(int SchemaVersion, string SnapshotUtf8, string SnapshotSha256, Entry[] Entries);
    private sealed record Query(string QueryId, long AsOfTick, Key Key);
    private sealed record QueryWire(int SchemaVersion, Query[] Queries);
    private sealed record Row(string QueryId, string RequestKeySha256, bool VisibleFixtureHit,
        ProbabilityReceiptRehearsal.Result Validation);

    internal static void Write(string catalogPath, string queryPath, Stream output)
    {
        var catalogRaw = PaperScenario.ReadBounded(catalogPath, "fixtureCatalogByteLimit", ByteLimit);
        if (Hash(catalogRaw) is not (CatalogPin or FutureOmittedPin))
            throw new InvalidDataException("Expected an independently pinned synthetic fixture catalog.");
        var catalog = JsonSerializer.Deserialize<Catalog>(catalogRaw, QuoteReplayReader.Json);
        if (catalog is not { SchemaVersion: 1, Entries.Length: >= 1 and <= MaxRows })
            throw new InvalidDataException("Invalid sealed fixture catalog inventory.");
        ProbabilityReceiptRehearsal.RequirePinnedSnapshot(catalog.SnapshotUtf8, catalog.SnapshotSha256);

        var index = new Dictionary<string, Entry>(StringComparer.Ordinal);
        foreach (var e in catalog.Entries)
        {
            if (e is null) throw new InvalidDataException("Invalid sealed fixture catalog entry.");
            ValidateKey(e.Key, e.Key.RequestTick, e.Capture?.ObserverReceivedTick);
            if (e.Key.OutputSchema != ResponseSchema ||
                !ProbabilityReceiptRehearsal.UsesFixtureContract(e.Key.ModelArtifact, e.Key.PromptVersion,
                    e.Key.InputSha256, e.Key.Task, e.Key.Basis, e.Key.HorizonOrigin, e.Key.Instrument, e.Key.Side,
                    e.Key.HorizonTicks))
                throw new InvalidDataException("Catalog entry is outside the original synthetic validator contract.");
            if (!index.TryAdd(Digest(e.Key), e))
                throw new InvalidDataException("Duplicate full request key or key digest in sealed fixture catalog.");
        }
        var queryRaw = PaperScenario.ReadBounded(queryPath, "fixtureQueryByteLimit", ByteLimit);
        var queries = JsonSerializer.Deserialize<QueryWire>(queryRaw, QuoteReplayReader.Json);
        if (queries is not { SchemaVersion: 1, Queries.Length: >= 1 and <= MaxRows })
            throw new InvalidDataException("Invalid synthetic fixture query inventory.");
        var used = new HashSet<string>(StringComparer.Ordinal);
        var rows = queries.Queries.Select(q =>
        {
            if (q is null || !Token(q.QueryId) || !used.Add(q.QueryId))
                throw new InvalidDataException("Missing or duplicate synthetic fixture query identity.");
            ValidateKey(q.Key, q.AsOfTick, null);
            var key = q.Key;
            var digest = Digest(key);
            // A digest alone is not a match. Do not expose future entries, table membership or catalog identity.
            var capture = index.TryGetValue(digest, out var entry) && entry.Key == key &&
                entry.Capture is { } exact && exact.ObserverReceivedTick <= q.AsOfTick ? exact : null;
            var result = ProbabilityReceiptRehearsal.CheckFrozenLookup(key.RequestId, key.SourceAvailableTick,
                key.RequestTick, key.DeadlineTick, q.AsOfTick, capture?.ObserverReceivedTick, capture?.RawPayload);
            return new Row(q.QueryId, digest, capture is not null, result);
        }).ToArray();

        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "frozenSyntheticProbabilityFixtureLookup", syntheticOnly = true,
            identityProtocol = "egm:frozen-probability-request:v1", providerCallsMade = 0, inferencePerformed = false,
            tradingAuthority = false, calibrationMeasured = false, rows
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static void ValidateKey(Key key, long asOf, long? received)
    {
        if (!new[] { key.FixtureRoute, key.ModelRevision, key.ModelArtifact, key.PromptVersion, key.OutputSchema,
            key.RunIdentity, key.StrategyRevision, key.Task, key.Basis, key.HorizonOrigin, key.Instrument, key.Side }.All(Token)
            || !Sha(key.InferenceOptionsSha256) || !Sha(key.StrategyBuildSha256) || !Sha(key.InputSha256) ||
            key.HorizonTicks is < 1 or > 10_000)
            throw new InvalidDataException("Expected an explicit immutable full synthetic request key with no defaults.");
        ProbabilityReceiptRehearsal.RequireRequestClock(key.RequestId, key.SourceAvailableTick, key.RequestTick,
            key.DeadlineTick, asOf, received);
    }

    private static string Digest(Key key)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        hash.AppendData(KeyDomain);
        hash.AppendData(JsonSerializer.SerializeToUtf8Bytes(key, QuoteReplayReader.Json));
        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }

    private static string Hash(byte[] raw) => Convert.ToHexStringLower(SHA256.HashData(raw));
    private static bool Token(string? value) => value is { Length: >= 1 and <= 64 } &&
        value.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-' or '.');
    private static bool Sha(string? value) => value is { Length: 64 } &&
        value.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f');
}
