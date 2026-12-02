using Microsoft.Win32.SafeHandles;
using System.Runtime.InteropServices;
using Egm.Replay;
using static Egm.Replay.HydrationWire;

internal static partial class HydrationAuthority
{
    // A closed, readonly evidence directory. The separate owned supervisor
    // creates files no-clobber and supplies independent expected digests.
    private sealed class RestartCaseDirectory : IDisposable
    {
        private const int AtCwd=-100, AtEmptyPath=0x1000, AtSymlinkNoFollow=0x100;
        private const int Directory=0x10000, NoFollow=0x20000, Nonblock=0x800, CloseOnExec=0x80000, PathOnly=0x200000;
        private const int FileType=0xf000, Permissions=0xfff, DirectoryKind=0x4000, Regular=0x8000, Fifo=0x1000;
        private const uint Required=0x3cf;  // mode/type, uid, links, mtime/ctime, inode/size
        private readonly SafeFileHandle directory;
        private readonly Stamp directoryId;

        internal RestartCaseDirectory(string path)
        {
            Need(OperatingSystem.IsLinux() && RuntimeInformation.ProcessArchitecture==Architecture.X64);
            Canonical(path);
            Need(Path.GetFileName(path)=="restart-attempt");
            var cursor=Open(AtCwd,"/",PathOnly|Directory|NoFollow);
            try
            {
                foreach(string part in path.Split('/').Skip(1))
                {
                    var next=Open(Fd(cursor),part,PathOnly|Directory|NoFollow);
                    cursor.Dispose();
                    cursor=next;
                }
                var stamp=Stat(Fd(cursor),"",AtEmptyPath);
                Need((stamp.Mode&FileType)==DirectoryKind && (stamp.Mode&Permissions)==0x1c0 && stamp.User==RestartUid());
                directory=cursor;
                directoryId=stamp;
            }
            catch {cursor.Dispose();throw;}
        }

        internal static bool IsPipe(int fd)=>(Stat(fd,"",AtEmptyPath).Mode&FileType)==Fifo;

        internal byte[] Read(string leaf,int limit,string pin)
        {
            Need(leaf is "intent.json" or "prepared.json" or "terminal.json" or "original-stdout.bin" or "original-stderr.bin");
            Need(RestartHex(pin,64) && limit is >=1 and <=ReceiptLimit);
            int dir=Fd(directory);
            Need(SameFile(directoryId,Stat(dir,"",AtEmptyPath)));
            using var anchor=Open(dir,leaf,PathOnly|NoFollow);
            var before=Stat(Fd(anchor),"",AtEmptyPath);
            Need((before.Mode&FileType)==Regular && (before.Mode&Permissions)==0x180 &&
                before.User==RestartUid() && before.Links==1 && before.Bytes>0 && before.Bytes<=(ulong)limit);
            using var ready=Open(AtCwd,$"/proc/self/fd/{Fd(anchor)}",0);
            Need(Stat(Fd(ready),"",AtEmptyPath).Equals(before));
            using var input=new FileStream(ready,FileAccess.Read);
            byte[] raw=new byte[checked((int)before.Bytes)];
            input.ReadExactly(raw);
            Need(input.ReadByte()==-1 && Stat(Fd(ready),"",AtEmptyPath).Equals(before) &&
                Stat(dir,leaf,AtSymlinkNoFollow).Equals(before) && HashRestart(raw)==pin);
            return raw;
        }

        private static bool SameFile(Stamp a,Stamp b)=>a.Inode==b.Inode && a.Major==b.Major && a.Minor==b.Minor &&
            a.Mode==b.Mode && a.User==b.User;
        private static int Fd(SafeFileHandle handle)=>handle.DangerousGetHandle().ToInt32();
        private static SafeFileHandle Open(int dir,string path,int flags)
        {
            int result=RestartOpen(dir,path,flags|Nonblock|CloseOnExec,0);
            return result>=0 ? new SafeFileHandle((nint)result,ownsHandle:true) : throw new IOException();
        }
        private static Stamp Stat(int fd,string path,int flags)
        {
            if(RestartStat(fd,path,flags,Required,out var stamp)!=0 || (stamp.Mask&Required)!=Required)
                throw new IOException();
            return stamp;
        }

        public void Dispose()=>directory.Dispose();

        [StructLayout(LayoutKind.Explicit,Size=256)]
        private struct Stamp
        {
            [FieldOffset(0x00)] internal uint Mask;
            [FieldOffset(0x10)] internal uint Links;
            [FieldOffset(0x14)] internal uint User;
            [FieldOffset(0x1c)] internal ushort Mode;
            [FieldOffset(0x20)] internal ulong Inode;
            [FieldOffset(0x28)] internal ulong Bytes;
            [FieldOffset(0x60)] internal long ChangedSeconds;
            [FieldOffset(0x68)] internal uint ChangedNanoseconds;
            [FieldOffset(0x70)] internal long ModifiedSeconds;
            [FieldOffset(0x78)] internal uint ModifiedNanoseconds;
            [FieldOffset(0x88)] internal uint Major;
            [FieldOffset(0x8c)] internal uint Minor;
        }
        [DllImport("libc",EntryPoint="openat",SetLastError=true)]
        private static extern int RestartOpen(int fd,[MarshalAs(UnmanagedType.LPUTF8Str)]string path,int flags,int mode);
        [DllImport("libc",EntryPoint="statx",SetLastError=true)]
        private static extern int RestartStat(int fd,[MarshalAs(UnmanagedType.LPUTF8Str)]string path,int flags,uint mask,out Stamp result);
        [DllImport("libc",EntryPoint="getuid")]
        private static extern uint RestartUid();
    }
}
