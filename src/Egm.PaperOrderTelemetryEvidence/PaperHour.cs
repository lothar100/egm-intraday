using Egm.Snapshot;
using System.Text.Json;
using Egm.Replay;

internal static class PaperHour
{
    private const string Symbol = "TEST", Source = "synthetic-hour";
    private const int Last = 720, Seconds = 5, Age = 250, Cap = 6;
    private static readonly DateTimeOffset Origin = new(2026, 1, 5, 14, 30, 0, TimeSpan.Zero);
    private static readonly string[] Regimes =
        ["Steady opening", "Rising prices", "Wider spread", "Faster moves", "Price drift", "Quote interruption", "Recovery", "Quiet finish"];
    private sealed record Forecast(string Status, long SourceMs, long DeadlineMs, long DisplayCutMs, long? ObserverMs, int[]? Ppm);
    private sealed record ActionState(int Index, string Id, string OrderId, string Type, string? Side, int? Units,
        string Outcome, string? Reason, PaperUnitCapEvaluation? Cap, PaperFill? Fill);
    private sealed record Cut(int Index, long ElapsedMs, string Instrument, long Sequence, string Regime,
        decimal? Bid, decimal? Ask, QuoteResult QuoteStatus, string RawQuoteSha256, int Held, PaperOrder? Working,
        ActionState[] Actions, Forecast Forecast, bool Complete);

    private sealed class Callback() : PaperLedger(TextWriter.Null)
    {
        internal PaperFill? LastFill;
        internal int Calls, Completed, FillCount;
        public override void Action(int index, PaperAction action, QuoteAudit audit, string outcome, string? reason,
            int? originalIndex, PaperFill? fill, PaperOrder? order, PaperOrder? work, int position)
        {
            if (index != ++Calls) throw new InvalidDataException("Native action callback order changed.");
            LastFill = fill;
        }
        public override void Complete(PaperScenario scenario, int age, int actions, int fills,
            int position, string? workingOrderId, IEnumerable<PaperOrder> orders)
        {
            if (actions != Calls || scenario.Quotes.Length != Last + 1 || age != Age)
                throw new InvalidDataException("No exact native terminal receipt.");
            Completed++;
            FillCount = fills;
        }
    }

    private static HourOwnership.Planned[] Plan =>
    [
        new("momentum",new(12,"submit","A01","Bcap","buy",9)),
        new("momentum",new(30,"submit","A02","B01","buy",4)),
        new("range",new(39,"submit","A03","Bbusy","buy",1)),
        new("momentum",new(48,"fill","F01","B01",null,2)),
        new("momentum",new(55,"requestCancel","A04","B01",null,null)),
        new("momentum",new(62,"fill","F02","B01",null,1)),
        new("momentum",new(72,"confirmCancel","C01","B01",null,null)),
        new("momentum",new(90,"submit","A05","S01","sell",3)),
        new("momentum",new(109,"fill","F03","S01",null,1)),
        new("momentum",new(125,"fill","F04","S01",null,2)),
        new("range",new(176,"submit","A06","Bstale","buy",2)),
        new("range",new(193,"submit","A07","B02","buy",5)),
        new("range",new(210,"fill","F05","B02",null,5)),
        new("momentum",new(230,"submit","A08","Bcap2","buy",2)),
        new("range",new(254,"submit","A09","S02","sell",5)),
        new("range",new(269,"fill","F06","S02",null,5)),
        new("momentum",new(310,"submit","A10","B03","buy",3)),
        new("momentum",new(327,"requestCancel","A11","B03",null,null)),
        new("momentum",new(340,"confirmCancel","C02","B03",null,null)),
        new("range",new(365,"submit","A12","Bhalt","buy",2)),
        new("momentum",new(401,"submit","A13","B04","buy",6)),
        new("momentum",new(420,"fill","F07","B04",null,6)),
        new("momentum",new(441,"submit","A14","S04","sell",6)),
        new("momentum",new(462,"fill","F08","S04",null,4)),
        new("momentum",new(481,"fill","F09","S04",null,2)),
        new("range",new(511,"submit","A15","B05","buy",4)),
        new("range",new(530,"fill","F10","B05",null,2)),
        new("range",new(550,"requestCancel","A16","B05",null,null)),
        new("range",new(573,"confirmCancel","C03","B05",null,null)),
        new("range",new(610,"submit","A17","S05","sell",2)),
        new("range",new(646,"fill","F11","S05",null,2)),
        new("momentum",new(669,"submit","A18","B06","buy",2)),
        new("momentum",new(683,"requestCancel","A19","B06",null,null)),
        new("momentum",new(705,"confirmCancel","C04","B06",null,null)),
    ];

    private static QuoteEvent Quote(int i)
    {
        int regime = Math.Min(i / 90, 7);
        var at = Origin.AddSeconds((long)i * Seconds);
        long seq = i + 1 + (i >= 498 ? 1 : 0);
        int t = i % 90;
        int center = 10_000 + regime * 17 + (regime switch
        {
            0 => t / 5,
            1 => t * 2,
            2 => 160 - t,
            3 => (t % 19) * 5,
            4 => 95 - t * 2,
            5 => -30 + t,
            6 => 20 + t * 2,
            _ => 130 + t / 4
        }) + ((i * 17 + i / 13) % (regime is 0 or 7 ? 3 : 11));
        int spread = regime is 2 or 5 ? 7 + i % 5 : 2 + i % 3;
        MarketStatus status = i is >= 363 and <= 370 ? MarketStatus.Halted : MarketStatus.Open;
        bool snap = i == 0 || i == 499 || i == 371 || i % 37 == 0;
        return new(1, Source, Symbol, seq, snap ? QuoteKind.Snapshot : QuoteKind.Update, at.AddMilliseconds(i is 175 or 450 ? -800 : -20),
            at, (center - spread / 2) / 100m, (center + (spread + 1) / 2) / 100m, status);
    }

    private static Forecast Author(QuoteAudit q, int i, bool hasAction)
    {
        long stamp = i * (long)Seconds * 1000;
        if (!q.EntryDataReady) return new("quoteUnavailable", stamp, stamp + 500, stamp + 1000, null, null);
        if (!hasAction && i % 7 == 0) return new("notAuthoredForCut", stamp, stamp + 500, stamp + 1000, null, null);
        long received = stamp + (i % 13 == 0 ? 700 : 120);
        if (received >= stamp + 500) return new("late", stamp, stamp + 500, stamp + 1000, received, null);
        int up = 210_000 + (i * 173 % 360) * 1000, down = 180_000 + (i * 523 % 210) * 1000;
        return new("authored", stamp, stamp + 500, stamp + 1000, received, [up, down, 1_000_000 - up - down]);
    }

    internal static void Write(Stream output,bool captureOwners=false)
    {
        string[] quotes = Enumerable.Range(0, Last + 1).Select(i => JsonSerializer.Serialize(Quote(i), QuoteReplayReader.Json)).ToArray();
        var quoteBytes = System.Text.Encoding.UTF8.GetBytes(string.Join('\n', quotes) + "\n");
        var ownershipPlan=Plan;
        var actions=ownershipPlan.Select(p=>p.Action).ToArray();
        var observer=captureOwners?new HourOwnership(ownershipPlan,Origin,Last+1,Seconds*1000,Cap,Symbol):null;
        var inputs = new PaperScenario(PinnedSyntheticInput.Hash(quoteBytes), quotes, actions);
        var receiver = new Callback();
        var native = new PaperOrderProcessor(receiver, Cap);
        var cuts = new Cut[Last + 1];
        int p = 0, i = 0;
        foreach (QuoteAudit q in new QuoteReplayReader(Age).Read(inputs.Quotes))
        {
            if (q.Line != i + 1) throw new InvalidDataException("Unexpected native physical quote position.");
            var at = new List<ActionState>();
            while (p < actions.Length && actions[p].Line == q.Line)
            {
                var a = actions[p];
                var planned=ownershipPlan[p];
                var before=observer is null?null:native.ReadControlState();
                if(before is not null)observer!.Before(planned,before);
                var r = native.Apply(a, ++p, q);
                if ((receiver.LastFill is not null) != r.Filled)
                    throw new InvalidDataException("Native fill callback disagrees.");
                if(before is not null)observer!.After(i,planned,before,r,receiver.LastFill,native.ReadControlState());
                at.Add(new(p, a.Id, a.OrderId, a.Type, a.Side, a.Units, r.Outcome, r.Reason, r.UnitCap, receiver.LastFill));
            }
            var state = native.ReadControlState();
            string linePin=PinnedSyntheticInput.Hash(System.Text.Encoding.UTF8.GetBytes(quotes[i]));
            observer?.FinishCut(i,linePin,q,state);
            cuts[i] = new(i, i * (long)Seconds * 1000, q.Quote.Instrument, q.Quote.Sequence, Regimes[Math.Min(i / 90, 7)],
                q.EntryDataReady ? q.Quote.Bid : null, q.EntryDataReady ? q.Quote.Ask : null,
                q.Result, linePin, state.HeldUnits, state.WorkingOrder, at.ToArray(), Author(q,i,at.Count != 0), false);
            i++;
        }
        if (i != Last + 1 || p != actions.Length) throw new InvalidDataException("Hourly source or action missing before EOF.");
        native.Complete(inputs, Age, p);
        if (receiver.Completed != 1) throw new InvalidDataException("Native paper run did not reach physical EOF.");
        cuts[Last] = cuts[Last] with { Complete = true };
        var data = JsonSerializer.SerializeToUtf8Bytes(new
        {
            schemaVersion = 1, kind = "sealedSyntheticPaperHour", syntheticOnly = true, symbol = Symbol,
            source = Source, originUtc = Origin, quoteSha256 = inputs.QuoteSha256, ageMs = Age, cap = Cap,
            stepMs = Seconds * 1000, durationMs = Last * Seconds * 1000, nativeTerminal = true,
            nativeActions = p, nativeFills = receiver.FillCount, forecastInfluencedPaper = false, cuts
        }, QuoteReplayReader.Json);
        if (data.Length > 512 * 1024) throw new InvalidDataException("Hour report is too large.");
        var companion=observer?.Complete(inputs.QuoteSha256,PinnedSyntheticInput.Hash([..data,(byte)'\n']),p,receiver.FillCount);
        output.Write(data);output.WriteByte((byte)'\n');
        if(companion is not null) {output.Write(companion);output.WriteByte((byte)'\n');}
    }
}
