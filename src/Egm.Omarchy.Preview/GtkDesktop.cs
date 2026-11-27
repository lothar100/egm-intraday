using Egm.Omarchy.Preview;
using System.Runtime.InteropServices;

internal sealed record NativeLibraryCheck(string Library, bool Loadable, string[] MissingExports);
internal sealed record NativeAbiProbe(int SchemaVersion, string Kind, bool DisplayInitialized, bool ExportsAvailable,
    NativeLibraryCheck[] Libraries);

internal static class GtkDesktop
{
    private const string Gtk = "libgtk-3.so.0";
    private const string Gdk = "libgdk-3.so.0";
    private const string GObject = "libgobject-2.0.so.0";
    private const string GLib = "libglib-2.0.so.0";

    internal static bool HasDisplayEnvironment()
    {
        var socket = Environment.GetEnvironmentVariable("WAYLAND_DISPLAY");
        var runtime = Environment.GetEnvironmentVariable("XDG_RUNTIME_DIR");
        return OperatingSystem.IsLinux() && socket is { Length: >= 1 and <= 64 } && socket is not ("." or "..") &&
            socket.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-' or '.') &&
            runtime is not null && Path.IsPathFullyQualified(runtime) &&
            string.IsNullOrEmpty(Environment.GetEnvironmentVariable("WAYLAND_SOCKET"));
    }

    private static readonly string[] ScrollableExports =
    [
        "gtk_scrolled_window_new", "gtk_scrolled_window_set_policy", "gtk_text_view_new",
        "gtk_text_view_set_editable", "gtk_text_view_set_cursor_visible", "gtk_text_view_set_wrap_mode",
        "gtk_text_view_get_buffer", "gtk_text_buffer_set_text"
    ];

    internal static NativeAbiProbe Probe(bool includeScrollable = false)
    {
        NativeLibraryCheck[] libs =
        [
            Inspect(Gtk, [ "gtk_init_check", "gtk_window_new", "gtk_window_set_title", "gtk_window_set_default_size",
                "gtk_window_present", "gtk_box_new", "gtk_box_pack_start", "gtk_container_add",
                "gtk_container_set_border_width", "gtk_label_new", "gtk_label_set_text", "gtk_label_set_xalign", "gtk_label_set_line_wrap",
                "gtk_label_set_selectable", "gtk_menu_bar_new", "gtk_menu_new", "gtk_menu_item_new_with_label",
                "gtk_menu_item_set_submenu", "gtk_menu_shell_append", "gtk_widget_show_all", "gtk_main",
                "gtk_main_level", "gtk_main_quit", .. (includeScrollable ? ScrollableExports : []) ]),
            Inspect(GObject, "g_signal_connect_data"),
            Inspect(Gdk, "gdk_set_allowed_backends"),
            Inspect(GLib, "g_timeout_add", "g_source_remove")
        ];
        return new(1, "gtk3SymbolProbe", false, libs.All(x => x.Loadable && x.MissingExports.Length == 0), libs);
    }

    private static NativeLibraryCheck Inspect(string library, params string[] symbols)
    {
        if (!OperatingSystem.IsLinux() || !NativeLibrary.TryLoad(library, out nint handle))
            return new(library, false, symbols);
        try
        {
            return new(library, true, symbols.Where(s => !NativeLibrary.TryGetExport(handle, s, out _)).ToArray());
        }
        finally { NativeLibrary.Free(handle); }
    }

    internal static int Run(NativeWindowPlan plan, INativeFeed? feed = null) => Run(plan.InitialWindows, feed);

    internal static int Run(NativeWindow[] specs) => Run(specs, null);

    private static int Run(NativeWindow[] specs, INativeFeed? feed)
    {
        if (!HasDisplayEnvironment())
        {
            Console.Error.WriteLine("Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.");
            return 3;
        }
        bool scrollable = specs.Any(x => x.Scrollable);
        if (scrollable && feed is not null) throw new InvalidOperationException("Scrollable text is for static archives only.");
        if (!Probe(scrollable).ExportsAvailable)
        {
            Console.Error.WriteLine("Required GTK 3 native exports unavailable; no display initialized.");
            return 3;
        }
        // Set the policy in GDK itself before initialization, independent of libc env propagation.
        gdk_set_allowed_backends("wayland");
        if (gtk_init_check(0, 0) == 0)
        {
            Console.Error.WriteLine("GTK 3 runtime or local display could not be initialized; no visual acceptance claimed.");
            return 3;
        }

        var windows = new Dictionary<string, NativeSlot>(StringComparer.Ordinal);
        foreach (var spec in specs) Open(spec.Role);
        uint timerId = 0;
        long renderedVersion = 0;
        bool renderFailed = false;
        Timer? timer = null;
        try
        {
            if (feed is not null)
            {
                timer = _ =>
                {
                    try
                    {
                        var next = feed.Latest;
                        if (next.Version != renderedVersion)
                        {
                            var projected = NativePresentation.Build(next.Projection, next.EndReason);
                            foreach (var spec in projected.InitialWindows)
                                if (windows.TryGetValue(spec.Role, out var slot))
                                    gtk_label_set_text(slot.Label, spec.Body);
                            specs = projected.InitialWindows;
                            renderedVersion = next.Version;
                        }
                    }
                    catch (Exception)
                    {
                        // A partial view could otherwise look current after a paint failure.
                        renderFailed = true;
                        feed.Stop();
                        gtk_main_quit();
                    }
                    return 1;
                };
                timerId = g_timeout_add(50, timer, 0);
                if (timerId == 0) throw new InvalidOperationException("GTK could not start its local projection timer.");
                feed.Start();
            }
            gtk_main();
        }
        finally
        {
            feed?.Stop();
            if (timerId != 0) g_source_remove(timerId);
            GC.KeepAlive(timer);
            GC.KeepAlive(windows);
        }
        if (!renderFailed) return 0;
        Console.Error.WriteLine("Native projection could not update safely; the local preview exited.");
        return 1;

        void Open(string role)
        {
            if (windows.TryGetValue(role, out var existing))
            {
                gtk_window_present(existing.Handle);
                return;
            }
            var spec = specs.Single(x => x.Role == role);
            nint window = gtk_window_new(0); // GTK_WINDOW_TOPLEVEL, not transient or user-positioned.
            if (window == 0) throw new InvalidOperationException("GTK failed to create the requested top-level.");
            nint label = spec.Scrollable ? 0 : gtk_label_new(spec.Body); // Plain UTF-8 text, not markup.
            var slot = new NativeSlot(window, label, []);
            windows.Add(spec.Role, slot);
            gtk_window_set_title(window, spec.Title);
            gtk_window_set_default_size(window, spec.Width, spec.Height);
            nint box = gtk_box_new(1, 12);
            gtk_container_set_border_width(box, 14);
            gtk_container_add(window, box);

            nint bar = gtk_menu_bar_new();
            nint root = gtk_menu_item_new_with_label("Views");
            nint menu = gtk_menu_new();
            gtk_menu_item_set_submenu(root, menu);
            gtk_menu_shell_append(bar, root);
            foreach (var target in specs)
            {
                string name = target.MenuLabel ?? (target.Role switch
                {
                    "explorer" => "Explorer", "paper" => "Paper", "detail" => target.Scrollable ? "Order lifecycle" : "Detail",
                    _ => "Live (unavailable)"
                });
                nint item = gtk_menu_item_new_with_label(name);
                gtk_menu_shell_append(menu, item);
                Bind(slot, item, "activate", () => Open(target.Role));
            }
            if (feed is NativeReattachFeed reattach)
            {
                nint reconnect = gtk_menu_item_new_with_label("Reattach read-only input");
                gtk_menu_shell_append(menu, reconnect);
                Bind(slot, reconnect, "activate", () => reattach.TryReattach(out _));
            }
            gtk_box_pack_start(box, bar, 0, 1, 0);
            if (spec.Scrollable)
            {
                nint scroller = gtk_scrolled_window_new(0, 0);
                nint view = gtk_text_view_new();
                if (scroller == 0 || view == 0) throw new InvalidOperationException("GTK could not create archive text widgets.");
                gtk_scrolled_window_set_policy(scroller, 2, 1); // GTK_POLICY_NEVER horizontally; GTK_POLICY_AUTOMATIC vertically.
                gtk_text_view_set_wrap_mode(view, 3); // GTK_WRAP_WORD_CHAR.
                gtk_text_view_set_editable(view, 0);
                gtk_text_view_set_cursor_visible(view, 0);
                gtk_text_buffer_set_text(gtk_text_view_get_buffer(view), spec.Body, -1); // Null-terminated UTF-8, never markup.
                gtk_container_add(scroller, view);
                gtk_box_pack_start(box, scroller, 1, 1, 0);
            }
            else
            {
                gtk_label_set_xalign(label, 0);
                gtk_label_set_line_wrap(label, 1);
                gtk_label_set_selectable(label, 1);
                gtk_box_pack_start(box, label, 1, 1, 0);
            }
            Bind(slot, window, "destroy", () =>
            {
                if (windows.TryGetValue(spec.Role, out var current) && current.Handle == window)
                    windows.Remove(spec.Role);
                if (windows.Count == 0 && gtk_main_level() != 0)
                {
                    feed?.Stop();
                    gtk_main_quit();
                }
            });
            gtk_widget_show_all(window);
        }
    }

    private static void Bind(NativeSlot slot, nint widget, string signal, Action action)
    {
        Signal callback = (_, _) =>
        {
            try { action(); }
            catch (Exception)
            {
                try { Console.Error.WriteLine("Local GTK operation failed. No engine controls exist."); }
                catch (Exception) { /* Do not cross a native callback boundary even if stderr is closed. */ }
            }
            finally { GC.KeepAlive(slot); }
        };
        slot.Callbacks.Add(callback);
        if (g_signal_connect_data(widget, signal, callback, 0, 0, 0) == 0)
            throw new InvalidOperationException($"GTK could not bind the local {signal} callback.");
    }

    private sealed record NativeSlot(nint Handle, nint Label, List<Signal> Callbacks);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate void Signal(nint widget, nint data);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate int Timer(nint data);

    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern int gtk_init_check(nint argc, nint argv);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_window_new(int type);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_window_set_title(nint window, [MarshalAs(UnmanagedType.LPUTF8Str)] string title);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_window_set_default_size(nint window, int width, int height);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_window_present(nint window);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_box_new(int orientation, int spacing);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_box_pack_start(nint box, nint child, int expand, int fill, uint padding);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_container_add(nint container, nint child);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_container_set_border_width(nint container, uint width);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_label_new([MarshalAs(UnmanagedType.LPUTF8Str)] string text);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_label_set_text(nint label,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string text);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_label_set_xalign(nint label, float align);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_label_set_line_wrap(nint label, int wrap);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_label_set_selectable(nint label, int selectable);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_scrolled_window_new(nint horizontal, nint vertical);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_scrolled_window_set_policy(nint window, int horizontal, int vertical);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_text_view_new();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_text_view_set_editable(nint view, int editable);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_text_view_set_cursor_visible(nint view, int visible);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_text_view_set_wrap_mode(nint view, int mode);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_text_view_get_buffer(nint view);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_text_buffer_set_text(nint buffer,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string text, int byteLength);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_menu_bar_new();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_menu_new();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_menu_item_new_with_label([MarshalAs(UnmanagedType.LPUTF8Str)] string label);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_menu_item_set_submenu(nint item, nint submenu);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_menu_shell_append(nint menu, nint child);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_widget_show_all(nint widget);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_main();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern uint gtk_main_level();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_main_quit();
    [DllImport(Gdk, CallingConvention = CallingConvention.Cdecl)] private static extern void gdk_set_allowed_backends(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string backends);
    [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)] private static extern nuint g_signal_connect_data(
        nint instance, [MarshalAs(UnmanagedType.LPUTF8Str)] string signal, Signal handler, nint data, nint destroy, uint flags);
    [DllImport(GLib, CallingConvention = CallingConvention.Cdecl)] private static extern uint g_timeout_add(uint interval, Timer callback, nint data);
    [DllImport(GLib, CallingConvention = CallingConvention.Cdecl)] private static extern int g_source_remove(uint id);
}
