using Egm.Snapshot;
using System.Security.Cryptography;
using System.Text.Json;

namespace Egm.Replay;

// A historical evidence fold. Amendments modify this derived view, not the original paper simulator.
internal static class SyntheticExecutionAdjustments
{
    private const string Protocol = "synthetic-execution-amendments-v1";
    private const string QuoteSha = "4de38f3d6b514920ac9db453c1fd8bad07fdeb7b717b4dd6b3d4707551187d4e";
    private const string ScenarioSha = "fb7f73c99eab63d457c423608bc03e60aaf21b4d6ed102607be30f7b05cb2aa5";
    private const string LedgerSha = "6f12ebfdf172f410ed7e53ecdd3fdedd1f3922718aa311babba3bcbd9325486b";
    private const int QuoteAgeMs = 250;
    private const int MaxReceipts = 128;

    private sealed record Tape(int SchemaVersion, string Protocol, string QuoteSha256, string ScenarioSha256,
        string LedgerSha256, int MaxQuoteAgeMs, Amendment[] Receipts);
    private sealed record Link(string Kind, string Id);
    private sealed record Amendment(int Sequence, string Id, string Operation, string RootFillId,
        string OrderId, string Side, Link Parent, int? Units, int? PriceCents);
    private sealed record OriginalExecution(PaperFill Fill, int ActionIndex, long QuoteLine);
    private sealed record Version(Link Head, PaperFill? Effective);
    private sealed record EffectiveExecution(OriginalExecution Original, Version Current);
    private sealed record OrderEffect(string Id, int RequestedUnitsAtOriginalEnd, int CanceledUnitsAtOriginalEnd,
        long EffectiveFillUnits, bool EffectiveExceedsOriginalRequest);
    private sealed record Balance(long EffectiveNetUnits, string GrossBuyCost, string GrossSellProceeds,
        string GrossNetCashMovement, bool NegativeDerivedUnits, OrderEffect[] Orders);
    private sealed record ReceiptResult(int PhysicalReceipt, Amendment Receipt, string Result,
        int FirstPhysicalReceipt, Version CurrentRoot, Balance Derived);

    private sealed class CanonicalCapture(TextWriter output) : PaperLedger(output)
    {
        public List<OriginalExecution> Roots { get; } = [];
        public PaperOrder[] Orders { get; private set; } = [];
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? workingOrder, int position)
        {
            base.Action(index, action, audit, outcome, reason, originalIndex, fill, order, workingOrder, position);
            if (outcome == "accepted" && fill is not null) Roots.Add(new(fill, index, audit.Line));
        }
        public override void Complete(PaperScenario scenario, int age, int actionCount, int fillCount,
            int position, string? workingOrderId, IEnumerable<PaperOrder> orders)
        {
            Orders = orders.OrderBy(o => o.OrderId, StringComparer.Ordinal).ToArray();
            base.Complete(scenario, age, actionCount, fillCount, position, workingOrderId, Orders);
        }
    }

    internal static void Write(string quotes, string scenarioPath, string ledgerPath, string tapePath, Stream output)
    {
        var tapeBytes = PaperScenario.ReadBounded(tapePath, "executionAmendmentByteLimit", 64 << 10);
        var tape = JsonSerializer.Deserialize<Tape>(tapeBytes, QuoteReplayReader.Json);
        if (tape is not { SchemaVersion: 1 } || tape.Protocol != Protocol || tape.QuoteSha256 != QuoteSha ||
            tape.ScenarioSha256 != ScenarioSha || tape.LedgerSha256 != LedgerSha || tape.MaxQuoteAgeMs != QuoteAgeMs ||
            tape.Receipts.Length > MaxReceipts)
            throw new InvalidDataException("Expected the fixed synthetic execution lineage and bounded receipt tape.");
        var scenario = PaperScenario.Load(quotes, scenarioPath);
        using var original = PaperLedgerInput.OpenSnapshot(ledgerPath);
        var originalBytes = original.GetBuffer().AsSpan(0, checked((int)original.Length));
        if (scenario.QuoteSha256 != QuoteSha || scenario.ScenarioSha256 != ScenarioSha || Digest(originalBytes) != LedgerSha)
            throw new InvalidDataException("Original synthetic quote/scenario/ledger pin mismatch.");
        CanonicalCapture? captured = null;
        PaperLedgerVerification.ReproduceAndVerify(original, scenario, QuoteAgeMs, new QuoteReplayReader(QuoteAgeMs),
            writer => captured = new CanonicalCapture(writer));

        var roots = captured!.Roots.ToDictionary(r => r.Fill.Id, StringComparer.Ordinal);
        var current = roots.ToDictionary(r => r.Key, r => new Version(new("rootFill", r.Key), r.Value.Fill), StringComparer.Ordinal);
        var initial = Fold(current.Values, captured.Orders);
        var seen = new Dictionary<string, (Amendment Event, int Ordinal)>(StringComparer.Ordinal);
        var history = new List<ReceiptResult>(tape.Receipts.Length);
        foreach (var (a, index) in tape.Receipts.Select((a, i) => (a, i + 1)))
        {
            Validate(a);
            if (seen.TryGetValue(a.Id, out var prior))
            {
                if (prior.Event != a) throw new InvalidDataException($"Conflicting amendment ID at receipt {index}.");
                history.Add(new(index, a, "identicalRetry", prior.Ordinal, current[a.RootFillId], Fold(current.Values, captured.Orders)));
                continue;
            }

            if (a.Sequence != seen.Count + 1 || !roots.TryGetValue(a.RootFillId, out var root) ||
                root.Fill.OrderId != a.OrderId || root.Fill.Side != a.Side)
                throw new InvalidDataException($"Amendment sequence or immutable fill identity mismatch at receipt {index}.");
            var old = current[a.RootFillId];
            if (old.Head != a.Parent || old.Effective is null)
                throw new InvalidDataException($"Amendment must reference a current effective version at receipt {index}.");
            var next = new Version(new("amendment", a.Id), a.Operation == "bust" ? null :
                root.Fill with { Units = a.Units!.Value, Price = a.PriceCents!.Value / 100m });
            current[a.RootFillId] = next;
            seen.Add(a.Id, (a, index));
            history.Add(new(index, a, a.Operation == "bust" ? "bustApplied" : "correctionApplied",
                index, next, Fold(current.Values, captured.Orders)));
        }

        var final = Fold(current.Values, captured.Orders);
        output.Write(JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticExecutionAdjustmentHistory", syntheticOnly = true, protocol = Protocol,
            sourceLedgerSha256 = LedgerSha, sourceQuoteSha256 = QuoteSha, sourceScenarioSha256 = ScenarioSha,
            tapeSha256 = Digest(tapeBytes), accountStateVerified = false, orderStateModified = false,
            riskCapacityInferred = false, fixtureEvidenceDiscrepancy = final.NegativeDerivedUnits ||
                final.Orders.Any(o => o.EffectiveExceedsOriginalRequest),
            originalOrders = captured.Orders, originalDerived = initial, uniqueAmendments = seen.Count,
            receipts = history, finalExecutions = captured.Roots.Select(f =>
                new EffectiveExecution(f, current[f.Fill.Id])).ToArray(), finalDerived = final
        }, QuoteReplayReader.Json));
        output.WriteByte((byte)'\n');
    }

    private static void Validate(Amendment a)
    {
        if (a is null || !Tag(a.Id) || !Tag(a.RootFillId) || !Tag(a.OrderId) || a.Side is not ("buy" or "sell") ||
            a.Parent is not { Kind: "rootFill" or "amendment" } || !Tag(a.Parent.Id)
            || !(a.Operation switch
            {
                "correct" => a.Units is > 0 && a.PriceCents is > 0 and <= 1_000_000,
                "bust" => a.Units is null && a.PriceCents is null,
                _ => false
            }))
            throw new InvalidDataException("Invalid typed synthetic execution amendment.");
    }

    private static Balance Fold(IEnumerable<Version> versions, PaperOrder[] orders)
    {
        var fills = versions.Select(v => v.Effective).OfType<PaperFill>().ToArray();
        var buys = fills.Where(f => f.Side == "buy").ToArray();
        var sells = fills.Where(f => f.Side == "sell").ToArray();
        long net = buys.Sum(f => (long)f.Units) - sells.Sum(f => (long)f.Units);
        var grossBuy = buys.Aggregate(System.Numerics.BigInteger.Zero, (v, f) => v + PaperMoney.Scaled(f.Price) * f.Units);
        var grossSell = sells.Aggregate(System.Numerics.BigInteger.Zero, (v, f) => v + PaperMoney.Scaled(f.Price) * f.Units);
        var effects = orders.Select(o =>
        {
            long effective = fills.Where(f => f.OrderId == o.OrderId).Sum(f => (long)f.Units);
            return new OrderEffect(o.OrderId, o.Original, o.Canceled, effective, effective > o.Original);
        }).ToArray();
        return new(net, PaperMoney.Format(grossBuy), PaperMoney.Format(grossSell), PaperMoney.Format(grossSell-grossBuy), net<0, effects);
    }

    private static string Digest(ReadOnlySpan<byte> data) => Convert.ToHexStringLower(SHA256.HashData(data));
    private static bool Tag(string id) => id.Length is >= 1 and <= 32 && char.IsAsciiLetter(id[0]) &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
}
