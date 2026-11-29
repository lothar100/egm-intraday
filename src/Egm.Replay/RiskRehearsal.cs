using Egm.Snapshot;
using System.Text;
using System.Text.Json;

namespace Egm.Replay;

internal sealed record RiskPolicy(string QuoteSha256, string ScenarioSha256, int MaxPotentialUnits, string PolicySha256)
{
    public static RiskPolicy Load(string path) =>
        DecodeCaptured(PaperScenario.ReadBounded(path, "policyByteLimit", 4096));

    internal static RiskPolicy DecodeCaptured(byte[] bytes)
    {
        try
        {
            using var doc = JsonDocument.Parse(bytes, new JsonDocumentOptions { AllowDuplicateProperties = false });
            var obj = doc.RootElement;
            if (obj.ValueKind != JsonValueKind.Object || obj.EnumerateObject().Count() != 4 ||
                obj.GetProperty("schemaVersion").GetInt32() != 1)
                throw new InvalidDataException("invalidPolicy: expected version 1 policy with exactly four fields.");
            int cap = obj.GetProperty("maxPotentialUnits").GetInt32();
            if (cap <= 0)
                throw new InvalidDataException("invalidPolicy: maxPotentialUnits must be positive.");
            return new(Digest(obj, "quoteSha256"), Digest(obj, "scenarioSha256"), cap, SnapshotCodec.Hash(bytes));
        }
        catch (Exception error) when (error is JsonException or KeyNotFoundException or InvalidOperationException or FormatException)
        {
            throw new InvalidDataException($"invalidPolicy: {error.Message}", error);
        }
    }

    private static string Digest(JsonElement obj, string name)
    {
        var digest = obj.GetProperty(name).GetString();
        if (digest is not { Length: 64 } || !digest.All(c => char.IsAsciiDigit(c) || c is >= 'a' and <= 'f'))
            throw new InvalidDataException($"invalidPolicy: invalid {name}.");
        return digest;
    }
}

internal class RiskRehearsal(TextWriter output, int cap) : PaperLedger(output)
{
    public static void Run(string quotes, string scenarioPath, string policyPath, int age,
        QuoteReplayReader reader, Stream destination, int? drainAfter = null)
    {
        var (scenario, policy) = LoadPinned(quotes, scenarioPath, policyPath);

        using var buffer = new MemoryStream();
        using (var writer = new StreamWriter(buffer, new UTF8Encoding(false), leaveOpen: true))
        {
            RiskRehearsal report = drainAfter is int after
                ? new DrainRehearsal(writer, policy.MaxPotentialUnits, after)
                : new RiskRehearsal(writer, policy.MaxPotentialUnits);
            new PaperOrderProcessor(report, policy.MaxPotentialUnits).Run(scenario, reader, age,
                report is DrainRehearsal drain ? drain.Boundary : null);
        }
        buffer.Position = 0;
        buffer.CopyTo(destination);
    }

    internal static (PaperScenario Scenario, RiskPolicy Policy) LoadPinned(string quotes, string scenarioPath, string policyPath)
    {
        var policy = RiskPolicy.Load(policyPath);
        var scenario = PaperScenario.Load(quotes, scenarioPath);
        if (policy.QuoteSha256 != scenario.QuoteSha256)
            throw new InvalidDataException("policyQuoteHash mismatch.");
        if (policy.ScenarioSha256 != scenario.ScenarioSha256)
            throw new InvalidDataException("policyScenarioHash mismatch.");
        return (scenario, policy);
    }

    public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
        int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
    {
        var exposure = Exposure(position, workingOrder);
        Write(new
        {
            schemaVersion = 1, kind = "riskAction", index, action.Line, action.Type, action.Id, action.OrderId,
            action.Side, action.Units, quoteResult = audit.Result, outcome, reason, originalIndex,
            workingOrderId = workingOrder?.OrderId, heldUnits = position, exposure.ContingentBuyUnits,
            exposure.PotentialUnits, maxPotentialUnits = cap
        });
    }

    public override void Complete(PaperScenario scenario, int maxQuoteAgeMs, int actionCount, int fillCount,
        int position, string? workingOrderId, IEnumerable<PaperOrder> orders)
    {
        var working = workingOrderId is null ? null : orders.Single(order => order.OrderId == workingOrderId);
        var exposure = Exposure(position, working);
        Write(new
        {
            schemaVersion = 1, kind = "riskComplete", index = actionCount + 1, scenario.QuoteSha256,
            scenario.ScenarioSha256, maxQuoteAgeMs, maxPotentialUnits = cap, actionCount, fillCount,
            workingOrderId, heldUnits = position, exposure.ContingentBuyUnits, exposure.PotentialUnits
        });
    }

    protected (int ContingentBuyUnits, long PotentialUnits) Exposure(int position, PaperOrder? working)
    {
        int contingent = working is { Side: "buy" } ? working.Outstanding : 0;
        long potential = (long)position + contingent;
        if (position < 0 || contingent < 0 || potential > cap)
            throw new InvalidDataException("Risk rehearsal exposure invariant failed.");
        return (contingent, potential);
    }
}
