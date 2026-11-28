using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace Egm.Omarchy.Preview;

// Only this opt-in Linux attachment needs to refuse special files before reading.
// Pin the inode without opening it for I/O, then read just that regular file.
internal static class PinnedAdvisoryFile
{
    private const int PathOnly = 0x200000, NoFollow = 0x20000, CloseOnExec = 0x80000;
    private const int EmptyPath = 0x1000;
    private const uint TypeAndSize = 0x201;

    internal static FileStream Open(string path, int size)
    {
        // libc marshals C strings. Embedded NUL must not change which path gets pinned.
        if (!OperatingSystem.IsLinux() || path.Length == 0 || path.Contains('\0'))
            throw new InvalidDataException("Expected a Linux regular advisory artifact.");
        int fd = open(path, PathOnly | NoFollow | CloseOnExec);
        if (fd < 0) throw new InvalidDataException("Could not pin the regular advisory artifact.");
        using var pin = new SafeFileHandle((nint)fd, ownsHandle: true);
        try
        {
            if (statx(fd, "", EmptyPath, TypeAndSize, out var data) != 0 ||
                (data.Mask & TypeAndSize) != TypeAndSize || (data.Mode & 0xf000) != 0x8000 || data.Size != (ulong)size)
                throw new InvalidDataException("Expected a bounded regular advisory artifact of the exact size.");
        }
        catch (EntryPointNotFoundException error)
        {
            throw new InvalidDataException("The Linux file-type check is unavailable.", error);
        }
        // This reference is generated from our still-pinned specific inode, never from the caller's path.
        return File.OpenRead(FormattableString.Invariant($"/proc/self/fd/{fd}"));
    }

    // Fixed Linux statx wire ABI (include/uapi/linux/stat.h), not libc's arch-dependent struct stat.
    [StructLayout(LayoutKind.Explicit, Size = 256)]
    private struct StatxPrefix
    {
        [FieldOffset(0)] public uint Mask;
        [FieldOffset(28)] public ushort Mode;
        [FieldOffset(40)] public ulong Size;
    }

    [DllImport("libc", SetLastError = true)] private static extern int open(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string path, int flags);
    [DllImport("libc", SetLastError = true)] private static extern int statx(int fd,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string path, int flags, uint mask, out StatxPrefix result);
}
