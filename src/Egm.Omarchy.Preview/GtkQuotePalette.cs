using System.Runtime.InteropServices;

namespace Egm.Omarchy.Preview;

[StructLayout(LayoutKind.Sequential)]
internal readonly record struct GtkQuoteColor(double Red, double Green, double Blue, double Alpha = 1)
{
    internal bool Opaque => Channel(Red) && Channel(Green) && Channel(Blue) &&
        double.IsFinite(Alpha) && Alpha is >= 0.99 and <= 1;

    private static bool Channel(double value) => double.IsFinite(value) && value is >= 0 and <= 1;

    internal GtkQuoteColor Rgb8 => new(RoundChannel(Red), RoundChannel(Green), RoundChannel(Blue));
    private static double RoundChannel(double value) => Math.Round(value * 255) / 255;

    private double Luminance => 0.2126 * Linear(Red) + 0.7152 * Linear(Green) + 0.0722 * Linear(Blue);

    private static double Linear(double value) => value <= .04045 ? value / 12.92 : Math.Pow((value + .055) / 1.055, 2.4);

    internal double Contrast(GtkQuoteColor other)
    {
        double lhs = Luminance, rhs = other.Luminance;
        return (Math.Max(lhs, rhs) + .05) / (Math.Min(lhs, rhs) + .05);
    }
}

internal sealed record GtkQuotePalette(GtkQuoteColor Background, GtkQuoteColor Axis,
    GtkQuoteColor Bid, GtkQuoteColor Ask, GtkQuoteColor Marker)
{
    private const string Gtk = GtkRecordedQuotes.Gtk;
    private static readonly GtkQuoteColor Black = new(.10, .12, .15);
    private static readonly GtkQuoteColor Light = new(.98, .98, .98);
    private static readonly GtkQuoteColor Pitch = new(0, 0, 0);
    private static readonly GtkQuoteColor Bright = new(1, 1, 1);
    private static bool styleUnavailable;

    internal static bool? EffectiveDark(nint widget)
    {
        var (fg, bg, _, _, _) = GtkColors(widget);
        if (bg is { } background)
            return Bright.Contrast(background) > Pitch.Contrast(background);
        // A lone foreground is not reliable enough to reject a desktop palette.
        _ = fg;
        return null;
    }

    internal static GtkQuotePalette Read(nint widget, OmarchyPalette? theme)
    {
        var (foreground, background, accent, warning, selected) = theme is { } desktop
            ? ((GtkQuoteColor?)desktop.Foreground, (GtkQuoteColor?)desktop.Background, (GtkQuoteColor?)desktop.Accent, desktop.Warning, desktop.Marker)
            : GtkColors(widget);
        GtkQuoteColor bg = background ?? (foreground is { } fg && fg.Contrast(Black) > fg.Contrast(Light) ? Black : Light);
        bool dark = Bright.Contrast(bg) > Pitch.Contrast(bg);
        GtkQuoteColor neutral = dark ? Bright : Pitch;
        GtkQuoteColor axis = Choose(foreground, dark ? new(.75, .78, .82) : new(.31, .33, .37), 4.5);
        GtkQuoteColor bidFallback = dark ? new(.49, .72, 1) : new(.07, .28, .68);
        GtkQuoteColor bid = Choose(accent, bidFallback, 3);
        GtkQuoteColor ask = warning is { } supplied && supplied.Contrast(bg) >= 3
            ? supplied : AskFallback();
        return new(bg, axis, bid, ask, Choose(selected, dark ? new(.91, .64, 1) : new(.49, .10, .45), 3));

        GtkQuoteColor AskFallback()
        {
            var usual = Choose(null, dark ? new(1, .69, .39) : new(.73, .25, .07), 3);
            var bid8 = bid.Rgb8;
            var bg8 = bg.Rgb8;
            bool Eligible(GtkQuoteColor rgb8) => rgb8 != bid8 && rgb8.Contrast(bg8) >= 3;

            if (Eligible(usual.Rgb8)) return usual;
            return new[] { bidFallback, neutral, Black, Light }.Select(color => color.Rgb8)
                .First(Eligible);
        }

        GtkQuoteColor Choose(GtkQuoteColor? themed, GtkQuoteColor fallback, double minimum) =>
            themed is { } c && c.Contrast(bg) >= minimum ? c :
            fallback.Contrast(bg) >= minimum ? fallback : neutral;
    }

    private static (GtkQuoteColor? Foreground, GtkQuoteColor? Background, GtkQuoteColor? Accent,
        GtkQuoteColor? Warning, GtkQuoteColor? Selected) GtkColors(nint widget)
    {
        GtkQuoteColor? foreground = null, background = null, accent = null, warning = null, selected = null;
        if (!styleUnavailable)
        {
            try
            {
                nint style = gtk_widget_get_style_context(widget);
                if (style != 0)
                {
                    gtk_style_context_get_color(style, gtk_style_context_get_state(style), out GtkQuoteColor actual);
                    foreground = actual.Opaque ? actual : Named("theme_fg_color");
                    background = Named("theme_bg_color") ?? Named("theme_base_color");
                    accent = Named("accent_color") ?? Named("theme_selected_bg_color");
                    warning = Named("warning_color");
                    selected = Named("success_color");

                    GtkQuoteColor? Named(string name) =>
                        gtk_style_context_lookup_color(style, name, out GtkQuoteColor value) != 0 && value.Opaque ? value : null;
                }
            }
            // Older headless test doubles need not supply optional theme symbols.
            catch (EntryPointNotFoundException) { styleUnavailable = true; }
        }

        return (foreground, background, accent, warning, selected);
    }

    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)]
    private static extern nint gtk_widget_get_style_context(nint widget);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)]
    private static extern uint gtk_style_context_get_state(nint context);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)]
    private static extern void gtk_style_context_get_color(nint context, uint state, out GtkQuoteColor color);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)]
    private static extern int gtk_style_context_lookup_color(nint context,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string name, out GtkQuoteColor color);
}
