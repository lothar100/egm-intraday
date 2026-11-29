using System.Runtime.InteropServices;
using System.Security.Cryptography;
using Microsoft.Win32.SafeHandles;

namespace Egm.Replay;

internal sealed class CostStudyRefusal(string message) : IOException(message);

// This opt-in CLI takes local x86-64 Linux regular files only. Old replay commands
// retain their historical file behavior. Resolve each path component without
// links, then capture from the verified inode rather than looking up the name twice.
internal static class PinnedSyntheticInput
{
    private const int AtCwd = -100;
    private const int AtEmptyPath = 0x1000;
    private const int Nonblock = 0x800;
    private const int Directory = 0x10000;
    private const int NoFollow = 0x20000;
    private const int CloseOnExec = 0x80000;
    private const int PathOnly = 0x200000;
    private const uint RequiredStat = 0x000003c7; // type, mode, links, mtime, ctime, inode, size
    private const int FileType = 0xf000;
    private const int Regular = 0x8000;

    internal static bool IsPin(string value) => value.Length == 64 &&
        value.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f');

    internal static string Hash(ReadOnlySpan<byte> bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

    internal static byte[] Read(string path, int ceiling, string expected, string kind)
    {
        if (!OperatingSystem.IsLinux() || RuntimeInformation.ProcessArchitecture != Architecture.X64)
            throw new CostStudyRefusal("pinned local inputs require x86-64 Linux and procfs");
        var full = Path.GetFullPath(path);
        var steps = full.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (steps.Length == 0 || path.EndsWith('/') ||
            path.Split('/').Contains("..") || full.StartsWith("/proc/", StringComparison.Ordinal))
            throw new CostStudyRefusal("expected an unambiguous regular local input path");

        using var anchor = Anchor(steps);
        var before = Metadata(anchor);
        if ((before.Mode & FileType) != Regular || before.Links != 1 || before.Length == 0 || before.Length > (ulong)ceiling)
            throw new CostStudyRefusal($"expected a bounded single-link regular {kind} file");

        using var readable = Open(AtCwd, $"/proc/self/fd/{Number(anchor)}", CloseOnExec | Nonblock);
        if (Metadata(readable) != before)
            throw new CostStudyRefusal($"the {kind} file changed before capture");
        using var stream = new FileStream(readable, FileAccess.Read);
        var bytes = new byte[checked((int)before.Length)];
        stream.ReadExactly(bytes);
        if (stream.ReadByte() != -1 || Metadata(readable) != before)
            throw new CostStudyRefusal($"the {kind} file changed during capture");
        if (Hash(bytes) != expected)
            throw new CostStudyRefusal($"{kind} digest mismatch");
        return bytes;
    }

    private static SafeFileHandle Anchor(string[] parts)
    {
        const int directoryFlags = PathOnly | Directory | NoFollow | CloseOnExec;
        var current = Open(AtCwd, "/", directoryFlags);
        try
        {
            foreach (var step in parts.AsSpan(0, parts.Length - 1))
            {
                var next = Open(Number(current), step, directoryFlags);
                current.Dispose();
                current = next;
            }
            return Open(Number(current), parts[^1], PathOnly | NoFollow | CloseOnExec);
        }
        finally
        {
            current.Dispose();
        }
    }

    private static int Number(SafeFileHandle fd) => fd.DangerousGetHandle().ToInt32();

    private static SafeFileHandle Open(int directory, string name, int flags)
    {
        int fd = OpenAt(directory, name, flags);
        if (fd < 0)
            throw new CostStudyRefusal("could not open the local input without following links");
        return new(new IntPtr(fd), ownsHandle: true);
    }

    private static FileIdentity Metadata(SafeFileHandle fd)
    {
        if (Statx(Number(fd), "", AtEmptyPath, RequiredStat, out var raw) != 0 ||
            (raw.Mask & RequiredStat) != RequiredStat)
            throw new CostStudyRefusal("could not confirm the local file identity");
        return new(raw.Mode, raw.Links, raw.Inode, raw.Length, raw.DeviceMajor, raw.DeviceMinor,
            raw.ChangeSeconds, raw.ChangeNanos, raw.ModifiedSeconds, raw.ModifiedNanos);
    }

    private readonly record struct FileIdentity(ushort Mode, uint Links, ulong Inode, ulong Length,
        uint DeviceMajor, uint DeviceMinor, long ChangeSeconds, uint ChangeNanos, long ModifiedSeconds, uint ModifiedNanos);

    // Fixed Linux uapi statx layout. Do not substitute libc's architecture-specific struct stat.
    [StructLayout(LayoutKind.Explicit, Size = 256)]
    private struct NativeStatx
    {
        [FieldOffset(0x00)] internal uint Mask;
        [FieldOffset(0x10)] internal uint Links;
        [FieldOffset(0x1c)] internal ushort Mode;
        [FieldOffset(0x20)] internal ulong Inode;
        [FieldOffset(0x28)] internal ulong Length;
        [FieldOffset(0x60)] internal long ChangeSeconds;
        [FieldOffset(0x68)] internal uint ChangeNanos;
        [FieldOffset(0x70)] internal long ModifiedSeconds;
        [FieldOffset(0x78)] internal uint ModifiedNanos;
        [FieldOffset(0x88)] internal uint DeviceMajor;
        [FieldOffset(0x8c)] internal uint DeviceMinor;
    }

    [DllImport("libc", EntryPoint = "openat")]
    private static extern int OpenAt(int fd, [MarshalAs(UnmanagedType.LPUTF8Str)] string path, int flags);

    [DllImport("libc", EntryPoint = "statx")]
    private static extern int Statx(int fd, [MarshalAs(UnmanagedType.LPUTF8Str)] string path, int flags, uint mask,
        out NativeStatx metadata);
}
