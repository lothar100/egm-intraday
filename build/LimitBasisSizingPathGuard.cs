using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Build.Framework;

namespace Egm.LimitBasisSizingBuild
{
    public sealed class CheckPaths : Microsoft.Build.Utilities.Task
    {
        [Required] public string CheckoutDirectory { get; set; }
        [Required] public string ArtifactRoot { get; set; }
        [Required] public ITaskItem[] PlannedPaths { get; set; }

        public override bool Execute()
        {
            var paths = new List<string>();
            foreach (var item in PlannedPaths)
            {
                var value = item.GetMetadata("PathValue");
                if (value.Length == 0)
                {
                    if (item.ItemSpec == "BaseOutputPath" || item.ItemSpec == "BaseIntermediateOutputPath" ||
                        item.ItemSpec == "OutputPath" || item.ItemSpec == "IntermediateOutputPath" ||
                        item.ItemSpec == "MSBuildProjectExtensionsPath")
                    {
                        Log.LogError(PathPolicy.Refusal);
                        return false;
                    }
                    continue;
                }
                paths.Add(value);
            }
            if (PathPolicy.Check(CheckoutDirectory, ArtifactRoot, paths))
                return true;
            Log.LogError(PathPolicy.Refusal);
            return false;
        }
    }

    // A read-only policy for a stable, privately owned build tree, not an atomic sandbox.
    internal static class PathPolicy
    {
        internal const string Refusal =
            "Limit-basis sizing requires a stable physical artifact tree outside the checkout on its own workspace mount.";
        private const int BufferBytes = 256;
        private const int CurrentDirectory = -100;  // AT_FDCWD; all kernel queries use absolute paths
        private const int NoFollowOrAutomount = 0x100 | 0x800;
        private const int Directory = 0x4000, Regular = 0x8000, KindMask = 0xf000;
        private const int Mask = 0x0001 | 0x0004 | 0x0100 | 0x1000; // type, nlink, inode, mount-id
        private const int MaxDepth = 64, MaxEntries = 8192, MaxPath = 4095;

        // Linux x64 statx v1 uses fixed offsets in the kernel's 256-byte structure.
        [DllImport("libc", EntryPoint = "statx", SetLastError = true)]
        private static extern int Statx(int dirfd, string path, int flags, uint mask, IntPtr result);

        private sealed class Node
        {
            internal readonly int Kind, Links;
            internal readonly long Inode, Mount;
            internal Node(int kind, int links, long inode, long mount)
            { Kind = kind; Links = links; Inode = inode; Mount = mount; }
        }

        private static void Need(bool ok)
        {
            if (!ok) throw new InvalidDataException(Refusal);
        }

        private static string Full(string raw, bool allowTrailingSlash)
        {
            Need(!string.IsNullOrEmpty(raw) && raw.Length <= MaxPath && raw[0] == '/');
            string p = allowTrailingSlash && raw.EndsWith("/", StringComparison.Ordinal)
                ? raw.Substring(0, raw.Length - 1) : raw;
            Need(p.Length > 1 && Path.GetFullPath(p) == p);
            var parts = p.Substring(1).Split('/');
            Need(parts.Length <= MaxDepth);
            foreach (var part in parts)
                Need(Segment(part));
            return p;
        }

        private static bool Segment(string s)
        {
            if (s.Length == 0 || s.Length > 255 || s == "." || s == "..")
                return false;
            foreach (char c in s)
                if (c < 32 || c > 126 || c == '/' || c == '\\' || c == ';' || c == '*'
                    || c == '?' || c == ':' || c == '"' || c == '<' || c == '>' || c == '|')
                    return false;
            return true;
        }

        private static Node Read(string p, IntPtr memory)
        {
            int rc = Statx(CurrentDirectory, p, NoFollowOrAutomount, Mask, memory);
            if (rc != 0)
            {
                int error = Marshal.GetLastWin32Error();
                if (error == 2) return null; // only ENOENT denotes an uncaptured suffix
                throw new Win32Exception(error);
            }
            Need((Marshal.ReadInt32(memory, 0) & Mask) == Mask);
            int kind = Marshal.ReadInt16(memory, 28) & KindMask;
            int links = Marshal.ReadInt32(memory, 16);
            long inode = Marshal.ReadInt64(memory, 32), mount = Marshal.ReadInt64(memory, 144);
            // This refuses symlinks without reading their targets, including dangling ones, and
            // prevents writes to another pathname's inode via a pre-seeded regular hard link.
            Need((kind == Directory || kind == Regular && links == 1) && inode != 0 && mount != 0);
            return new Node(kind, links, inode, mount);
        }

        private static bool Under(string path, string root)
        {
            return path.StartsWith(root + "/", StringComparison.Ordinal);
        }

        private static Node Walk(string path, bool directory, bool mustExist, long? workspaceMount, IntPtr memory)
        {
            var parts = path.Substring(1).Split('/');
            string p = "";
            var last = Read("/", memory);
            Need(last != null && last.Kind == Directory);
            bool inWorkspace = workspaceMount == last.Mount;
            for (var i = 0; i < parts.Length; ++i)
            {
                p += "/" + parts[i];
                var n = Read(p, memory);
                if (n == null)
                {
                    Need(!mustExist && (!workspaceMount.HasValue || inWorkspace && last.Mount == workspaceMount));
                    return null;
                }
                if (i != parts.Length - 1 || directory) Need(n.Kind == Directory);
                if (workspaceMount.HasValue)
                {
                    Need(!inWorkspace || n.Mount == workspaceMount);
                    if (n.Mount == workspaceMount) inWorkspace = true;
                }
                last = n;
            }
            Need(!workspaceMount.HasValue || inWorkspace && last.Mount == workspaceMount);
            return last;
        }

        // Check existing directories before trusting as-yet-uncreated children. Consume at most a
        // fixed inventory of entries and never enter a symlink or a foreign nested mount.
        private static void Inventory(string artifact, long mount, IntPtr memory)
        {
            var pending = new Stack<KeyValuePair<string, int>>();
            pending.Push(new KeyValuePair<string, int>(artifact, 0));
            int count = 0;
            while (pending.Count != 0)
            {
                var at = pending.Pop();
                Need(at.Value < MaxDepth && at.Key.Length <= MaxPath);
                foreach (var child in System.IO.Directory.EnumerateFileSystemEntries(at.Key))
                {
                    Need(++count <= MaxEntries && child.Length <= MaxPath && Segment(Path.GetFileName(child)));
                    var node = Read(child, memory);
                    Need(node != null && node.Mount == mount);
                    if (node.Kind == Directory)
                        pending.Push(new KeyValuePair<string, int>(child, at.Value + 1));
                }
            }
        }

        internal static bool Check(string rawCheckout, string rawArtifact, IReadOnlyList<string> declaredPaths)
        {
            if (!RuntimeInformation.IsOSPlatform(OSPlatform.Linux) ||
                RuntimeInformation.ProcessArchitecture != Architecture.X64)
                return false;
            IntPtr memory = IntPtr.Zero;
            try
            {
                string checkout = Full(rawCheckout, true), artifact = Full(rawArtifact, false);
                Need(Path.GetFileName(artifact) == "limit-basis-sizing-optin" && artifact != checkout &&
                    !Under(artifact, checkout) && !Under(checkout, artifact) &&
                    declaredPaths.Count > 0 && declaredPaths.Count <= 16);
                memory = Marshal.AllocHGlobal(BufferBytes);
                var source = Walk(checkout, true, true, null, memory);
                var root = Walk(artifact, true, false, source.Mount, memory);
                if (root != null)
                {
                    Need(root.Inode != source.Inode);
                    Inventory(artifact, source.Mount, memory);
                }
                foreach (var item in declaredPaths)
                {
                    string path = Full(item, true);
                    Need(path == artifact || Under(path, artifact));
                    Walk(path, false, false, source.Mount, memory);
                }
                return true;
            }
            catch (Exception e) when (e is IOException || e is InvalidDataException || e is UnauthorizedAccessException ||
                e is ArgumentException || e is NotSupportedException || e is Win32Exception ||
                e is DllNotFoundException || e is EntryPointNotFoundException || e is BadImageFormatException)
            { return false; }
            finally
            {
                if (memory != IntPtr.Zero) Marshal.FreeHGlobal(memory);
            }
        }
    }
}
