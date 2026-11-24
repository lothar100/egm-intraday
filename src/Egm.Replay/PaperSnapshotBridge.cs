using System.Text.Json;
using Egm.Snapshot;

namespace Egm.Replay;

internal sealed class PaperSnapshotAuthority
{
    private readonly PaperSnapshot[] frames;
    private int cursor;
    internal PaperSnapshot Current => frames[cursor];
    internal string RunId => Current.RunId;

    internal PaperSnapshotAuthority(byte[] completedRiskReport, string epoch)
    {
        if (!SnapshotCodec.IsId(epoch)) throw new InvalidDataException("Invalid authority epoch.");
        string run = SnapshotCodec.Hash(completedRiskReport);
        var lines = System.Text.Encoding.UTF8.GetString(completedRiskReport).Split('\n', StringSplitOptions.RemoveEmptyEntries);
        using var summaryDoc = JsonDocument.Parse(lines[^1]);
        var summary = summaryDoc.RootElement;
        string quotes = summary.GetProperty("quoteSha256").GetString()!;
        string scenario = summary.GetProperty("scenarioSha256").GetString()!;
        int cap = summary.GetProperty("maxPotentialUnits").GetInt32();
        // Generated directly by the bounded risk engine, never from an untrusted client-supplied report.
        frames = new PaperSnapshot[lines.Length + 1];
        PaperProjection s = new(quotes, scenario, false, 0, 0, 0, cap, null, null);
        frames[0] = new(1, run, epoch, 0, s);
        for (int i = 0; i < lines.Length; ++i)
        {
            using var row = JsonDocument.Parse(lines[i]);
            var r = row.RootElement;
            bool complete = i == lines.Length - 1;
            var action = complete ? s.LastAction : new SnapshotAction(r.GetProperty("index").GetInt32(),
                r.GetProperty("line").GetInt64(), r.GetProperty("id").GetString()!, r.GetProperty("type").GetString()!,
                r.GetProperty("outcome").GetString()!, r.GetProperty("reason").GetString());
            s = s with
            {
                Complete = complete, HeldUnits = r.GetProperty("heldUnits").GetInt32(),
                ContingentBuyUnits = r.GetProperty("contingentBuyUnits").GetInt32(),
                PotentialUnits = r.GetProperty("potentialUnits").GetInt32(),
                WorkingOrderId = r.GetProperty("workingOrderId").GetString(), LastAction = action
            };
            frames[i + 1] = new(1, run, epoch, i + 1, s);
        }
    }

    internal bool Advance()
    {
        if (cursor == frames.Length - 1) return false;
        ++cursor;
        return true;
    }

    // In-process byte loopback only. Reads never change canonical engine state.
    internal byte[] Read() => SnapshotCodec.Encode(Current);
}
