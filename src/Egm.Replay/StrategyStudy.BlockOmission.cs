using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal static partial class StrategyStudy
{
    private const string BlockProtocol = "synthetic-paired-block-omission-v1";
    private const string RosterSha = "3af51e21e2e474ab784b2a5943c4e029cb7d843d083bbffc46f80a608e35ee15";

    private sealed record BlockRosterFile(int SchemaVersion, string Protocol, BlockRoster[] Rosters);
    private sealed record BlockRoster(string Case, string StudySha256, EvidenceBlock[] Blocks);
    private sealed record EvidenceBlock(string Id, string Split, BlockMember[] Members);
    private sealed record BlockMember(string SessionId, string QuoteEvidenceSha256);
    private sealed record KnownWindow(int OriginalOrdinal, string Split, string QuoteEvidenceSha256);
    private sealed record Contrast(int ExpectedWindows, int BothResolvedWindows, string[] UnresolvedSessionIds,
        decimal? CompleteNetDifference);
    private sealed record Omission(string BlockId, Contrast Omitted, Contrast Retained,
        decimal? FullMinusRetained, string Reconciliation);
    private sealed record OmissionScope(string Split, ArmPair Pair, Contrast Full, Omission[] Omissions);

    private static EvidenceBlock[] ReadBlockPlan(string path, string caseId, byte[] studyBytes,
        StudyInput input, JsonElement rawSessions)
    {
        var rosterBytes = PaperScenario.ReadBounded(path, "blockRosterByteLimit", 32 << 10);
        if (BlockHash(rosterBytes) != RosterSha)
            throw new InvalidDataException("Expected the independently sealed synthetic block roster.");
        var manifest = JsonSerializer.Deserialize<BlockRosterFile>(rosterBytes, QuoteReplayReader.Json);
        if (manifest is not { SchemaVersion: 1, Protocol: BlockProtocol, Rosters.Length: >= 1 and <= 8 } ||
            manifest.Rosters.Select(s => s.Case).Distinct(StringComparer.Ordinal).Count() != manifest.Rosters.Length)
            throw new InvalidDataException("Unexpected sealed synthetic block roster schema.");
        var selected = manifest.Rosters.SingleOrDefault(s => s.Case == caseId)
            ?? throw new InvalidDataException("Select one exact sealed block roster case.");
        if (BlockHash(studyBytes) != selected.StudySha256 || selected.Blocks.Length is < 1 or > 16)
            throw new InvalidDataException("Study bytes do not match the independently enrolled block roster.");

        // Key on the exact original capture, not an analyst's alias or an export of the row.
        // The pinned study bytes guarantee the lexical JSON encoding used for this witness.
        var native = new Dictionary<string, KnownWindow>(StringComparer.Ordinal);
        var nativeDigests = new HashSet<string>(StringComparer.Ordinal);
        for (int i = 0; i < input.Sessions.Length; i++)
        {
            var session = input.Sessions[i] ?? throw new InvalidDataException("Missing original native study window.");
            var digest = BlockHash(Encoding.UTF8.GetBytes(rawSessions[i].GetProperty("quotes").GetRawText()));
            if (!native.TryAdd(session.Id, new(i, session.Split, digest)) || !nativeDigests.Add(digest))
                throw new InvalidDataException("The pinned study repeats a native window or evidence identity.");
        }

        var blockIds = new HashSet<string>(StringComparer.Ordinal);
        var uniqueClaims = new Dictionary<string, (string Block, BlockMember Member)>(StringComparer.Ordinal);
        var assigned = new HashSet<string>(StringComparer.Ordinal);
        var normalized = new List<EvidenceBlock>();
        int receipts = 0, previousAssigned = -1;
        foreach (var block in selected.Blocks)
        {
            if (!Egm.Snapshot.SnapshotCodec.IsId(block.Id) || !blockIds.Add(block.Id) ||
                block.Split is not ("dev" or "eval"))
                throw new InvalidDataException("Expected one unique diagnostic block with an original study split.");
            var members = new List<BlockMember>();
            foreach (var member in block.Members)
            {
                if (++receipts > 64)
                    throw new InvalidDataException("Block membership observation limit exceeded.");
                if (uniqueClaims.TryGetValue(member.QuoteEvidenceSha256, out var prior))
                {
                    if (prior.Block != block.Id || prior.Member != member)
                        throw new InvalidDataException("Conflicting alias or block assignment for the same original window evidence.");
                    continue; // An exact copy in the same block contributes no observation or change.
                }
                if (!native.TryGetValue(member.SessionId, out var matching) ||
                    matching.Split != block.Split || matching.QuoteEvidenceSha256 != member.QuoteEvidenceSha256 ||
                    !assigned.Add(member.SessionId))
                    throw new InvalidDataException("Block membership did not match the exact source window and split.");
                if (matching.OriginalOrdinal <= previousAssigned ||
                    (members.Count != 0 && matching.OriginalOrdinal != previousAssigned + 1))
                    throw new InvalidDataException("A diagnostic block must be contiguous and follow original window order.");
                previousAssigned = matching.OriginalOrdinal;
                uniqueClaims.Add(member.QuoteEvidenceSha256, (block.Id, member));
                members.Add(member);
            }
            normalized.Add(block with { Members = members.ToArray() });
        }
        if (assigned.Count != native.Count)
            throw new InvalidDataException("The sealed roster must assign every original study window exactly once.");
        return normalized.ToArray();
    }

    private static object BlockOmissions(string inputSha, EvidenceBlock[] blocks, List<MatchedSession> matches)
    {
        if (blocks.SelectMany(b => b.Members.Select(m => m.SessionId)).ToHashSet(StringComparer.Ordinal)
            .SetEquals(matches.Select(s => s.Id)) is false)
            throw new InvalidDataException("The resolved native run did not match the verified roster.");
        var scopes = from split in new[] { "dev", "eval" }
                     from pair in Pairs
                     let cohort = matches.Where(x => x.Split == split).ToArray()
                     let full = ContrastFor(cohort, pair)
                     let omits = blocks.Where(b => b.Split == split).Select(b => OmitBlock(cohort, full, b, pair)).ToArray()
                     select new OmissionScope(split, pair, full, omits);
        var normalized = new { protocol = BlockProtocol, inputSha256 = inputSha, blocks };
        return new
        {
            schemaVersion = 1, kind = "syntheticPairedBlockOmission", protocol = BlockProtocol,
            nativeMatchedProtocol = Protocol, nativeMatchedProtocolSha256 = ProtocolSha256,
            inputSha256 = inputSha,
            normalizedRosterSha256 = BlockHash(JsonSerializer.SerializeToUtf8Bytes(normalized, QuoteReplayReader.Json)),
            syntheticOnly = true, independentMarketDaysProved = false, uncertaintyEstimated = false,
            tradingAuthority = false, rankingsComputed = false,
            blockBasis = "authoredWindowGroupsNotMarketDays",
            representedUtcDates = matches.Select(x => x.StartAtUtc.UtcDateTime.Date).Distinct().Count(),
            blocks, scopes = scopes.ToArray()
        };
    }

    private static Contrast ContrastFor(MatchedSession[] cohort, ArmPair pair)
    {
        var rows = cohort.Select(s => (s.Id, Outcome: s.Pairs.Single(p => p.Pair == pair).ResolvedNetDifference)).ToArray();
        var unresolved = rows.Where(x => !x.Outcome.HasValue).Select(x => x.Id).ToArray();
        return new(rows.Length, rows.Length - unresolved.Length, unresolved,
            rows.Length > 0 && unresolved.Length == 0 ? rows.Sum(x => x.Outcome!.Value) : null);
    }

    private static Omission OmitBlock(MatchedSession[] cohort, Contrast full, EvidenceBlock block, ArmPair pair)
    {
        var removed = block.Members.Select(m => m.SessionId).ToHashSet(StringComparer.Ordinal);
        var omitted = ContrastFor(cohort.Where(s => removed.Contains(s.Id)).ToArray(), pair);
        var retained = ContrastFor(cohort.Where(s => !removed.Contains(s.Id)).ToArray(), pair);
        if (omitted.ExpectedWindows != removed.Count ||
            omitted.ExpectedWindows + retained.ExpectedWindows != full.ExpectedWindows ||
            omitted.BothResolvedWindows + retained.BothResolvedWindows != full.BothResolvedWindows ||
            !full.UnresolvedSessionIds.ToHashSet(StringComparer.Ordinal)
                .SetEquals(omitted.UnresolvedSessionIds.Concat(retained.UnresolvedSessionIds)))
            throw new InvalidDataException("Window partition does not reconcile to the original matched cohort.");
        decimal? effect = full.CompleteNetDifference - retained.CompleteNetDifference;
        string revision = retained.ExpectedWindows == 0 ? "noRetainedContrast" :
            full.CompleteNetDifference is null ? "fullContrastUnresolved" :
            omitted.ExpectedWindows == 0 ? "noObservedWindowsOmitted" : "exactOmittedContribution";
        if ((effect.HasValue && effect.Value != (omitted.ExpectedWindows == 0 ? 0 : omitted.CompleteNetDifference)) ||
            (effect.HasValue && revision is not ("noObservedWindowsOmitted" or "exactOmittedContribution")))
            throw new InvalidDataException("Complete contrasts did not reconcile to the omitted native contribution.");
        return new(block.Id, omitted, retained, effect, revision);
    }

    private static string BlockHash(ReadOnlySpan<byte> bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
}
