using System.Security;
using Egm.Omarchy.Preview;

internal static partial class GtkDesktop
{
    private static string PlaybackRuleMarkup(RecordedNativeRule rule) =>
        SecurityElement.Escape(rule.Heading) + "\n<b>" + SecurityElement.Escape(rule.Disposition) +
        "</b>: " + SecurityElement.Escape(rule.Explanation);

    // Only immutable pre-verified playback frames reach this native-only adapter. No feed,
    // model, console commands, or stage/time selection is connected to the display.
    internal static int RunSameRunPlayback(SameRunPaperPlaybackPlan plan)
    {
        if (!HasDisplayEnvironment())
        {
            Console.Error.WriteLine("Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.");
            return 3;
        }
        if (!Probe(includeRecordedForecastBars: true, includePlaybackVisibility: true).ExportsAvailable ||
            Inspect(Gtk, "gtk_button_new_with_label") is not { Loadable: true, MissingExports.Length: 0 })
        {
            Console.Error.WriteLine("Required GTK 3 playback exports unavailable; no display initialized.");
            return 3;
        }

        gdk_set_allowed_backends("wayland");
        if (gtk_init_check(0, 0) == 0)
        {
            Console.Error.WriteLine("GTK 3 runtime or local display could not be initialized; no visual acceptance claimed.");
            return 3;
        }

        nint window = Required(gtk_window_new(0));
        nint box = Required(gtk_box_new(1, 10));
        gtk_window_set_title(window, "Same-Run Paper Playback (recorded synthetic)");
        gtk_window_set_default_size(window, 810, 630);
        gtk_container_set_border_width(box, 14);
        gtk_container_add(window, box);
        nint body = Label();
        var forecast = Enumerable.Range(0, 3).Select(_ => (Caption: Label(optional: true), Bar: Bar())).ToArray();
        nint ruleCaption = Label();
        nint ruleBar = Bar();

        nint blocker = Required(gtk_button_new_with_label("Show blocking order"));
        gtk_widget_set_no_show_all(blocker, 1);
        gtk_box_pack_start(box, blocker, 0, 1, 0);
        nint explanation = Label(optional: true);

        int index = 0;
        bool closed = false;
        bool renderFailed = false;
        uint source = 0;
        Timer tick = _ =>
        {
            if (closed || source == 0) return 0;
            try
            {
                Paint(plan.Frames[++index]);
                if (!plan.Frames[index].EndOfRecording) return 1;
            }
            catch (Exception)
            {
                renderFailed = closed = true;
                gtk_widget_hide(window);
                if (gtk_main_level() != 0) gtk_main_quit();
            }
            // Returning zero deactivates this GLib source; no second removal or fourth paint.
            source = 0;
            return 0;
        };

        var slot = new NativeSlot(window, body, []);
        Bind(slot, blocker, "clicked", () =>
        {
            if (closed || source != 0 || plan.Frames[index].BlockingOrderDetail is not { } detail) return;
            gtk_label_set_text(explanation, detail);
            gtk_widget_show(explanation);
        });
        Bind(slot, window, "destroy", () =>
        {
            closed = true;
            StopTimer();
            if (gtk_main_level() != 0) gtk_main_quit();
        });
        Paint(plan.Frames[0]);
        try
        {
            source = g_timeout_add(checked((uint)plan.DisplayIntervalMs), tick, 0);
            if (source == 0)
                throw new InvalidOperationException("GTK could not start the finite local playback timer.");
            gtk_widget_show_all(window);
            gtk_main();
        }
        finally
        {
            StopTimer();
            GC.KeepAlive(tick);
            GC.KeepAlive(slot);
        }
        if (!renderFailed) return 0;
        Console.Error.WriteLine("Local recorded playback could not update safely; no engine action was taken.");
        return 1;

        void StopTimer()
        {
            if (source == 0) return;
            uint active = source;
            source = 0;
            g_source_remove(active);
        }

        void Paint(SameRunPaperPlaybackFrame frame)
        {
            // Hide both previous groups first. A single main-loop callback then projects this
            // one candidate; abstention and a skipped native rule clear their own widgets.
            foreach (var widget in forecast)
            {
                gtk_widget_hide(widget.Caption);
                gtk_widget_hide(widget.Bar);
            }
            gtk_widget_hide(ruleBar);
            if (frame.BlockingOrderDetail is not null) gtk_widget_show(blocker);
            gtk_label_set_text(body, frame.Body);
            for (int i = 0; i < forecast.Length; i++)
            {
                var widget = forecast[i];
                if (i < frame.ForecastBars.Length)
                {
                    var row = frame.ForecastBars[i];
                    gtk_label_set_text(widget.Caption, row.Label);
                    SetBar(widget.Bar, row.BarText, row.BarFraction);
                    gtk_widget_show(widget.Caption);
                }
                else
                {
                    gtk_label_set_text(widget.Caption, "");
                    SetBar(widget.Bar, null, 0);
                }
            }
            var rule = frame.NativeRule;
            try
            {
                gtk_label_set_markup(ruleCaption, PlaybackRuleMarkup(rule));
            }
            catch (EntryPointNotFoundException)
            {
                gtk_label_set_text(ruleCaption, rule.Heading + "\n" + rule.Disposition + ": " + rule.Explanation);
            }
            SetBar(ruleBar, rule.Percent is int p ? FormattableString.Invariant($"{p}%") : null,
                (rule.Percent ?? 0) / 100.0);
        }

        nint Label(bool optional = false)
        {
            nint label = Required(gtk_label_new(""));
            gtk_label_set_xalign(label, 0);
            gtk_label_set_line_wrap(label, 1);
            gtk_label_set_selectable(label, 1);
            if (optional) gtk_widget_set_no_show_all(label, 1);
            gtk_box_pack_start(box, label, 0, 1, 0);
            return label;
        }

        nint Bar()
        {
            nint bar = Required(gtk_progress_bar_new());
            gtk_widget_set_no_show_all(bar, 1);
            gtk_box_pack_start(box, bar, 0, 1, 0);
            return bar;
        }

        static nint Required(nint widget) => widget != 0 ? widget :
            throw new InvalidOperationException("GTK could not create a recorded playback widget.");

        static void SetBar(nint widget, string? text, double fraction)
        {
            gtk_progress_bar_set_fraction(widget, fraction);
            gtk_progress_bar_set_text(widget, text ?? "");
            gtk_progress_bar_set_show_text(widget, text is null ? 0 : 1);
            if (text is not null) gtk_widget_show(widget);
        }
    }
}
