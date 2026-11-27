using Microsoft.Win32.SafeHandles;
using System.Runtime.InteropServices;

namespace Egm.Omarchy.Preview;

// The opt-in rehearsal accepts only two caller-supplied anonymous Linux pipes.
// Reopening a pinned read end gives us our own nonblocking file description,
// without changing the caller's flags. Only the worker disposes an active end.
internal sealed class LocalReattachPipe(SafeFileHandle handle, CancellationToken cancel) : Stream
{
    private readonly byte[] buffer = new byte[4096];
    private const int GetFlags = 3, DupCloseOnExec = 1030;
    private const int PathOnly = 0x200000, Nonblocking = 0x800, CloseOnExec = 0x80000;
    private const int Interrupted = 4, TryAgain = 11;

    internal static (LocalReattachPipe Initial, LocalReattachPipe Replacement) Open(int initial, int replacement, CancellationToken cancel)
    {
        if (!OperatingSystem.IsLinux() || initial <= 2 || replacement <= 2 || initial == replacement)
            throw new InvalidDataException("Reattachment requires two distinct inherited Linux read pipes above descriptor 2.");
        // .NET may retain its own duplicate of stdin before Main. Never attach that
        // standard stream to either protocol pipe, even if it is a different FD number.
        if (new FileInfo("/proc/self/fd/0").LinkTarget != "/dev/null")
            throw new InvalidDataException("Launch the reattachment preview with stdin redirected from /dev/null.");
        string firstId = Identity(initial);
        string nextId = Identity(replacement);
        if (firstId == nextId) throw new InvalidDataException("Reattachment input must be a different anonymous pipe.");
        RejectAliases(firstId, nextId, initial, replacement);
        using var firstPin = Duplicate(initial);
        using var nextPin = Duplicate(replacement);
        if (Identity(Fd(firstPin)) != firstId || Identity(Fd(nextPin)) != nextId)
            throw new InvalidDataException("Pipe identity changed while pinning input.");
        var first = Reopen(firstPin, firstId, cancel);
        LocalReattachPipe? next = null;
        try
        {
            next = Reopen(nextPin, nextId, cancel);
            RejectAliases(firstId, nextId, initial, replacement, Fd(firstPin), Fd(nextPin), first.Descriptor, next.Descriptor);
            if (Identity(initial) != firstId || Identity(replacement) != nextId)
                throw new InvalidDataException("Pipe identity changed before transfer.");

            // Transfer the two inherited copies only after validation. Linux releases
            // the descriptor even on EINTR, so never retry close.
            _ = close(initial);
            _ = close(replacement);
            return (first, next);
        }
        catch
        {
            first.Dispose();
            next?.Dispose();
            throw;
        }
    }

    private static void RejectAliases(string initialId, string replacementId, params int[] allowed)
    {
        int scanned = 0;
        foreach (string path in Directory.EnumerateFileSystemEntries("/proc/self/fd"))
        {
            if (++scanned > 65536)
                throw new InvalidDataException("Could not bound the inherited descriptor check.");
            if (!int.TryParse(Path.GetFileName(path), out int fd) || allowed.Contains(fd)) continue;
            var link = new FileInfo(path).LinkTarget;
            // The /proc directory iterator and ordinary runtime descriptors may change
            // during enumeration. Only the two pinned pipe identities matter here.
            if (link == initialId || link == replacementId) throw new InvalidDataException("Unexpected descriptor aliases a protocol pipe.");
        }
    }

    private static SafeFileHandle Duplicate(int fd)
    {
        int copy = fcntl(fd, DupCloseOnExec, 3);
        if (copy < 0) throw new InvalidDataException("Could not pin an inherited read pipe.");
        return new(copy, ownsHandle: true);
    }

    private static int Fd(SafeFileHandle fd) => (int)fd.DangerousGetHandle();
    private int Descriptor => Fd(handle);
    private static string PathFor(int fd) => $"/proc/self/fd/{fd}";

    private static string Identity(int fd)
    {
        int flags = fcntl(fd, GetFlags, 0);
        string? target = new FileInfo(PathFor(fd)).LinkTarget;
        if (flags < 0 || (flags & (PathOnly | 3)) != 0 || target is null ||
            !target.StartsWith("pipe:[", StringComparison.Ordinal) || !target.EndsWith(']') ||
            target.Length < 8 || target.AsSpan(6, target.Length - 7).ContainsAnyExceptInRange('0', '9'))
            throw new InvalidDataException("Expected a read-only anonymous Linux pipe.");
        return target;
    }

    private static LocalReattachPipe Reopen(SafeFileHandle pin, string identity, CancellationToken cancel)
    {
        int fd = open(PathFor(Fd(pin)), Nonblocking | CloseOnExec);
        if (fd < 0) throw new InvalidDataException("Could not open a private read end for reattachment.");
        var local = new SafeFileHandle(fd, ownsHandle: true);
        try
        {
            if (Identity(Fd(local)) != identity) throw new InvalidDataException("Pipe identity changed while opening input.");
            return new(local, cancel);
        }
        catch { local.Dispose(); throw; }
    }

    public override int Read(Span<byte> destination)
    {
        if (destination.IsEmpty) return 0;
        var entry = new PollEntry { Descriptor = (int)handle.DangerousGetHandle(), Events = 1 };
        while (true)
        {
            cancel.ThrowIfCancellationRequested();
            int ready = poll(ref entry, 1, 50);
            if (ready == 0 || (ready < 0 && Marshal.GetLastPInvokeError() == Interrupted)) continue;
            if (ready < 0 || (entry.Returned & 32) != 0) throw new IOException("Could not poll attachment.");
            cancel.ThrowIfCancellationRequested();
            nint count = read(handle, buffer, (nuint)Math.Min(buffer.Length, destination.Length));
            if (count >= 0)
            {
                buffer.AsSpan(0, (int)count).CopyTo(destination);
                return (int)count;
            }
            if (Marshal.GetLastPInvokeError() is not (Interrupted or TryAgain)) throw new IOException("Attachment read failed.");
        }
    }

    public override int Read(byte[] bytes, int offset, int count) => Read(bytes.AsSpan(offset, count));
    public override bool CanRead => true;
    public override bool CanSeek => false;
    public override bool CanWrite => false;
    public override long Length => throw new NotSupportedException();
    public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
    public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
    public override void SetLength(long value) => throw new NotSupportedException();
    public override void Write(byte[] bytes, int offset, int count) => throw new NotSupportedException();
    public override void Flush() { }
    protected override void Dispose(bool disposing) { if (disposing) handle.Dispose(); base.Dispose(disposing); }

    [StructLayout(LayoutKind.Sequential)]
    private struct PollEntry { public int Descriptor; public short Events, Returned; }
    [DllImport("libc", SetLastError = true)] private static extern int fcntl(int fd, int command, int arg);
    [DllImport("libc", SetLastError = true)] private static extern int open([MarshalAs(UnmanagedType.LPUTF8Str)] string path, int flags);
    [DllImport("libc")] private static extern int close(int fd);
    [DllImport("libc", SetLastError = true)] private static extern int poll(ref PollEntry entries, nuint count, int timeout);
    [DllImport("libc", SetLastError = true)] private static extern nint read(SafeFileHandle fd, byte[] bytes, nuint count);
}
