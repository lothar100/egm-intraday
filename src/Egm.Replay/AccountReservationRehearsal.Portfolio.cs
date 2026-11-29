using System.Globalization;
using System.Numerics;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace Egm.Replay;

internal static partial class AccountReservationRehearsal
{
    private const int MaxPortfolioSymbols = 8;
    private const int PortfolioDocumentLimit = 256 << 10;
    private const string PortfolioClock = "synthetic-utc-ticks-v1";
    private const string PortfolioCurrency = "SYN";

    internal sealed record PortfolioScope(string Account, string Epoch, long Cursor,
        [property: JsonConverter(typeof(PortfolioUtcTimestampConverter))] DateTimeOffset CutAtUtc,
        string Currency, string ClockDomain);
    private sealed record CaptureClock(
        [property: JsonConverter(typeof(PortfolioUtcTimestampConverter))] DateTimeOffset SourceAtUtc,
        [property: JsonConverter(typeof(PortfolioUtcTimestampConverter))] DateTimeOffset ReceivedAtUtc);
    private sealed class PortfolioUtcTimestampConverter : JsonConverter<DateTimeOffset>
    {
        // The ordinary quote converter accepts platform ISO variations; this clock must never round a sub-tick.
        private static readonly Regex ExactTick = new(
            @"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,7})?(?:Z|\+00:00)\z",
            RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);

        public override DateTimeOffset Read(ref Utf8JsonReader reader, Type type, JsonSerializerOptions options)
        {
            if (reader.TokenType != JsonTokenType.String || !HasExactUtcSyntax(reader.GetString()) ||
                !reader.TryGetDateTimeOffset(out var timestamp))
                throw new JsonException("Expected explicit UTC at exact 100 ns or coarser precision.");
            return timestamp;
        }

        internal static bool HasExactUtcSyntax(string? value) =>
            value is { Length: >= 20 and <= 33 } && ExactTick.IsMatch(value);

        public override void Write(Utf8JsonWriter writer, DateTimeOffset value, JsonSerializerOptions options) =>
            writer.WriteStringValue(value.UtcDateTime);
    }
    private sealed record AgeLimit(long MaxSourceAgeTicks, long MaxReceiptAgeTicks);
    private sealed record ExpectedInstrument(string Instrument, string MarkSource, string MarkIdentity, int? Multiplier,
        CaptureClock ScaleClock);
    private sealed record PortfolioRoster(int SchemaVersion, string Kind, PortfolioScope Scope,
        string AccountSource, string DetailSource, AgeLimit AccountAge, AgeLimit ScaleAge, AgeLimit MarkAge,
        ExpectedInstrument[] Instruments);
    private sealed record WorkingVersion(string Id, string Side, int Leaves);
    private sealed record InstrumentTruth(string Instrument, int? HeldUnits, WorkingVersion[]? Working);
    private sealed record PortfolioTruth(int SchemaVersion, string Kind, PortfolioScope Scope, string Source,
        CaptureClock Clock, bool Reconciled, InstrumentTruth[] Instruments);
    private sealed record InstrumentDetail(string Instrument, Attribution[]? Attribution, OrderVersion[]? OrderVersions);
    private sealed record PortfolioDetail(int SchemaVersion, string Kind, PortfolioScope Scope, string Source,
        CaptureClock Clock, InstrumentDetail[] Instruments);
    private sealed record PortfolioMark(PortfolioScope Scope, string Instrument, string Source, string MarkIdentity,
        CaptureClock Clock, long? CentsPerUnderlyingUnit);
    private sealed record PortfolioMarks(int SchemaVersion, string Kind, PortfolioScope Scope, PortfolioMark[] Marks);
    private sealed record MarkEvidence(string Status, CaptureClock? Clock, long? CentsPerUnderlyingUnit);
    private sealed record PortfolioUnits(long HeldUnits, long WorkingBuyLeaves, long WorkingSellLeaves);
    private sealed record PortfolioNotional(BigInteger Held, BigInteger WorkingBuys, BigInteger WorkingSells)
    {
        private static string Wire(BigInteger val) => val.ToString(CultureInfo.InvariantCulture);
        internal BigInteger Combined => Held + WorkingBuys + WorkingSells;
        internal object Amounts() => new
        {
            HeldCents = Wire(Held),
            GrossWorkingBuyLeavesCents = Wire(WorkingBuys),
            GrossWorkingSellLeavesCents = Wire(WorkingSells),
            GrossWorkingLeavesCents = Wire(WorkingBuys + WorkingSells),
            SignedWorkingLeavesCents = Wire(WorkingBuys - WorkingSells),
            HeldPlusGrossWorkingLeavesCents = Wire(Held + WorkingBuys + WorkingSells)
        };

        public static PortfolioNotional operator +(PortfolioNotional left, PortfolioNotional right) =>
            new(left.Held + right.Held, left.WorkingBuys + right.WorkingBuys, left.WorkingSells + right.WorkingSells);
    }

    private static readonly PortfolioNotional ZeroNotional = new(BigInteger.Zero, BigInteger.Zero, BigInteger.Zero);

    private sealed record PortfolioObservation(ExpectedInstrument Member, PortfolioUnits? Units, string? UnitsProblem,
        string? ScaleProblem, MarkEvidence Mark, PortfolioNotional? Value);
    private sealed record PortfolioOpening(PortfolioRoster Roster, PortfolioTruth Truth, PortfolioDetail Detail,
        string? AccountProblem, string? MarkInventoryProblem, string[] UnavailableInstruments,
        PortfolioObservation[] Rows, PortfolioNotional? Total);

    private static PortfolioOpening ReadPortfolioOpening(string rosterPath, string rosterPin, string truthPath, string truthPin,
        string detailPath, string detailPin, string marksPath, string marksPin)
    {
        var roster = ReadPortfolio<PortfolioRoster>(rosterPath, rosterPin);
        var truth = ReadPortfolio<PortfolioTruth>(truthPath, truthPin);
        var detail = ReadPortfolio<PortfolioDetail>(detailPath, detailPin);
        var marks = ReadPortfolio<PortfolioMarks>(marksPath, marksPin);
        return ReconcilePortfolioOpening(roster, truth, detail, marks);
    }

    private static PortfolioOpening ReconcilePortfolioOpening(PortfolioRoster roster, PortfolioTruth truth,
        PortfolioDetail detail, PortfolioMarks marks)
    {
        ValidatePortfolio(roster, truth, detail, marks);

        var expected = roster.Instruments.Select(i => i.Instrument).ToHashSet(StringComparer.Ordinal);
        string? accountProblem = truth.Scope != roster.Scope || detail.Scope != roster.Scope
            || truth.Source != roster.AccountSource || detail.Source != roster.DetailSource ? "accountScopeOrSourceMismatch"
            : !SameRoster(truth.Instruments.Select(i => i.Instrument), expected)
                || !SameRoster(detail.Instruments.Select(i => i.Instrument), expected) ? "accountInventoryMismatch"
            : !truth.Reconciled ? "accountUnreconciled"
            : CaptureStatus(truth.Clock, roster.Scope.CutAtUtc, roster.AccountAge) is { } accountClockProblem
                ? "accountTruth" + accountClockProblem
            : CaptureStatus(detail.Clock, roster.Scope.CutAtUtc, roster.AccountAge) is { } detailClockProblem
                ? "accountDetail" + detailClockProblem
            : !UniqueVersions(truth.Instruments.SelectMany(i => i.Working ?? []).Select(o => o.Id))
                || !UniqueVersions(detail.Instruments.SelectMany(i => i.OrderVersions ?? []).Select(o => o.Id))
                ? "duplicateAccountVersionId" : null;
        string? markInventoryProblem = marks.Scope != roster.Scope ? "marksScopeMismatch"
            : marks.Marks.Any(m => !expected.Contains(m.Instrument)) ? "unexpectedMarkInstrument" : null;
        var accountTruth = truth.Instruments.ToLookup(i => i.Instrument, StringComparer.Ordinal);
        var accountDetail = detail.Instruments.ToLookup(i => i.Instrument, StringComparer.Ordinal);
        var markLookup = marks.Marks.ToLookup(m => m.Instrument, StringComparer.Ordinal);
        var total = ZeroNotional;
        var unavailable = new List<string>();
        var rows = roster.Instruments.OrderBy(i => i.Instrument, StringComparer.Ordinal).Select(member =>
        {
            var (units, unitsProblem) = accountProblem is not null ? (null, accountProblem)
                : ReconcilePortfolioSymbol(accountTruth[member.Instrument].Single(), accountDetail[member.Instrument].Single());
            var scaleProblem = CaptureStatus(member.ScaleClock, roster.Scope.CutAtUtc, roster.ScaleAge)
                ?? (member.Multiplier is null ? "MissingMultiplier" : null);
            var mark = markInventoryProblem is not null ? new MarkEvidence(markInventoryProblem, null, null)
                : CheckMark(roster, member, markLookup[member.Instrument].ToArray());
            PortfolioNotional? value = null;
            if (units is { } reconciled && scaleProblem is null)
            {
                if (mark.CentsPerUnderlyingUnit is { } cents)
                {
                    var perContract = new BigInteger(cents) * member.Multiplier!.Value;
                    value = new(reconciled.HeldUnits * perContract, reconciled.WorkingBuyLeaves * perContract,
                        reconciled.WorkingSellLeaves * perContract);
                }
                // Only independently reconciled flat state can be valued without a price.
                else if (mark.Status is "markAbsent" or "markPriceMissing"
                    && reconciled is { HeldUnits: 0, WorkingBuyLeaves: 0, WorkingSellLeaves: 0 })
                    value = ZeroNotional;
            }

            if (value is null) unavailable.Add(member.Instrument);
            else total += value;
            return new PortfolioObservation(member, units, unitsProblem, scaleProblem, mark, value);
        }).ToArray();

        return new(roster, truth, detail, accountProblem, markInventoryProblem, unavailable.ToArray(),
            rows, unavailable.Count == 0 ? total : null);
    }

    internal static void WritePortfolioExposure(string rosterPath, string rosterPin, string truthPath, string truthPin,
        string detailPath, string detailPin, string marksPath, string marksPin, Stream output)
    {
        var opening = ReadPortfolioOpening(rosterPath, rosterPin, truthPath, truthPin, detailPath, detailPin, marksPath, marksPin);
        var roster = opening.Roster;
        var report = new
        {
            SchemaVersion = 1,
            Kind = "syntheticPortfolioExposurePreflight",
            Basis = "held plus gross working-leaves notional at the fixture marks",
            SyntheticOnly = true,
            PreAllocationOnly = true,
            ActualAccountVerified = false,
            EntryAuthority = false,
            OrdersGenerated = false,
            roster.Scope,
            roster.AccountAge,
            roster.ScaleAge,
            roster.MarkAge,
            AccountTruthClock = opening.Truth.Clock,
            AccountDetailClock = opening.Detail.Clock,
            Evidence = new { RosterSha256 = rosterPin, AccountTruthSha256 = truthPin, DetailSha256 = detailPin, MarksSha256 = marksPin },
            Status = opening.Total is not null ? "knownSyntheticOpening" : "openingExposureUnknown",
            opening.AccountProblem,
            opening.MarkInventoryProblem,
            opening.UnavailableInstruments,
            Instruments = opening.Rows.Select(row => new
            {
                row.Member.Instrument,
                AccountStatus = row.UnitsProblem ?? "reconciledSyntheticUnits",
                row.Units,
                ScaleStatus = row.ScaleProblem is null ? "knownFixtureMultiplier" : "scale" + row.ScaleProblem,
                Multiplier = row.ScaleProblem is null ? row.Member.Multiplier : null,
                row.Member.ScaleClock,
                row.Mark,
                NotionalStatus = row.Value is null ? "unknown" : row.Mark.CentsPerUnderlyingUnit is null
                    ? "verifiedFlatWithoutPrice" : "knownMarkedNotional",
                Notional = row.Value?.Amounts()
            }).ToArray(),
            Portfolio = opening.Total?.Amounts()
        };
        var data = JsonSerializer.SerializeToUtf8Bytes(report, QuoteReplayReader.Json);
        output.Write(data);
        output.WriteByte((byte)'\n');
    }

    private static T ReadPortfolio<T>(string path, string pin) where T : class
    {
        if (pin.Length != 64 || !pin.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f'))
            throw new InvalidDataException("A separate lowercase SHA-256 pin is required for every portfolio document.");
        var data = PaperScenario.ReadBounded(path, "portfolioDocumentByteLimit", PortfolioDocumentLimit);
        if (!StringComparer.Ordinal.Equals(Digest(data), pin))
            throw new InvalidDataException("Portfolio document bytes do not match the independently supplied pin.");
        return JsonSerializer.Deserialize<T>(data, QuoteReplayReader.Json)
            ?? throw new InvalidDataException("Expected a versioned portfolio document.");
    }

    private static void ValidatePortfolio(PortfolioRoster roster, PortfolioTruth truth, PortfolioDetail detail, PortfolioMarks marks)
    {
        if (roster is not { SchemaVersion: 1, Kind: "syntheticPortfolioRoster" }
            || truth is not { SchemaVersion: 1, Kind: "syntheticPortfolioTruth" }
            || detail is not { SchemaVersion: 1, Kind: "syntheticPortfolioDetail" }
            || marks is not { SchemaVersion: 1, Kind: "syntheticPortfolioMarks" })
            throw new InvalidDataException("Expected four distinct v1 synthetic portfolio documents.");
        if (!ValidScopeSyntax(roster.Scope) || roster.Scope is not { Currency: PortfolioCurrency, ClockDomain: PortfolioClock }
            || !ValidScopeSyntax(truth.Scope) || !ValidScopeSyntax(detail.Scope) || !ValidScopeSyntax(marks.Scope)
            || !Identifier(roster.AccountSource) || !Identifier(roster.DetailSource)
            || !Identifier(truth.Source) || !Identifier(detail.Source)
            || !ValidAge(roster.AccountAge) || !ValidAge(roster.ScaleAge) || !ValidAge(roster.MarkAge))
            throw new InvalidDataException("Expected explicit bounded synthetic scope and separate age limits.");
        if (StringComparer.OrdinalIgnoreCase.Equals(roster.AccountSource, roster.DetailSource))
            throw new InvalidDataException("Account truth and detail require distinct fixture observer identities.");
        if (roster.Instruments.Length is < 2 or > MaxPortfolioSymbols
            || truth.Instruments.Length > MaxPortfolioSymbols || detail.Instruments.Length > MaxPortfolioSymbols
            || marks.Marks.Length > MaxPortfolioSymbols * 2
            || roster.Instruments.Any(i => i is null || !Identifier(i.Instrument) || !Identifier(i.MarkSource)
                || !Identifier(i.MarkIdentity) || i.Multiplier <= 0)
            || !UniqueVersions(roster.Instruments.Select(i => i.Instrument))
            || !UniqueVersions(roster.Instruments.Select(i => i.MarkIdentity)))
            throw new InvalidDataException("Expected two through eight distinct roster instruments and mark identities.");
        if (truth.Instruments.Any(i => i is null || !Identifier(i.Instrument) || i.HeldUnits < 0
                || i.Working is { Length: > MaxRows } || i.Working?.Any(o => o is null || !Identifier(o.Id)
                    || o.Side is not ("buy" or "sell") || o.Leaves <= 0) == true)
            || detail.Instruments.Any(i => i is null || !Identifier(i.Instrument))
            || marks.Marks.Any(m => m is null || !ValidScopeSyntax(m.Scope) || !Identifier(m.Instrument)
                || !Identifier(m.Source) || !Identifier(m.MarkIdentity) || m.CentsPerUnderlyingUnit <= 0))
            throw new InvalidDataException("Invalid holdings, working version, detail, or mark syntax.");
        foreach (var i in detail.Instruments)
            ValidateAccountShape(new Account(true, null, i.Attribution, i.OrderVersions));
    }

    private static bool ValidScopeSyntax(PortfolioScope scope) =>
        Identifier(scope.Account) && Identifier(scope.Epoch) && scope.Cursor >= 0 &&
        Identifier(scope.Currency) && Identifier(scope.ClockDomain);

    private static bool ValidAge(AgeLimit age) =>
        age.MaxSourceAgeTicks is >= 0 and <= TimeSpan.TicksPerDay * 30 &&
        age.MaxReceiptAgeTicks is >= 0 and <= TimeSpan.TicksPerDay * 30;

    private static string? CaptureStatus(CaptureClock clock, DateTimeOffset cut, AgeLimit age) =>
        clock.ReceivedAtUtc > cut ? "ReceiptAfterCut"
        : clock.SourceAtUtc > clock.ReceivedAtUtc ? "SourceAfterReceipt"
        : (cut - clock.SourceAtUtc).Ticks > age.MaxSourceAgeTicks ? "SourceStale"
        : (cut - clock.ReceivedAtUtc).Ticks > age.MaxReceiptAgeTicks ? "ReceiptStale"
        : null;

    private static bool UniqueVersions(IEnumerable<string> ids)
    {
        var seen = new HashSet<string>(StringComparer.Ordinal);
        return ids.All(seen.Add);
    }

    private static bool SameRoster(IEnumerable<string> ids, HashSet<string> expected)
    {
        var seen = new HashSet<string>(StringComparer.Ordinal);
        return ids.All(id => expected.Contains(id) && seen.Add(id)) && seen.Count == expected.Count;
    }

    private static (PortfolioUnits?, string?) ReconcilePortfolioSymbol(InstrumentTruth truth, InstrumentDetail detail)
    {
        if (truth.HeldUnits is not { } held || truth.Working is not { } expected)
            return (null, "missingHeldOrWorkingTruth");
        // The legacy validator reports a first fault within a check phase. Use canonical version order
        // for this new report so reversing a supplied array cannot select a different reason.
        var versions = detail.OrderVersions?.OrderBy(o => o.Id, StringComparer.Ordinal).ToArray();
        var (exposure, problem) = Reconcile(new Account(true, held, detail.Attribution, versions));
        if (exposure is null) return (null, problem);
        var found = versions!.Where(o => o.Leaves != 0).Select(o => new WorkingVersion(o.Id, o.Side, o.Leaves));
        if (!expected.OrderBy(o => o.Id, StringComparer.Ordinal).SequenceEqual(found))
            return (null, "workingVersionTruthMismatch");
        return (new(exposure.HeldUnits, exposure.BuyLeavesUnits, exposure.SellLeavesUnits), null);
    }

    private static MarkEvidence CheckMark(PortfolioRoster roster, ExpectedInstrument member, PortfolioMark[] found)
    {
        if (found.Length == 0) return new("markAbsent", null, null);
        if (found.Length != 1) return new("markAmbiguous", null, null);
        var m = found[0];
        if (m.Scope != roster.Scope || m.MarkIdentity != member.MarkIdentity || m.Source != member.MarkSource)
            return new("markIdentityOrScopeMismatch", null, null);
        if (CaptureStatus(m.Clock, roster.Scope.CutAtUtc, roster.MarkAge) is { } cause)
            return new("mark" + cause, m.Clock, null);
        return m.CentsPerUnderlyingUnit is null ? new("markPriceMissing", m.Clock, null)
            : new("knownFixtureMark", m.Clock, m.CentsPerUnderlyingUnit);
    }
}
