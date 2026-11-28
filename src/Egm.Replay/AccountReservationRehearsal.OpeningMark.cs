using System.Text.Json;

namespace Egm.Replay;

internal static partial class AccountReservationRehearsal
{
    private const string OpeningMarkSha = "73604c9b4ca035db6ec89dbf91e8444090db516fcdcd26897b5c472e0e5f6d45";
    private sealed record OpeningMarkInput(int SchemaVersion, string Kind, Dictionary<string, OpeningMark[]> Samples);
    private sealed record OpeningMark(string Account, string Instrument, string Epoch, int Cursor, long SourceTick,
        long ReceivedTick, long EvaluationCutTick, string Currency, int MarkCents);
    private sealed record MarkedOpening(string Currency, int MarkCents, long HeldUnits, long BuyLeavesUnits,
        long SellLeavesUnits, long GrossHeldCents, long NetHeldCents, long GrossContingentCents,
        long SignedContingentCents, long CombinedGrossCents);

    internal static void WriteMarkedOpening(string continuity, string exactCase, string lineageSidecar,
        string markSidecar, string sample, Stream output)
    {
        var proof = ReadVerifiedOpening(continuity, exactCase, lineageSidecar);
        var raw = PaperScenario.ReadBounded(markSidecar, "openingMarkByteLimit", 32 << 10);
        if (Digest(raw) != OpeningMarkSha)
            throw new InvalidDataException("Expected the independently sealed synthetic opening mark fixture.");
        var marks = JsonSerializer.Deserialize<OpeningMarkInput>(raw, QuoteReplayReader.Json);
        if (marks is not { SchemaVersion: 1, Kind: "syntheticOpeningMark" } ||
            !marks.Samples.TryGetValue(sample, out var options))
            throw new InvalidDataException("Invalid synthetic opening mark sample.");

        string? reason = proof.Verdict;
        MarkedOpening? marked = null;
        long cut = proof.Observed.EvaluationCutTick;
        if (proof.Opening is { } opening && proof.Observed.Current is { } view)
        {
            // Projection withholds captures outside the independently validated historical cut.
            var visible = options.Where(m => m.ReceivedTick <= cut).ToArray();
            if (visible.Length == 0)
                reason = "markNotObservedAtCut";
            else if (visible.Any(m => m.Account != proof.Observed.Account || m.Instrument != proof.Observed.Instrument ||
                    m.Epoch != proof.Observed.Epoch || m.Cursor != view.Cursor || m.EvaluationCutTick != cut || m.Currency != "USD"))
                reason = "markIdentityMismatch";
            else if (visible.Any(m => m.SourceTick != view.SourceTick || m.ReceivedTick < m.SourceTick))
                reason = "markNotAtOpeningSourceCut";
            else if (visible.Length != 1)
                reason = "markEvidenceConflict";
            else if (visible[0].MarkCents <= 0)
                reason = "invalidMark";
            else
            {
                var mark = visible[0];
                long held = checked(opening.HeldUnits * mark.MarkCents);
                long grossLeaves = checked((opening.BuyLeavesUnits + opening.SellLeavesUnits) * mark.MarkCents);
                long signedLeaves = checked((opening.BuyLeavesUnits - opening.SellLeavesUnits) * mark.MarkCents);
                marked = new(mark.Currency, mark.MarkCents, opening.HeldUnits, opening.BuyLeavesUnits,
                    opening.SellLeavesUnits, held, held, grossLeaves, signedLeaves, checked(held + grossLeaves));
                reason = null;
            }
        }

        var report = new
        {
            schemaVersion = 1, kind = "syntheticMarkedOpeningExposure", syntheticOnly = true,
            singleInstrumentOnly = true, preAllocationOnly = true, actualAccountVerified = false, actionsGenerated = false,
            instrument = proof.Observed.Instrument, evaluationCutTick = cut,
            status = marked is null ? "unknown" : "knownFixtureOpening", reason, markedOpening = marked
        };
        output.Write(JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }
}
