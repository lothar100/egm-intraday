using System.Globalization;
using System.Numerics;
using System.Text.Json;
using Egm.Replay;
using static Egm.Replay.AccountReservationRehearsal;

namespace Egm.PortfolioCohortEvidence;

internal static class PortfolioCohorts
{
    private sealed record Reservation(string Id, string Instrument, string Strategy, int Cohort, int Units, string LimitCents);
    private sealed record SymbolState(CohortSymbol Opening, long ReservedUnits, BigInteger? CommonBasis)
    {
        internal BigInteger Combined => CommonBasis is { } cents
            ? (new BigInteger(Opening.HeldUnits!.Value) + Opening.OpeningBuyLeaves!.Value +
                Opening.OpeningSellLeaves!.Value + ReservedUnits) * Opening.Multiplier!.Value * cents
            : BigInteger.Zero; // only a verified zero can lack a mark in a known opening; such a symbol cannot be reserved
    }
    private sealed record Ledger(SymbolState[] Symbols, Reservation[] Reservations, BigInteger Combined);
    private sealed record Blocker(string Instrument, string Reason);

    internal static void Write(string[] args, Stream output)
    {
        var paths = Enumerable.Range(0, 6).Select(i => args[1 + 2 * i]).ToArray();
        var pins = Enumerable.Range(0, 6).Select(i => args[2 + 2 * i]).ToArray();
        WriteProof(paths, pins, output, null);
    }

    // Test observer is immediately before each actual immutable in-memory
    // state commit and can only see a genuinely admitted cohort.
    internal static void WriteProof(string[] paths, string[] pins, Stream output, Action<int, string[]>? committing)
    {
        var input = ReadCohortEvidence(paths, pins);
        Ledger? opening = null;
        if (input.OpeningTotal is { } total)
        {
            var symbols = input.Symbols.Select(s => new SymbolState(s, 0, s.MarkCents is { } mark ? new BigInteger(mark) : null)).ToArray();
            opening = new(symbols, [], Sum(symbols));
            if (opening.Combined != total)
                throw new InvalidDataException("Verified opening did not reproduce.");
        }

        Ledger? state = opening;
        var groups = new List<object>();
        foreach (var group in input.Legs.GroupBy(x => x.Cohort))
        {
            var legs = group.OrderBy(l => l.Id, StringComparer.Ordinal).ToArray();
            var before = state;
            var blockers = new List<Blocker>();
            BigInteger? projected = null;
            string decision;
            if (before is null)
                decision = "openingUnavailable";
            else if (before.Combined > input.Cap)
                decision = "existingFixtureCapBreach";
            else if (legs.Any(l => l.Bias == "short"))
            {
                blockers.AddRange(legs.GroupBy(l => l.Instrument, StringComparer.Ordinal)
                    .Where(x => x.Any(l => l.Bias == "short"))
                    .OrderBy(x => x.Key, StringComparer.Ordinal)
                    .Select(x => new Blocker(x.Key, x.Any(l => l.Bias == "long")
                        ? "opposingSameSymbolBias" : "unsupportedBearishBias")));
                decision = blockers.Any(x => x.Reason == "opposingSameSymbolBias")
                    ? "conflictNoReservation" : "unsupportedBiasNoReservation";
            }
            else
            {
                var relevant = legs.ToLookup(l => l.Instrument, StringComparer.Ordinal);
                var tentative = before.Symbols.Select(current =>
                {
                    string symbol = current.Opening.Instrument;
                    var candidates = relevant[symbol].ToArray();
                    if (candidates.Length == 0) return current;
                    if (current.Opening.MarkCents is not { } mark)
                        blockers.Add(new(symbol, "proposedSymbolMarkUnavailable"));
                    else if (current.Opening.AskCents is not { } ask)
                        blockers.Add(new(symbol, current.Opening.QuoteStatus ?? "proposalQuoteUnavailable"));
                    else
                    {
                        var prices = candidates.Select(l => Price(l.LimitCents!)).ToArray();
                        if (prices.Any(p => p < ask))
                            blockers.Add(new(symbol, "hypotheticalLimitBelowObservedAsk"));
                        else
                        {
                            var basis = BigInteger.Max(current.CommonBasis ?? mark, BigInteger.Max(ask, prices.Max()));
                            return current with
                            {
                                CommonBasis = basis,
                                ReservedUnits = checked(current.ReservedUnits + candidates.Sum(x => (long)x.Units))
                            };
                        }
                    }
                    return current;
                }).ToArray();

                if (blockers.Count != 0)
                    decision = "cohortEvidenceUnavailable";
                else
                {
                    projected = Sum(tentative);
                    if (projected > input.Cap)
                        decision = "portfolioFixtureCapBlocked";
                    else
                    {
                        var reserved = legs.Select(l => new Reservation(l.Id, l.Instrument, l.Strategy, l.Cohort, l.Units, l.LimitCents!)).ToArray();
                        var after = new Ledger(tentative, [..before.Reservations, ..reserved], projected.Value);
                        committing?.Invoke(group.Key, reserved.Select(x => x.Id).ToArray());
                        state = after;
                        decision = "reservedInFixture";
                    }
                }
            }

            var committedIds = ReferenceEquals(before, state) ? [] :
                state!.Reservations.Skip(before!.Reservations.Length).Select(x => x.Id).ToArray();
            groups.Add(new
            {
                cohort = group.Key, legs, decision, blockers = blockers.ToArray(), committedIds,
                hypotheticalWholeCohortCents = Wire(projected), before = Snapshot(before), after = Snapshot(state)
            });
        }

        var bytes = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "syntheticPortfolioCohortReservation",
            basis = "same-cut fixture held plus gross working leaves plus in-memory reserved buys",
            syntheticOnly = true, actualAccountVerified = false, entryAuthority = false, ordersGenerated = false,
            buyingPowerVerified = false, durableReservations = false, input.Scope, input.AccountCapCents,
            evidence = new { rosterSha256 = pins[0], accountTruthSha256 = pins[1], detailSha256 = pins[2],
                marksSha256 = pins[3], planSha256 = pins[4], quoteInventorySha256 = pins[5] },
            input.UnavailableInstruments, nativeEvidence = input.Symbols.Select(row => new
            {
                row.Instrument, row.QuoteStatus, row.NativeQuoteVerdict, row.PhysicalQuoteLine, row.QuoteSequence,
                row.QuoteSourceAtUtc, row.QuoteReceivedAtUtc, row.AskCents
            }).ToArray(),
            opening = Snapshot(opening), cohorts = groups, terminal = Snapshot(state)
        }, QuoteReplayReader.Json);
        output.Write(bytes);
        output.WriteByte((byte)'\n');
    }

    private static object? Snapshot(Ledger? book) => book is null ? null : new
    {
        heldPlusGrossLeavesAndReservationsCents = Wire(book.Combined),
        symbols = book.Symbols.Select(val => new
        {
            val.Opening.Instrument, val.Opening.Multiplier, val.Opening.HeldUnits,
            val.Opening.OpeningBuyLeaves, val.Opening.OpeningSellLeaves, val.ReservedUnits,
            commonBasisCents = Wire(val.CommonBasis), symbolCombinedCents = Wire(val.Combined)
        }).ToArray(),
        reservations = book.Reservations
    };

    private static BigInteger Price(string validated) => BigInteger.Parse(validated, CultureInfo.InvariantCulture);
    private static BigInteger Sum(SymbolState[] rows) => rows.Aggregate(BigInteger.Zero, (sum, row) => sum + row.Combined);
    private static string? Wire(BigInteger? amount) => amount?.ToString(CultureInfo.InvariantCulture);
}
