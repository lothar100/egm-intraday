using System.Text.Json;

internal static class Program
{
    private sealed record Case(string Mode, long Issue, long Deadline, long Settle, int Bytes, string Sha,
        int Wait, string Expect, int FrameCount, int Decoded, bool HasCurrent, bool HasHistorical);

    private static readonly Case[] Cases =
    [
        new("complete", 10, 18, 17, 178, "e196001c841408449af17297a8624e8ade9ce946297cf29646a91b10179b4dc9",
            0, "quote", 1, 1, true, false),
        new("none", 20, 28, 27, 81, "13d5e1b8b6dea1b47e361ad24e7ced91805023111128a7f90ea30e6e0473d7f9",
            0, "none", 2, 2, false, true),
        new("superseded", 30, 38, 37, 178, "e5b061c45ad2458d2b15878d3d8369e217715d798e01e769f98bbecc3170ba7e",
            0, "superseded", 2, 2, false, false),
        new("deadline", 40, 48, 48, 178, "069020da8fe9d9a72d8648ad9c2f4cc615e3d494db2be5aa55e102914c46364d",
            0, "expired", 2, 2, false, false),
        new("unclean", 50, 58, 57, 178, "047e097ae7378a2b2e06e74be64f469ec69b6f78e29bd4428bfa18b25bfd6da7",
            7, "unclean", 2, 2, false, false),
        new("structural", 60, 68, 67, 179, "cef203a1ceac9c99f15e1d60b112420b2ec9aae6b890b875675dbd161b2e54ff",
            0, "malformed", 3, 2, false, false),
    ];

    private static string Nonce(int role) => string.Concat(Enumerable.Repeat($"0{role}", 16));
    private static void Need(bool b, string message) => QuoteOwner.Need(b, message);

    private static object Phase(OwnedChild child, QuoteOwner owner, bool stdoutEof, bool stderrEof, int n)
    {
        // Real barrier release has not occurred, so exit cannot complete and no
        // terminal result or header-only data can make the display current.
        Need(child.Alive && !child.WaitObserved && child.Stdout.Eof == stdoutEof && child.Stderr.Eof == stderrEof &&
             child.Stdout.Count == n && child.Stderr.Count == 0, "physical live pipe barriers");
        Need(owner.Finish(child) == "pending" && owner.Decoded == 0 && owner.FramesChecked == 0 &&
             owner.Current is null && owner.Historical is null && ReferenceEquals(owner.Pending, child.Identity),
             "accepted before dual EOF and wait");
        return new { live = child.Alive, wait = child.WaitObserved, stdoutEof = child.Stdout.Eof, stderrEof = child.Stderr.Eof,
            stdoutBytes = child.Stdout.Count, decoded = owner.Decoded, present = owner.Current is not null };
    }

    private static int Main(string[] args)
    {
        Need(args.Length == 5 && Path.IsPathFullyQualified(args[0]) && Path.GetFullPath(args[0]) == args[0],
            "fixed owner inputs");
        var owner = new QuoteOwner(args[0], args[1..]);
        var actual = new List<object>();
        QuoteOwner.Accepted? initial = null;
        for (int i = 0; i < Cases.Length; ++i)
        {
            Case c = Cases[i];
            owner.SetClock(c.Issue);
            var ticket = owner.Begin(c.Mode, Nonce(i + 1), c.Deadline);
            using var child = owner.Start(ticket);
            var phases = new List<object>();
            QuoteOwner.Ticket? reservation = null;
            if (i == 0)
            {
                child.Until(() => child.Stdout.Count == 3);
                phases.Add(Phase(child, owner, false, false, 3));
                child.Send((byte)'A');
                child.Until(() => child.Stdout.Count == 178);
                phases.Add(Phase(child, owner, false, false, 178));
                child.Send((byte)'B');
                child.Until(() => child.Stdout.Eof);
                phases.Add(Phase(child, owner, true, false, 178));
                child.Send((byte)'C');
                child.Until(() => child.Stderr.Eof);
                phases.Add(Phase(child, owner, true, true, 178));
                child.Send((byte)'D');
            }
            if (i == 2)
            {
                owner.SetClock(31);
                reservation = owner.Replace(Nonce(7), 39);
            }
            child.EndInput();
            child.Gather();
            Need(child.Stdout.Eof && child.Stderr.Eof && child.WaitObserved && child.Stderr.Count == 0 &&
                 child.Stdout.Count == c.Bytes && QuoteOwner.Hash(child.Stdout.Bytes()) == c.Sha &&
                 child.Status == c.Wait && !child.Alive, "physical " + c.Mode);
            owner.SetClock(c.Settle);
            string result = owner.Finish(child);
            Need(result == c.Expect && c.FrameCount == owner.FramesChecked && c.Decoded == owner.Decoded &&
                 (owner.Current is not null) == c.HasCurrent && (owner.Historical is not null) == c.HasHistorical,
                "typed " + c.Mode);
            if (c.HasCurrent)
            {
                initial = owner.Current!;
                Need(initial.LocalAcceptedAtTick == 17 && initial.SourceAge is null &&
                     initial.Provenance == "controlledSynthetic" &&
                     initial.Value == new QuoteOwner.Quote("5ee69c0619279d33fb5c6d8c665d02ba76ceba6d8fbbf33257bff929c4338e20",
                        "101.012345678901234567", "101.0400"), "exact local observation");
            }
            if (c.HasHistorical)
                Need(ReferenceEquals(owner.Historical, initial), "changed historical quote");
            Need(ReferenceEquals(owner.Pending, reservation), "wrong ticket consumed");
            actual.Add(new { c.Mode, c.Issue, c.Deadline, c.Settle, phases, child = child.Physical(), result,
                owner.FramesChecked, owner.Decoded, owner.Current, owner.Historical,
                replacementRetained = owner.Pending is not null });
            if (reservation is not null) owner.RetireWithoutChild(reservation);
        }
        Console.Write(JsonSerializer.Serialize(new { provenance = "controlledSynthetic", marketTimeVerified = false,
            nativeOrNetworkCalls = false, observations = actual }));
        Console.Write('\n');
        return 0;
    }
}
