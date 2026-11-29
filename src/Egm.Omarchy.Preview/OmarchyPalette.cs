using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32.SafeHandles;

namespace Egm.Omarchy.Preview;

// Only the selected Omarchy v4.5 staged data file is an input. It never
// supplies paths, shell commands, GTK names, CSS, or settings.
internal sealed record OmarchyPalette(bool Dark, GtkQuoteColor Background, GtkQuoteColor Foreground,
    GtkQuoteColor Accent, GtkQuoteColor? Warning, GtkQuoteColor? Marker, string Css)
{
    private const int AtCwd = -100, AtEmptyPath = 0x1000, Nonblock = 0x800, Directory = 0x10000;
    private const int NoFollow = 0x20000, CloseOnExec = 0x80000, PathOnly = 0x200000, Limit = 8192;
    private const uint StatFields = 0x3c7;

    private const string Gtk = GtkRecordedQuotes.Gtk, GObject = "libgobject-2.0.so.0", GLib = "libglib-2.0.so.0";
    private static bool styleUnavailable;

    // Intentionally not a general TOML loader. Treat unknown ordinary single
    // value rows as inert, refuse sections, arrays, escapes and multiline input.
    private static readonly Regex Row = new(
        """^([A-Za-z_][A-Za-z0-9_-]{0,63})[ \t]*=[ \t]*("[^"\\\x00-\x1f]*"|'[^'\\\x00-\x1f]*'|true|false|-?[0-9]+(?:\.[0-9]+)?)[ \t]*(?:#[^\x00-\x1f]*)?$""",
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);
    private static readonly Regex Rgb = new("^#[0-9A-Fa-f]{6}$", RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);

    internal static OmarchyPalette? Sample()
    {
        if (!OperatingSystem.IsLinux() || RuntimeInformation.ProcessArchitecture != Architecture.X64)
            return null;
        string? home = Environment.GetEnvironmentVariable("HOME");
        if (string.IsNullOrEmpty(home) || !Path.IsPathFullyQualified(home) || home == "/" ||
            home.IndexOf('\0') >= 0 || home.Split('/').Any(p => p is "." or ".."))
            return null;
        try
        {
            var bytes = ReadStableRegular(home.TrimEnd('/') + "/.local/state/omarchy/current/theme/colors.toml", Limit);
            return Parse(new UTF8Encoding(false, true).GetString(bytes));
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or ArgumentException or
            InvalidOperationException or DllNotFoundException or EntryPointNotFoundException or OverflowException)
        {
            return null;
        }
    }

    internal static byte[] ReadStableRegular(string path, int limit)
    {
        if (!OperatingSystem.IsLinux() || RuntimeInformation.ProcessArchitecture != Architecture.X64 ||
            !Path.IsPathFullyQualified(path) || path == "/" || path.IndexOf('\0') >= 0 ||
            path.Split('/').Any(p => p is "." or ".."))
            throw new IOException("Expected an ordinary local absolute file.");
        var parts = path.Split('/', StringSplitOptions.RemoveEmptyEntries);
        using var first = Anchor(parts);
        var a = Identity(first);
        if ((a.Mode & 0xf000) != 0x8000 || a.Links != 1 || a.Length < 1 || a.Length > (ulong)limit)
            throw new IOException("Not a bounded regular local file.");
        using var opened = Open(AtCwd, $"/proc/self/fd/{Number(first)}", Nonblock | CloseOnExec);
        if (Identity(opened) != a) throw new IOException("Local file changed before capture.");
        using var data = new FileStream(opened, FileAccess.Read);
        var bytes = new byte[checked((int)a.Length)];
        data.ReadExactly(bytes);
        using var fresh = Anchor(parts);
        if (data.ReadByte() != -1 || Identity(opened) != a || Identity(fresh) != a)
            throw new IOException("Local file changed during capture.");
        return bytes;
    }

    private static OmarchyPalette? Parse(string raw)
    {
        string[] rows = raw.Split('\n');
        if (rows.Length > 128 || raw.Any(c => char.IsControl(c) && c is not ('\r' or '\n' or '\t')))
            return null;
        var values = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (string text in rows)
        {
            string line = text.TrimEnd('\r').Trim(' ', '\t');
            if (line.Length > 512) return null;
            if (line.Length == 0 || line.StartsWith('#')) continue;
            var row = Row.Match(line);
            if (!row.Success) return null;
            string name = row.Groups[1].Value;
            if (name is not ("mode" or "background" or "foreground" or "accent" or "orange" or "magenta"))
                continue;
            string token = row.Groups[2].Value;
            if (token.Length < 2 || token[0] is not ('"' or '\'') || !values.TryAdd(name, token[1..^1]))
                return null;
        }

        string? mode = values.GetValueOrDefault("mode");
        if (mode is not ("light" or "dark")) return null;
        if (Color("background") is not { } bg || Color("foreground") is not { } fg || Color("accent") is not { } accent)
            return null;
        GtkQuoteColor? warning = Color("orange"), marker = Color("magenta");
        if (values.ContainsKey("orange") && warning is null || values.ContainsKey("magenta") && marker is null)
            return null;
        bool dark = new GtkQuoteColor(1, 1, 1).Contrast(bg) > new GtkQuoteColor(0, 0, 0).Contrast(bg);
        if (dark != (mode == "dark") || fg.Contrast(bg) < 4.5 || accent.Contrast(bg) < 3) return null;
        // Only reconstructed literal #RRGGBB values are put in a fixed CSS template.
        string css = $"progressbar trough {{ background-color: {Hex(bg)}; background-image: none; }} " +
                     $"progressbar trough progress {{ background-color: {Hex(accent)}; background-image: none; }}";
        return new(dark, bg, fg, accent, warning, marker, css);

        GtkQuoteColor? Color(string key)
        {
            string? s = values.GetValueOrDefault(key);
            if (s is null || !Rgb.IsMatch(s)) return null;
            int n = int.Parse(s.AsSpan(1), NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture);
            return new((n >> 16) / 255.0, ((n >> 8) & 255) / 255.0, (n & 255) / 255.0);
        }
    }

    private static string Hex(GtkQuoteColor c) =>
        FormattableString.Invariant($"#{(int)Math.Round(c.Red * 255):x2}{(int)Math.Round(c.Green * 255):x2}{(int)Math.Round(c.Blue * 255):x2}");

    internal void StyleProgress(nint bar)
    {
        if (styleUnavailable) return;
        nint provider = 0, error = 0;
        try
        {
            nint context = GetStyle(bar);
            if (context == 0) return;
            provider = CssNew();
            if (provider != 0 && CssLoad(provider, Css, -1, ref error) != 0 && error == 0)
                AddProvider(context, provider, 600); // GTK_STYLE_PROVIDER_PRIORITY_APPLICATION, widget only.
        }
        catch (Exception e) when (e is EntryPointNotFoundException or DllNotFoundException) { styleUnavailable = true; }
        finally
        {
            try
            {
                if (error != 0) ErrorFree(error);
                if (provider != 0) Unref(provider);
            }
            catch (Exception e) when (e is EntryPointNotFoundException or DllNotFoundException) { styleUnavailable = true; }
        }
    }

    private static SafeFileHandle Anchor(string[] parts)
    {
        const int flags = PathOnly | Directory | NoFollow | CloseOnExec;
        var here = Open(AtCwd, "/", flags);
        try
        {
            foreach (string step in parts.AsSpan(0, parts.Length - 1))
            {
                var next = Open(Number(here), step, flags);
                here.Dispose();
                here = next;
            }
            return Open(Number(here), parts[^1], PathOnly | NoFollow | CloseOnExec);
        }
        finally { here.Dispose(); }
    }

    private static int Number(SafeFileHandle fd) => fd.DangerousGetHandle().ToInt32();

    private static SafeFileHandle Open(int fd, string name, int flags)
    {
        int result = OpenAt(fd, name, flags);
        if (result < 0) throw new IOException("Fixed local theme input unavailable.");
        return new((nint)result, ownsHandle: true);
    }

    private static ThemeFile Identity(SafeFileHandle fd)
    {
        if (Statx(Number(fd), "", AtEmptyPath, StatFields, out var v) != 0 || (v.Mask & StatFields) != StatFields)
            throw new IOException("Fixed local theme input has no stable file identity.");
        return new(v.Mode, v.Links, v.Inode, v.Length, v.DeviceMajor, v.DeviceMinor, v.ChangeSeconds, v.ChangeNanos,
            v.ModifiedSeconds, v.ModifiedNanos);
    }

    private readonly record struct ThemeFile(ushort Mode, uint Links, ulong Inode, ulong Length, uint DeviceMajor,
        uint DeviceMinor, long ChangeSeconds, uint ChangeNanos, long ModifiedSeconds, uint ModifiedNanos);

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
    private static extern int Statx(int fd, [MarshalAs(UnmanagedType.LPUTF8Str)] string path, int flags, uint mask, out NativeStatx v);
    [DllImport(Gtk, EntryPoint = "gtk_widget_get_style_context")]
    private static extern nint GetStyle(nint widget);
    [DllImport(Gtk, EntryPoint = "gtk_css_provider_new")]
    private static extern nint CssNew();
    [DllImport(Gtk, EntryPoint = "gtk_css_provider_load_from_data")]
    private static extern int CssLoad(nint provider, [MarshalAs(UnmanagedType.LPUTF8Str)] string data, nint len, ref nint error);
    [DllImport(Gtk, EntryPoint = "gtk_style_context_add_provider")]
    private static extern void AddProvider(nint context, nint provider, uint priority);
    [DllImport(GObject, EntryPoint = "g_object_unref")]
    private static extern void Unref(nint obj);
    [DllImport(GLib, EntryPoint = "g_error_free")]
    private static extern void ErrorFree(nint error);
}
