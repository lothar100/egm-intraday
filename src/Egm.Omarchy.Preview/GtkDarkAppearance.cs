using System.Runtime.InteropServices;

namespace Egm.Omarchy.Preview;

internal static class GtkDarkAppearance
{
    private const string Property = "gtk-application-prefer-dark-theme";
    private const nuint BooleanType = 20; // G_TYPE_MAKE_FUNDAMENTAL(5); confirm "gboolean" before use.
    internal static readonly string[] GtkExports = ["gtk_settings_get_default"];
    internal static readonly string[] ObjectExports =
    [
        "g_type_from_name", "g_value_init", "g_value_set_boolean", "g_value_get_boolean",
        "g_value_unset", "g_object_set_property", "g_object_get_property"
    ];

    // Linux x64 GValue: aligned storage for GType and two unions. Treat contents
    // as opaque, including the type tag: only GObject reads/writes the buffer.
    [StructLayout(LayoutKind.Sequential, Size = 24)]
    internal struct ValueStorage { private long alignment; }

    [StructLayout(LayoutKind.Sequential)]
    private struct LayoutProbe { private byte prefix; internal ValueStorage Value; }

    private static bool SupportedLayout() =>
        OperatingSystem.IsLinux() && RuntimeInformation.ProcessArchitecture == Architecture.X64 && IntPtr.Size == 8 &&
        Marshal.SizeOf<ValueStorage>() == 24 && Marshal.OffsetOf<LayoutProbe>(nameof(LayoutProbe.Value)) == 8;

    internal static string? Prepare(bool dark, Func<bool> exportsAvailable, Func<bool> initializeWayland) =>
        Prepare(dark, SupportedLayout, exportsAvailable, initializeWayland, () => Request(new GtkSettings()));

    internal static string? Prepare(bool dark, Func<bool> supportedLayout, Func<bool> exportsAvailable,
        Func<bool> initializeWayland, Func<bool> request)
    {
        if (dark && !supportedLayout()) return "App Dark preference requires a supported Linux x64 GTK 3 runtime.";
        if (!exportsAvailable()) return "Required GTK 3 native exports unavailable; no display initialized.";
        if (!initializeWayland())
            return "GTK 3 runtime or local display could not be initialized; no visual acceptance claimed.";
        if (dark && !request()) return "GTK App Dark preference could not be verified; no window opened.";
        return null;
    }

    internal static OmarchyPalette? UseStagedColors(OmarchyPalette? theme, bool? observedDark) =>
        observedDark == true && theme is { Dark: true } ? theme : null;

    internal static string StyleStatus(bool? observedDark) =>
        "App Dark preference read back as true. Initial GTK window style: " +
        (observedDark switch { true => "dark", false => "light", null => "unknown" }) +
        ". This is not a visual check.";

    internal interface ISettings
    {
        nint DefaultSettings();
        nuint ResolveBooleanType();
        nint Init(ref ValueStorage value, nuint type);
        void Unset(ref ValueStorage value);
        void SetBoolean(ref ValueStorage value, int enabled);
        int GetBoolean(ref ValueStorage value);
        void SetProperty(nint settings, string property, ref ValueStorage value);
        void GetProperty(nint settings, string property, ref ValueStorage value);
    }

    internal static bool Request(ISettings gtk)
    {
        nint settings = gtk.DefaultSettings(); // borrowed; never unref
        if (settings == 0 || gtk.ResolveBooleanType() != BooleanType) return false;
        ValueStorage value = default;
        if (gtk.Init(ref value, BooleanType) == 0) return false;
        try
        {
            gtk.SetBoolean(ref value, 1);
            gtk.SetProperty(settings, Property, ref value);
            // A getter that fails to populate the buffer must not look successful.
            gtk.SetBoolean(ref value, 0);
            gtk.GetProperty(settings, Property, ref value);
            return gtk.GetBoolean(ref value) == 1;
        }
        finally { gtk.Unset(ref value); }
    }

    private sealed class GtkSettings : ISettings
    {
        private const string Gtk = "libgtk-3.so.0", GObject = "libgobject-2.0.so.0";
        public nint DefaultSettings() => gtk_settings_get_default();
        public nuint ResolveBooleanType() => g_type_from_name("gboolean");
        public nint Init(ref ValueStorage value, nuint type) => g_value_init(ref value,type);
        public void Unset(ref ValueStorage value) => g_value_unset(ref value);
        public void SetBoolean(ref ValueStorage value, int enabled) => g_value_set_boolean(ref value,enabled);
        public int GetBoolean(ref ValueStorage value) => g_value_get_boolean(ref value);
        public void SetProperty(nint settings, string property, ref ValueStorage value) =>
            g_object_set_property(settings,property,ref value);
        public void GetProperty(nint settings, string property, ref ValueStorage value) =>
            g_object_get_property(settings,property,ref value);

        [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)]
        private static extern nint gtk_settings_get_default();
        [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
        private static extern nuint g_type_from_name([MarshalAs(UnmanagedType.LPUTF8Str)] string name);
        [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
        private static extern nint g_value_init(ref ValueStorage value, nuint type);
        [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
        private static extern void g_value_unset(ref ValueStorage value);
        [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
        private static extern void g_value_set_boolean(ref ValueStorage value, int enabled);
        [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
        private static extern int g_value_get_boolean(ref ValueStorage value);
        [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
        private static extern void g_object_set_property(nint settings,
            [MarshalAs(UnmanagedType.LPUTF8Str)] string property, ref ValueStorage value);
        [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)]
        private static extern void g_object_get_property(nint settings,
            [MarshalAs(UnmanagedType.LPUTF8Str)] string property, ref ValueStorage value);
    }
}

