using Microsoft.Win32.SafeHandles;
using System.Runtime.InteropServices;

namespace Egm.Replay;

// Trusted local cooperative Linux store only. Lock and head are separate;
// the lock inode is never replaced by any command in this protocol.
internal sealed class FencedPaperStore : IDisposable
{
    private const string LockName = ".fenced-paper.lock";
    private const string HeadName = "fenced-paper-head.json";
    private const int AtCwd = -100, AtEmptyPath = 0x1000, AtSymlinkNoFollow = 0x100;
    private const int ReadWrite = 2, WriteOnly = 1, Create = 0x40, Exclusive = 0x80;
    private const int Directory = 0x10000, NoFollow = 0x20000, Nonblock = 0x800, CloseOnExec = 0x80000, PathOnly = 0x200000;
    private const int Mode0600 = 0x180, Mode0700 = 0x1c0, Permissions = 0xfff, FileType = 0xf000;
    private const int Regular = 0x8000, Dir = 0x4000, Again = 11, Missing = 2;
    private const int HeadLimit = 4096;
    private const uint RequiredStat = 0x30f;  // type, mode, links, uid, inode and size
    private const int LockShared = 1, LockExclusive = 2, LockNonblock = 4;
    private const uint NoReplace = 1;
    private readonly SafeFileHandle directory;
    private readonly SafeFileHandle writer;
    private readonly NativeStatx identity;
    private readonly bool canWrite;

    internal FencedPaperStore(string path, bool seed, bool readOnly)
    {
        if (!OperatingSystem.IsLinux() || RuntimeInformation.ProcessArchitecture != Architecture.X64 ||
            string.IsNullOrWhiteSpace(path) || path.Split('/').Contains(".."))
            throw Refuse("expected a private x86-64 Linux store path without parent traversal");
        var full = Path.GetFullPath(path);
        string[] parts = full.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (parts.Length == 0)
            throw Refuse("filesystem root is not an isolated paper fixture store");
        directory = OpenDirectory(parts);
        canWrite = !readOnly;
        try
        {
            var d = Stat(directory);
            if ((d.Mode & FileType) != Dir || (d.Mode & Permissions) != Mode0700 || d.Uid != GetUid())
                throw Refuse("expected an existing owner-private 0700 fixture directory");
            // Mutating bootstrap is strictly create-only. Existing stores,
            // including failed ones, never recreate or change the lock.
            if (seed && (Statx(Fd(directory), HeadName, AtSymlinkNoFollow, RequiredStat, out _) == 0 ||
                Marshal.GetLastPInvokeError() != Missing))
                throw Refuse("the paper seed refuses an existing or uncertain committed head");
            writer = seed
                ? OpenAtHandle(Fd(directory), LockName, ReadWrite | Create | Exclusive, Mode0600)
                : OpenExistingPrivate(directory, LockName);
            try
            {
                if (seed && Fchmod(Fd(writer), Mode0600) != 0)
                    throw Refuse("could not set private lock mode");
                identity = Stat(writer);
                if (!PrivateRegular(identity) || identity.Size != 0)
                    throw Refuse("expected the unchanged private empty lock inode");
                if (Flock(Fd(writer), (readOnly ? LockShared : LockExclusive) | LockNonblock) != 0)
                    throw Refuse(Marshal.GetLastPInvokeError() == Again ? "paper fence busy" : "could not acquire paper fence");
                VerifyLock();
            }
            catch { writer.Dispose(); throw; }
        }
        catch { directory.Dispose(); throw; }
    }

    internal byte[] Read()
    {
        VerifyLock();
        using var fd = OpenExistingPrivate(directory, HeadName);
        var info = Stat(fd);
        if (!PrivateRegular(info) || info.Size is 0 or > HeadLimit)
            throw Refuse("expected one bounded private committed paper head");
        using var input = new FileStream(fd, FileAccess.Read);
        byte[] data = new byte[(int)info.Size];
        input.ReadExactly(data);
        if (input.ReadByte() != -1 || Stat(fd).Size != info.Size)
            throw Refuse("committed paper head did not retain its captured bound");
        return data;
    }

    internal void Commit(byte[] value, bool seed = false)
    {
        if (!canWrite || value.Length is < 1 or > HeadLimit)
            throw Refuse("cannot publish the bounded committed paper head");
        VerifyLock();
        string pending = ".fenced-pending-" + Guid.NewGuid().ToString("N");
        bool ownPending = false;
        try
        {
            using (var fd = OpenAtHandle(Fd(directory), pending, WriteOnly | Create | Exclusive, Mode0600))
            {
                ownPending = true;
                if (Fchmod(Fd(fd), Mode0600) != 0 || !PrivateRegular(Stat(fd)))
                    throw Refuse("could not establish a private paper pending file");
                using var output = new FileStream(fd, FileAccess.Write);
                output.Write(value);
                output.Flush(flushToDisk: true);
            }
            VerifyLock();
            int dir = Fd(directory);
            int rename = seed ? RenameAt2(dir, pending, dir, HeadName, NoReplace) : RenameAt(dir, pending, dir, HeadName);
            if (rename != 0)
                throw Refuse("paper head replacement did not complete");
            ownPending = false;
            if (Fsync(dir) != 0)
                throw Refuse("paper head publication uncertain; only exact inspection is supported");
            VerifyLock();
        }
        finally
        {
            if (ownPending) UnlinkAt(Fd(directory), pending, 0);
        }
    }

    internal void VerifyLock()
    {
        var current = StatByName(directory, LockName);
        var held = Stat(writer);
        if (!PrivateRegular(current) || current.Size != 0 || !PrivateRegular(held) ||
            !SameInode(identity, current) || !SameInode(identity, held))
            throw Refuse("stable paper lock inode no longer matches");
    }

    private static SafeFileHandle OpenExistingPrivate(SafeFileHandle directory, string name)
    {
        using var pinned = OpenAtHandle(Fd(directory), name, PathOnly);
        var before = Stat(pinned);
        if (!PrivateRegular(before))
            throw Refuse("expected a regular owner-private fixture member before reopening");
        int fd = OpenAt(AtCwd, $"/proc/self/fd/{Fd(pinned)}", Nonblock | CloseOnExec, 0);
        if (fd < 0) throw Refuse("could not reopen the verified regular fixture inode");
        var open = new SafeFileHandle((nint)fd, ownsHandle: true);
        try
        {
            var captured = Stat(open);
            if (!PrivateRegular(captured) || !SameInode(before, captured))
                throw Refuse("reopened fixture member did not keep the verified inode");
            return open;
        }
        catch { open.Dispose(); throw; }
    }

    private static bool PrivateRegular(NativeStatx s) => (s.Mode & FileType) == Regular &&
        (s.Mode & Permissions) == Mode0600 && s.Uid == GetUid() && s.Links == 1;

    private static bool SameInode(NativeStatx a, NativeStatx b) =>
        a.Inode == b.Inode && a.DeviceMajor == b.DeviceMajor && a.DeviceMinor == b.DeviceMinor;

    private static SafeFileHandle OpenDirectory(string[] parts)
    {
        var fd = OpenAtHandle(AtCwd, "/", Directory);
        try
        {
            foreach (var part in parts)
            {
                var next = OpenAtHandle(Fd(fd), part, Directory);
                fd.Dispose();
                fd = next;
            }
            return fd;
        }
        catch { fd.Dispose(); throw; }
    }

    private static NativeStatx Stat(SafeFileHandle fd) => StatCore(Fd(fd), "", AtEmptyPath);
    private static NativeStatx StatByName(SafeFileHandle fd, string name) => StatCore(Fd(fd), name, AtSymlinkNoFollow);
    private static NativeStatx StatCore(int fd, string name, int flags)
    {
        if (Statx(fd, name, flags, RequiredStat, out var stat) != 0 || (stat.Mask & RequiredStat) != RequiredStat)
            throw Refuse("could not verify the private fixture inode");
        return stat;
    }

    private static SafeFileHandle OpenAtHandle(int directory, string name, int flags, int mode = 0)
    {
        int fd = OpenAt(directory, name, flags | NoFollow | Nonblock | CloseOnExec, mode);
        return fd < 0 ? throw Refuse("required private paper member is absent, unsafe, or already exists")
            : new SafeFileHandle((nint)fd, ownsHandle: true);
    }

    private static int Fd(SafeFileHandle handle) => handle.DangerousGetHandle().ToInt32();
    private static SyntheticFencedPaperRefusal Refuse(string why) => new(why);

    public void Dispose()
    {
        writer.Dispose();
        directory.Dispose();
    }

    [StructLayout(LayoutKind.Explicit, Size = 256)]
    private struct NativeStatx
    {
        [FieldOffset(0x00)] internal uint Mask;
        [FieldOffset(0x10)] internal uint Links;
        [FieldOffset(0x14)] internal uint Uid;
        [FieldOffset(0x1c)] internal ushort Mode;
        [FieldOffset(0x20)] internal ulong Inode;
        [FieldOffset(0x28)] internal ulong Size;
        [FieldOffset(0x88)] internal uint DeviceMajor;
        [FieldOffset(0x8c)] internal uint DeviceMinor;
    }

    [DllImport("libc", EntryPoint = "openat", SetLastError = true)]
    private static extern int OpenAt(int directory, [MarshalAs(UnmanagedType.LPUTF8Str)] string name, int flags, int mode);
    [DllImport("libc", EntryPoint = "statx", SetLastError = true)]
    private static extern int Statx(int descriptor, [MarshalAs(UnmanagedType.LPUTF8Str)] string path, int flags, uint mask, out NativeStatx info);
    [DllImport("libc", EntryPoint = "flock", SetLastError = true)]
    private static extern int Flock(int fd, int mode);
    [DllImport("libc", EntryPoint = "getuid")]
    private static extern uint GetUid();
    [DllImport("libc", EntryPoint = "fsync", SetLastError = true)]
    private static extern int Fsync(int fd);
    [DllImport("libc", EntryPoint = "fchmod", SetLastError = true)]
    private static extern int Fchmod(int fd, int mode);
    [DllImport("libc", EntryPoint = "renameat2", SetLastError = true)]
    private static extern int RenameAt2(int oldDirectory, [MarshalAs(UnmanagedType.LPUTF8Str)] string oldName,
        int newDirectory, [MarshalAs(UnmanagedType.LPUTF8Str)] string newName, uint flags);
    [DllImport("libc", EntryPoint = "renameat", SetLastError = true)]
    private static extern int RenameAt(int oldDirectory, [MarshalAs(UnmanagedType.LPUTF8Str)] string oldName,
        int newDirectory, [MarshalAs(UnmanagedType.LPUTF8Str)] string newName);
    [DllImport("libc", EntryPoint = "unlinkat", SetLastError = true)]
    private static extern int UnlinkAt(int fd, [MarshalAs(UnmanagedType.LPUTF8Str)] string name, int flags);
}
