using System.Runtime.InteropServices;

namespace Egm.Omarchy.Preview;

internal static class GtkRecordedQuotes
{
    internal const string Gtk = "libgtk-3.so.0";
    internal const string Cairo = "libcairo.so.2";
    internal static readonly string[] GtkExports =
        ["gtk_drawing_area_new", "gtk_widget_get_allocated_width", "gtk_widget_get_allocated_height"];
    internal static readonly string[] CairoExports =
        ["cairo_save", "cairo_restore", "cairo_set_source_rgb", "cairo_paint", "cairo_set_line_width",
         "cairo_set_dash", "cairo_move_to", "cairo_line_to", "cairo_new_path", "cairo_arc", "cairo_fill", "cairo_stroke"];

    // GtkWidget::draw passes the borrowed cairo_t between the widget and user_data,
    // and returns gboolean (native int). Only the native widget owns this pointer.
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    internal delegate int Draw(nint widget, nint cairo, nint userData);

    internal static nint Create() => gtk_drawing_area_new();

    // Cairo can hand back a non-null error context. Its void drawing calls don't throw.
    internal static void RequireHealthyContext(nint cairo)
    {
        if (cairo == 0 || cairo_status(cairo) != 0)
            throw new InvalidOperationException("The current Explorer Cairo context reported a drawing failure.");
    }

    internal static void Clear(nint widget, nint cairo, OmarchyPalette? theme)
    {
        if (cairo == 0) return;
        cairo_save(cairo);
        try
        {
            Paint(cairo, GtkQuotePalette.Read(widget, theme).Background);
            cairo_paint(cairo);
        }
        finally { cairo_restore(cairo); }
    }

    internal static void Render(nint widget, nint cairo, RecordedQuotePlot plot, OmarchyPalette? theme, bool clearIfTooSmall = false)
    {
        int width = gtk_widget_get_allocated_width(widget), height = gtk_widget_get_allocated_height(widget);
        const double margin = 12;
        if (cairo == 0) return;
        if (width <= 2 * margin || height <= 2 * margin)
        {
            // Do not leave marks from an earlier draw on a surface too small for this plot.
            if (clearIfTooSmall) Clear(widget, cairo, theme);
            return;
        }
        double innerWidth = width - 2 * margin, innerHeight = height - 2 * margin;
        double X(RecordedQuotePoint point) => margin + (double)point.X * innerWidth;
        double Y(RecordedQuotePoint point, bool ask) => margin + (double)(ask ? point.AskY : point.BidY) * innerHeight;

        cairo_save(cairo);
        try
        {
            var colors = GtkQuotePalette.Read(widget, theme);
            Paint(cairo, colors.Background);
            cairo_paint(cairo);
            Paint(cairo, colors.Axis);
            cairo_set_line_width(cairo, 1);
            cairo_set_dash(cairo, null, 0, 0);
            cairo_new_path(cairo);
            cairo_move_to(cairo, margin, margin);
            cairo_line_to(cairo, margin, height - margin);
            cairo_line_to(cairo, width - margin, height - margin);
            cairo_stroke(cairo);
            Series(ask: false, colors.Bid);
            Series(ask: true, colors.Ask);
            if (plot.ArchiveMarkers is { } archiveMarkers)
            {
                Paint(cairo, colors.Marker);
                cairo_set_line_width(cairo, 1.8);
                cairo_set_dash(cairo, null, 0, 0);
                foreach (var marker in archiveMarkers)
                {
                    double x = margin + (double)marker.X * innerWidth;
                    double y = margin + (double)marker.Y * innerHeight;
                    const double radius = 7;
                    cairo_new_path(cairo);
                    cairo_move_to(cairo, x, y - radius);
                    cairo_line_to(cairo, x + radius, y);
                    cairo_line_to(cairo, x, y + radius);
                    cairo_line_to(cairo, x - radius, y);
                    cairo_line_to(cairo, x, y - radius);
                    cairo_stroke(cairo);
                    if (marker.FillCount <= 1) continue;
                    cairo_new_path(cairo);
                    cairo_arc(cairo, x, y, 1.8, 0, Math.Tau);
                    cairo_fill(cairo);
                }
            }
        }
        finally
        {
            // Path is not part of cairo_save/cairo_restore; do not leave ours behind.
            cairo_new_path(cairo);
            cairo_restore(cairo);
        }

        void Series(bool ask, GtkQuoteColor col)
        {
            Paint(cairo, col);
            cairo_set_line_width(cairo, 2);
            cairo_set_dash(cairo, ask ? AskDash : null, ask ? AskDash.Length : 0, 0);
            foreach (var segment in plot.Segments)
            {
                var points = segment.Points;
                if (points.Length < 2) continue;
                cairo_new_path(cairo);
                cairo_move_to(cairo, X(points[0]), Y(points[0], ask));
                for (int i = 1; i < points.Length; ++i) cairo_line_to(cairo, X(points[i]), Y(points[i], ask));
                cairo_stroke(cairo);
            }
            // Even isolated quotes are visible. Hollow larger asks preserve both marks when prices coincide.
            cairo_set_dash(cairo, null, 0, 0);
            foreach (var segment in plot.Segments)
                foreach (var point in segment.Points)
                {
                    cairo_new_path(cairo);
                    cairo_arc(cairo, X(point), Y(point, ask), ask ? 4.5 : 2.5, 0, Math.Tau);
                    if (ask) cairo_stroke(cairo);
                    else cairo_fill(cairo);
                }
        }
    }

    private static void Paint(nint cairo, GtkQuoteColor col) =>
        cairo_set_source_rgb(cairo, col.Red, col.Green, col.Blue);

    private static readonly double[] AskDash = [5, 4];

    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_drawing_area_new();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern int gtk_widget_get_allocated_width(nint widget);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern int gtk_widget_get_allocated_height(nint widget);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern int cairo_status(nint context);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_save(nint context);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_restore(nint context);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_set_source_rgb(nint context, double red, double green, double blue);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_paint(nint context);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_set_line_width(nint context, double width);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_set_dash(nint context, [In] double[]? dashes, int count, double offset);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_move_to(nint context, double x, double y);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_line_to(nint context, double x, double y);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_new_path(nint context);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_arc(nint context, double x, double y, double radius, double start, double end);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_fill(nint context);
    [DllImport(Cairo, CallingConvention = CallingConvention.Cdecl)] private static extern void cairo_stroke(nint context);
}
