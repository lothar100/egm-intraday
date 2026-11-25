using Egm.Snapshot;

namespace Egm.Omarchy.Preview;

internal static class ArchivedPaperPresentation
{
    internal static object Load(string path, string expectedSha256)
    {
        var r = Read(path, expectedSha256);
        return Present(r, expectedSha256);
    }

    internal static PaperRecap Read(string path, string expectedSha256)
    {
        if (!SnapshotCodec.IsDigest(expectedSha256))
            throw new InvalidDataException("Expected the paper recap SHA-256 from the saved-run handoff.");
        using var file = File.OpenRead(path);
        var bytes = new byte[PaperRecapCodec.ByteLimit + 1];
        int n = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (n > PaperRecapCodec.ByteLimit) throw new InvalidDataException("paperRecapByteLimit exceeded.");
        return PaperRecapCodec.Decode(bytes[..n], expectedSha256);
    }

    internal static object Present(PaperRecap r, string expectedSha256) => new
        {
            schemaVersion = 1,
            kind = "omarchyArchivedPaperSession",
            source = "localSavedPaperRecap",
            status = "endedNotCurrent",
            readOnly = true,
            controlsAvailable = false,
            liveAvailable = false,
            heading = "Saved paper session. Replay ended; this is not current state.",
            provenance = new
            {
                recapSha256 = expectedSha256, r.LedgerSha256, r.LedgerByteCount, r.QuoteSha256,
                r.ReproductionScenarioSha256, r.MaxQuoteAgeMs,
                check = "matchedExpectedRecapDigestAndShape",
                note = "This client does not rerun the ledger or authenticate the sender."
            },
            paper = new
            {
                actionCount = r.ActionCount,
                fillCount = r.Fills.Length,
                simulatedFills = r.Fills,
                bookedCash = r.BookedCash,
                cashLabel = "Booked simulated cash movement, not profit or loss.",
                markAvailable = false,
                markLabel = "No mark, opening balance or P&L is supplied by this paper replay.",
                finalRecordedExposure = new
                {
                    disposition = r.PositionUnits == 0 && r.WorkingOrder is null ? "flatInReplay" : "unresolvedAtReplayEnd",
                    heldUnits = r.PositionUnits,
                    workingOrder = r.WorkingOrder
                }
            },
            detail = new { r.QuoteCount, r.QuoteGateCounts, rejectedActions = r.Rejections }
        };
}
