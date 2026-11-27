using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

internal static class RiskExposureAudit
{
    private sealed record Peak(int ActionIndex, long QuoteLine, int HeldUnits,
        int ContingentBuyUnits, int PotentialUnits);
    private sealed record CapRange(int FirstActionIndex, int LastActionIndex);
    private sealed record CapRejection(int ActionIndex, long QuoteLine, string? ActionId,
        string? OrderId, int RequestedUnits, int AvailableUnits);

    public static void Write(string quotes, string scenario, string policy, int age, QuoteReplayReader reader,
        Stream output)
    {
        // Reuse the canonical producer. It stages completion and enforces bounded fixture/action sizes.
        using var risk = new MemoryStream();
        RiskRehearsal.Run(quotes, scenario, policy, age, reader, risk);
        var digest = Convert.ToHexStringLower(SHA256.HashData(risk.GetBuffer().AsSpan(0, (int)risk.Length)));
        risk.Position = 0;

        using var lines = new StreamReader(risk);
        var ranges = new List<CapRange>();
        var rejections = new List<CapRejection>();
        Peak? peak = null;
        int previousPotential = 0, firstAtCap = 0, actionCount = 0;
        while (lines.ReadLine() is { } line)
        {
            using var rowDocument = JsonDocument.Parse(line);
            var row = rowDocument.RootElement;
            int Number(string field) => row.GetProperty(field).GetInt32();
            string? Text(string field) => row.GetProperty(field).GetString();

            int cap = Number("maxPotentialUnits");
            int potential = Number("potentialUnits");
            if (Text("kind") == "riskComplete")
            {
                if (Number("actionCount") != actionCount || lines.ReadLine() is not null)
                    throw new InvalidDataException("Unexpected canonical risk completion.");
                if (firstAtCap != 0)
                    ranges.Add(new(firstAtCap, actionCount));
                JsonSerializer.Serialize(output, new
                {
                    schemaVersion = 1, kind = "riskExposureAudit", syntheticOnly = true,
                    status = "endedNotCurrent", current = false, readOnly = true,
                    quoteSha256 = Text("quoteSha256"), scenarioSha256 = Text("scenarioSha256"),
                    maxQuoteAgeMs = Number("maxQuoteAgeMs"), maxPotentialUnits = cap,
                    riskReportSha256 = digest, actionCount, peak, atCapActionRanges = ranges,
                    capRejections = rejections,
                    terminal = new
                    {
                        heldUnits = Number("heldUnits"), contingentBuyUnits = Number("contingentBuyUnits"),
                        potentialUnits = potential, workingOrderId = Text("workingOrderId")
                    }
                }, QuoteReplayReader.Json);
                output.WriteByte((byte)'\n');
                return;
            }

            if (Text("kind") != "riskAction" || Number("index") != ++actionCount)
                throw new InvalidDataException("Unexpected canonical risk action.");
            long quoteLine = row.GetProperty("line").GetInt64();
            if (peak is null || potential > peak.PotentialUnits)
                peak = new(actionCount, quoteLine, Number("heldUnits"), Number("contingentBuyUnits"), potential);

            if (potential == cap)
            {
                if (firstAtCap == 0)
                    firstAtCap = actionCount;
            }
            else if (firstAtCap != 0)
            {
                ranges.Add(new(firstAtCap, actionCount - 1));
                firstAtCap = 0;
            }

            if (Text("outcome") == "rejected" && Text("reason") == "potentialUnitCap")
                rejections.Add(new(actionCount, quoteLine, Text("id"), Text("orderId"),
                    Number("units"), cap - previousPotential));
            previousPotential = potential;
        }
        throw new InvalidDataException("Missing canonical risk completion.");
    }
}
