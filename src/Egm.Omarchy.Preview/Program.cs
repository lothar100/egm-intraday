using System.Text.Json;
using Egm.Snapshot;

bool streamMode = args is ["--snapshot-stream", _];
bool nativePlan = args is ["--native-plan", _];
bool nativeRun = args is ["--gtk", _];
bool nativeProbe = args is ["--gtk-probe"];
if (!streamMode && !nativePlan && !nativeRun && !nativeProbe &&
    (args is not [_] || args[0].StartsWith("--", StringComparison.Ordinal)))
{
    Console.Error.WriteLine("Usage: Egm.Omarchy.Preview <local-trace.json>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --snapshot-stream <selected-run-id>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --native-plan|--gtk <local-trace.json>");
    Console.Error.WriteLine("       Egm.Omarchy.Preview --gtk-probe");
    return args is ["--help"] ? 0 : 2;
}

try
{
    if (streamMode) return Preview.ReadPipe(args[1], Console.OpenStandardInput(), Console.OpenStandardOutput());
    if (nativeProbe)
    {
        Preview.Emit(GtkDesktop.Probe(), Console.OpenStandardOutput());
        return 0;
    }
    if (nativeRun || nativePlan)
    {
        if (nativeRun && !GtkDesktop.HasDisplayEnvironment())
        {
            Console.Error.WriteLine("Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.");
            return 3;
        }
        _ = Preview.ParseTrace(args[1], out var presentation);
        var plan = NativePresentation.Build(presentation);
        if (nativeRun) return GtkDesktop.Run(plan);
        Preview.Emit(plan, Console.OpenStandardOutput());
        return 0;
    }
    Preview.Write(args[0], Console.OpenStandardOutput());
    return 0;
}
catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException
    or InvalidDataException or ArgumentException or InvalidOperationException or FormatException or KeyNotFoundException)
{
    Console.Error.WriteLine($"Headless preview failed: {error.Message}");
    return 1;
}

internal static class Preview
{
    private const int TraceByteLimit = 256 * 1024;
    internal static readonly string[] Roles = ["explorer", "paper", "detail", "liveDisabled"];
    internal static void Emit(object report, Stream stdout)
    {
        stdout.Write(JsonSerializer.SerializeToUtf8Bytes(report, SnapshotCodec.Json));
        stdout.WriteByte((byte)'\n');
    }

    internal static int ReadPipe(string run, Stream input, Stream stdout)
    {
        var connection = new SnapshotView();
        connection.Attach(run);
        int frames = 0, applied = 0, repeats = 0, older = 0;
        string endReason;
        while (true)
        {
            if (frames == SnapshotFraming.MaximumSnapshots)
            {
                endReason = input.ReadByte() == -1 ? "endOfStream" : "frameCountLimit";
                break;
            }
            var (status, bytes) = SnapshotFraming.Read(input);
            if (status != FrameReadStatus.Message)
            {
                endReason = JsonNamingPolicy.CamelCase.ConvertName(status.ToString());
                break;
            }
            ++frames;
            var result = connection.Receive(connection.Request(), bytes!);
            if (result == ReadDisposition.Applied) ++applied;
            else if (result == ReadDisposition.Repeat) ++repeats;
            else if (result == ReadDisposition.OlderRevision) ++older;
            else { endReason = Name(result); break; }
        }
        connection.Disconnect();
        bool complete = connection.Current?.Snapshot.State.Complete ?? false;
        bool success = complete && endReason == "endOfStream";
        var report = new
        {
            schemaVersion = 1, kind = "omarchySnapshotPipe", source = "finiteLocalStdin", selectedRunId = run,
            endReason, completeBeforeEnd = complete, frames, applied, repeats, older, cursor = Cursor(connection),
            views = Project(connection, new HashSet<string>(Roles, StringComparer.Ordinal))
        };
        Emit(report, stdout);
        if (!success) Console.Error.WriteLine($"Snapshot stream lacked clean EOF after a completed state: {endReason}.");
        return success ? 0 : 1;
    }

    internal static void Write(string path, Stream stdout) => Emit(ParseTrace(path, out _), stdout);

    internal static object ParseTrace(string path, out DesktopProjection presentation)
    {
        var bytes = new byte[TraceByteLimit + 1];
        using var file = File.OpenRead(path);
        int n = file.ReadAtLeast(bytes, bytes.Length, throwOnEndOfStream: false);
        if (n > TraceByteLimit) throw new InvalidDataException("previewTraceByteLimit exceeded.");
        var doc = JsonSerializer.Deserialize<Trace>(bytes.AsSpan(0, n), SnapshotCodec.Json);
        if (doc is not { SchemaVersion: 1, Events.ValueKind: JsonValueKind.Array } ||
            doc.Events.GetArrayLength() is < 1 or > 64)
            throw new InvalidDataException("Expected preview trace schemaVersion 1 and 1 to 64 events.");

        var connection = new SnapshotView();
        var tickets = new Dictionary<string, ReadTicket>(StringComparer.Ordinal);
        var usedLabels = new HashSet<string>(StringComparer.Ordinal);
        var open = new HashSet<string>(Roles, StringComparer.Ordinal);
        var steps = new List<object>();
        int index = 0;
        string? selectedRun = null;
        foreach (var input in doc.Events.EnumerateArray())
        {
            ++index;
            try
            {
                string kind = input.GetProperty("kind").GetString() ?? throw new InvalidDataException("Missing event kind.");
                if (selectedRun is null && kind != "attach") throw new InvalidDataException("First event must select a run with attach.");
                string disposition;
                switch (kind)
                {
                    case "attach":
                        var attach = Read<Attach>(input);
                        connection.Attach(attach.RunId);
                        selectedRun = attach.RunId;
                        disposition = "awaitingSnapshot";
                        break;
                    case "disconnect":
                        Read<Simple>(input);
                        connection.Disconnect();
                        disposition = "disconnected";
                        break;
                    case "request":
                        var request = Read<Label>(input);
                        if (!SnapshotCodec.IsId(request.Id) || !usedLabels.Add(request.Id))
                            throw new InvalidDataException("Expected a unique bounded request label.");
                        tickets.Add(request.Id, connection.Request());
                        disposition = "requested";
                        break;
                    case "deliver":
                        var deliver = Read<Delivery>(input);
                        var payload = Convert.FromBase64String(deliver.FrameBase64);
                        if (Convert.ToBase64String(payload) != deliver.FrameBase64)
                            throw new InvalidDataException("Expected canonical standard base64.");
                        disposition = Name(connection.Receive(Take(deliver.Id), payload));
                        break;
                    case "offline":
                        var offline = Read<Label>(input);
                        disposition = Name(connection.Receive(Take(offline.Id), null));
                        break;
                    case "openView":
                    case "closeView":
                        var pane = Read<Pane>(input);
                        if (!Roles.Contains(pane.Role)) throw new InvalidDataException("Unknown view role.");
                        bool changed = kind == "openView" ? open.Add(pane.Role) : open.Remove(pane.Role);
                        disposition = changed ? kind : "unchangedView";
                        break;
                    default:
                        throw new InvalidDataException("Unknown preview trace event.");
                }
                steps.Add(new { index, kind, disposition, selectedRunId = selectedRun, cursor = Cursor(connection),
                    visible = Roles.Where(open.Contains).ToArray() });
            }
            catch (Exception error) when (error is JsonException or InvalidDataException or InvalidOperationException
                or ArgumentException or FormatException or KeyNotFoundException)
            {
                throw new InvalidDataException($"Preview event {index}: {error.Message}", error);
            }
        }

        presentation = new(selectedRun!, Cursor(connection), connection.Current?.Snapshot.State);
        return new
        {
            schemaVersion = 1, kind = "omarchyHeadlessPreview", source = "offlineTrace",
            buttonsAvailable = false, selectedRunId = selectedRun, traceSha256 = SnapshotCodec.Hash(bytes.AsSpan(0, n)),
            steps, views = Project(connection, open)
        };
        ReadTicket Take(string label) => tickets.Remove(label, out var ticket) ? ticket :
            throw new InvalidDataException("Delivery does not match a pending request label.");
    }

    private static T Read<T>(JsonElement element) where T : class =>
        element.Deserialize<T>(SnapshotCodec.Json) ?? throw new InvalidDataException("Expected event object.");

    private static string Name(ReadDisposition outcome) => JsonNamingPolicy.CamelCase.ConvertName(outcome.ToString());
    private static string Status(SnapshotView view) => view.Current is null ? "noSnapshot" :
        view.Stale ? "staleLastKnown" : "validatedSnapshot";

    private static PresentedCursor Cursor(SnapshotView view) => new(
        Status(view), view.Current?.Snapshot.RunId, view.Current?.Snapshot.Epoch,
        view.Current?.Snapshot.Revision, view.Current?.SnapshotSha256);

    private static object[] Project(SnapshotView view, HashSet<string> open)
    {
        var s = view.Current?.Snapshot.State;
        return
        [
            new { role = "explorer", open = open.Contains("explorer"), cursor = Cursor(view),
                data = s is null ? null : new { s.QuoteSha256, s.ScenarioSha256, runMode = "paper" } },
            new { role = "paper", open = open.Contains("paper"), cursor = Cursor(view),
                data = s is null ? null : new { s.HeldUnits, s.ContingentBuyUnits, s.PotentialUnits,
                    s.MaxPotentialUnits, s.WorkingOrderId, s.Complete } },
            new { role = "detail", open = open.Contains("detail"), cursor = Cursor(view),
                data = s is null ? null : new { s.LastAction } },
            new { role = "liveDisabled", open = open.Contains("liveDisabled"), status = "unavailable", controls = false }
        ];
    }

    private sealed record Trace(int SchemaVersion, JsonElement Events);
    private sealed record Attach(string Kind, string RunId);
    private sealed record Simple(string Kind);
    private sealed record Label(string Kind, string Id);
    private sealed record Delivery(string Kind, string Id, string FrameBase64);
    private sealed record Pane(string Kind, string Role);
}
