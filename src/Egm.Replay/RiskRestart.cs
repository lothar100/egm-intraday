using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal static class RiskRestart
{
    internal static void Write(string quotes, string scenario, string policy, string prefixPath,
        string? receiptPath, int age, QuoteReplayReader reader, Stream output)
    {
        byte[] prefix = PaperScenario.ReadBounded(prefixPath, "prefixByteLimit", 8 * 1024 * 1024);
        byte[]? receipt = receiptPath is null ? null : PaperScenario.ReadBounded(receiptPath, "checkpointByteLimit", 4096);
        using var report = new MemoryStream();
        RiskRehearsal.Run(quotes, scenario, policy, age, reader, report);
        var bytes = report.GetBuffer().AsSpan(0, checked((int)report.Length));
        // The producer supplies one LF after each action and then one LF-terminated summary.
        int summaryOffset = bytes[..^1].LastIndexOf((byte)'\n') + 1;
        if (prefix.Length > summaryOffset || (prefix.Length != 0 && prefix[^1] != (byte)'\n') ||
            !bytes.StartsWith(prefix))
            throw new InvalidDataException("riskPrefixMismatch: expected complete leading risk action rows.");

        using var completion = JsonDocument.Parse(report.GetBuffer().AsMemory(summaryOffset, bytes.Length - summaryOffset));
        var summary = completion.RootElement;
        byte[] encoded = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "riskReplayCheckpoint",
            quoteSha256 = summary.GetProperty("quoteSha256").GetString(),
            scenarioSha256 = summary.GetProperty("scenarioSha256").GetString(),
            maxQuoteAgeMs = summary.GetProperty("maxQuoteAgeMs").GetInt32(),
            maxPotentialUnits = summary.GetProperty("maxPotentialUnits").GetInt32(),
            actionCount = summary.GetProperty("actionCount").GetInt32(),
            retainedActionCount = prefix.AsSpan().Count((byte)'\n'),
            retainedByteCount = prefix.Length, retainedSha256 = Digest(prefix), reportSha256 = Digest(bytes)
        });
        if (receipt is null)
        {
            output.Write(encoded);
            output.WriteByte((byte)'\n');
            return;
        }
        if (receipt.Length != encoded.Length + 1 || receipt[^1] != (byte)'\n' ||
            !receipt.AsSpan(0, encoded.Length).SequenceEqual(encoded))
            throw new InvalidDataException("riskCheckpointMismatch: receipt differs from the verified replay and prefix.");
        output.Write(bytes[prefix.Length..]);
    }

    private static string Digest(ReadOnlySpan<byte> bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
}
