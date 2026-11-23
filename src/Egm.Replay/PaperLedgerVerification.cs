using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal static class PaperLedgerVerification
{
    public static void Write(string quotePath, string scenarioPath, string ledgerPath, int maxQuoteAgeMs,
        QuoteReplayReader reader, Stream output)
    {
        using var candidate = PaperLedgerInput.OpenSnapshot(ledgerPath);
        var scenario = PaperScenario.Load(quotePath, scenarioPath);
        using var reproduction = new MemoryStream();
        using (var writer = new StreamWriter(reproduction, new UTF8Encoding(false), leaveOpen: true))
            new PaperOrderProcessor(new PaperLedger(writer)).Run(scenario, reader, maxQuoteAgeMs);

        var saved = candidate.GetBuffer().AsSpan(0, checked((int)candidate.Length));
        var expected = reproduction.GetBuffer().AsSpan(0, checked((int)reproduction.Length));
        CheckMatch(expected, saved);

        var receipt = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1,
            kind = "ledgerVerified",
            ledgerSha256 = Convert.ToHexStringLower(SHA256.HashData(saved)),
            byteCount = saved.Length
        });
        output.Write(receipt);
        output.WriteByte((byte)'\n');
    }

    private static void CheckMatch(ReadOnlySpan<byte> expected, ReadOnlySpan<byte> saved)
    {
        int offset = expected.CommonPrefixLength(saved);
        if (offset == expected.Length && offset == saved.Length)
            return;
        int line = 1 + saved[..offset].Count((byte)'\n');
        throw new InvalidDataException($"ledgerMismatch at byte {offset + 1}, line {line}.");
    }
}
