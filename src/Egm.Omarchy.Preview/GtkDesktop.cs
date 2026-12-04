using Egm.Omarchy.Preview;
using System.Runtime.InteropServices;
using System.Diagnostics;

internal sealed record NativeLibraryCheck(string Library, bool Loadable, string[] MissingExports);
internal sealed record NativeAbiProbe(int SchemaVersion, string Kind, bool DisplayInitialized, bool ExportsAvailable,
    NativeLibraryCheck[] Libraries);

internal static partial class GtkDesktop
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

    private static readonly string[] ProgressExports =
    [
        "gtk_progress_bar_new", "gtk_progress_bar_set_fraction", "gtk_progress_bar_set_text",
        "gtk_progress_bar_set_show_text"
    ];

    private static readonly string[] JevExports =
        ["gtk_widget_show", "gtk_widget_hide", "gtk_widget_set_no_show_all"];

    internal static NativeAbiProbe Probe(bool includeScrollable = false, bool includeJev = false,
        bool includeRecordedQuotes = false, bool includeRecordedForecastBars = false, bool includePlaybackVisibility = false,
        bool includeStreamViewport = false, bool includeExplorerHistory = false, bool includeSymbolExplorer = false,
        bool includeStrategies = false, bool includeNotifications = false, bool includeDarkAppearance = false)
    {
        NativeLibraryCheck[] libs =
        [
            Inspect(Gtk, [ "gtk_init_check", "gtk_window_new", "gtk_window_set_title", "gtk_window_set_default_size",
                "gtk_window_present", "gtk_box_new", "gtk_box_pack_start", "gtk_container_add",
                "gtk_container_set_border_width", "gtk_label_new", "gtk_label_set_text", "gtk_label_set_xalign", "gtk_label_set_line_wrap",
                "gtk_label_set_selectable", "gtk_menu_bar_new", "gtk_menu_new", "gtk_menu_item_new_with_label",
                "gtk_menu_item_set_submenu", "gtk_menu_shell_append", "gtk_widget_show_all", "gtk_main",
                "gtk_main_level", "gtk_main_quit", .. (includeScrollable || includeStreamViewport ? ScrollableExports : []),
                .. (includeStreamViewport ? new[] { "gtk_scrolled_window_set_propagate_natural_height", "gtk_widget_set_can_focus" } : []),
                .. (includeJev || includeRecordedForecastBars ? ProgressExports : []), .. (includeJev || includePlaybackVisibility ? JevExports : []),
                .. (includeRecordedQuotes ? GtkRecordedQuotes.GtkExports : []),
                .. (includeExplorerHistory ? new[] { "gtk_widget_queue_draw" } : []),
                .. (includeSymbolExplorer ? new[] { "gtk_entry_new", "gtk_entry_get_text", "gtk_entry_set_text",
                    "gtk_entry_set_max_length", "gtk_entry_set_placeholder_text", "gtk_button_new_with_label", "gtk_button_set_label" } : []),
                .. (includeStrategies ? new[] { "gtk_button_new_with_label", "gtk_button_set_label", "gtk_label_set_markup" } : []),
                .. (includeNotifications ? new[] { "gtk_popover_new", "gtk_popover_set_modal", "gtk_popover_popup",
                    "gtk_popover_popdown", "gtk_widget_grab_focus" } : []),
                .. (includeDarkAppearance ? GtkDarkAppearance.GtkExports : []) ]),
            Inspect(GObject, ["g_signal_connect_data", .. (includeDarkAppearance ? GtkDarkAppearance.ObjectExports : [])]),
            Inspect(Gdk, "gdk_set_allowed_backends"),
            Inspect(GLib, "g_timeout_add", "g_source_remove"),
            .. (includeRecordedQuotes ? new[] { Inspect(GtkRecordedQuotes.Cairo,
                [.. GtkRecordedQuotes.CairoExports, .. (includeExplorerHistory ? new[] { "cairo_status" } : [])]) } : [])
        ];
        string kind = includeRecordedQuotes ? "gtk3RecordedQuotesSymbolProbe" :
            includeJev ? "gtk3SyntheticJevSymbolProbe" : "gtk3SymbolProbe";
        return new(1, kind, false, libs.All(x => x.Loadable && x.MissingExports.Length == 0), libs);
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

    internal static int Run(NativeWindowPlan plan, INativeFeed? feed = null, CurrentStreamAdvisory? advisory = null) =>
        Run(plan.InitialWindows, feed, currentAdvisory: advisory);

    internal static int RunExplorerHistory(CurrentExplorerHistory history, INativeFeed feed) =>
        Run(history.Build(feed.Latest).InitialWindows, feed, explorerHistory: history);

    internal static int RunJointOperator(CurrentExplorerHistory history, CurrentStreamAdvisory advisory, INativeFeed feed)
    {
        NativeWindowPlan Project(NativeFeedUpdate update) => JointOperatorMode.Build(history, advisory, update);
        return Run(Project(feed.Latest).InitialWindows, feed, currentAdvisory: advisory, explorerHistory: history, joint: Project);
    }

    internal static int RunJointReview(IReadOnlyList<NativeWindowPlan> archive)
    {
        if (archive.Count != 5 || archive.Where((cut, i) => cut.Cursor.Status != "selectedHistoricalFixture" ||
                cut.Cursor.Revision != i || cut.ControlsAvailable).Any())
            throw new InvalidOperationException("Expected five exact historical Joint selections.");
        return Run(archive[0].InitialWindows, null, historicalReview: archive);
    }

    internal static int RunPaperHour(PaperHourMode hour, SymbolExplorer? symbols=null, bool dark=false) =>
        Run(hour.View(new HourPlayback(),symbols).InitialWindows, null, hour: hour, symbols: symbols, dark: dark);

    internal static int RunStrategies(StrategyTimelineProjection.Gui strategies,bool notifications=false) =>
        Run(strategies.Windows(0,"Playing",null),null,strategies:strategies,
            notices:notifications?strategies.Notifications():null);

    internal static int RunPaperOrderTelemetry(PaperOrderTelemetry telemetry, INativeFeed feed) =>
        Run(telemetry.Build(feed.Latest).InitialWindows, feed, paperTelemetry: telemetry);

    internal static int Run(NativeWindow[] specs) => Run(specs, null);

#if EGM_SHADOW_ADVISORY_EVIDENCE
    internal static int RunShadowDetail(NativeShadowDetailSession session) =>
        Run([], session, shadow: session);
#endif

    internal static int RunJev(NativeWindow[] specs, RecordedUnitCapSection? recordedRule) =>
        Run(specs, null, syntheticJev: true, recordedRule);

    private static int Run(NativeWindow[] specs, INativeFeed? feed, bool syntheticJev = false,
        RecordedUnitCapSection? recordedRule = null, CurrentStreamAdvisory? currentAdvisory = null,
        CurrentExplorerHistory? explorerHistory = null,
        Func<NativeFeedUpdate, NativeWindowPlan>? joint = null, PaperOrderTelemetry? paperTelemetry = null,
        IReadOnlyList<NativeWindowPlan>? historicalReview = null, PaperHourMode? hour = null, SymbolExplorer? symbols = null,
        StrategyTimelineProjection.Gui? strategies = null,StrategyNotifications? notices = null,bool dark = false
#if EGM_SHADOW_ADVISORY_EVIDENCE
        , NativeShadowDetailSession? shadow = null
#endif
        )
    {
        if (!HasDisplayEnvironment())
        {
            Console.Error.WriteLine("Native GTK needs a local Linux Wayland display; no GTK initialization was attempted.");
            return 3;
        }
#if EGM_SHADOW_ADVISORY_EVIDENCE
        ShadowView? shadowView = null;
        if (shadow is not null)
        {
            if (!ReferenceEquals(feed, shadow) || specs.Length != 0 || syntheticJev || recordedRule is not null ||
                currentAdvisory is not null || explorerHistory is not null || joint is not null ||
                paperTelemetry is not null || historicalReview is not null || hour is not null ||
                symbols is not null || strategies is not null || notices is not null)
                throw new InvalidOperationException("Expected the exclusive private shadow Detail mode.");
            shadowView = shadow.Read();
            specs = NativeShadowDetailSession.Windows(shadowView);
        }
#endif
        bool scrollable = specs.Any(x => x.Scrollable);
        if (scrollable && feed is not null) throw new InvalidOperationException("Scrollable text is for static archives only.");
        bool review = historicalReview is not null;
        bool changingChart = explorerHistory is not null || review || hour is not null;
        bool changingAdvisory = currentAdvisory is not null || review || hour is not null || strategies is not null;
        bool chart = changingChart || specs.Any(x => x.RecordedQuotes is not null);
        bool recordedBars = specs.Any(x => x.RecordedForecast is { Rows.Length: > 0 } ||
            x.RecordedNativeRule?.Percent is not null);
        bool latestOnMenu = currentAdvisory is not null || explorerHistory is not null || paperTelemetry is not null;
#if EGM_SHADOW_ADVISORY_EVIDENCE
        if (shadow is not null) { changingAdvisory = true; latestOnMenu = true; }
#endif
        if (latestOnMenu && feed is null || (currentAdvisory is not null && explorerHistory is not null) != (joint is not null) ||
            review && (feed is not null || syntheticJev || latestOnMenu || recordedRule is not null))
            throw new InvalidOperationException("A current projection requires an exact verified paper feed and mode.");
        bool ExportsAvailable() => Probe(scrollable || recordedRule is not null, syntheticJev, chart,
            recordedBars || changingAdvisory, includePlaybackVisibility: changingAdvisory,
            includeStreamViewport: changingAdvisory, includeExplorerHistory: changingChart,
            includeSymbolExplorer: symbols is not null, includeStrategies: strategies is not null,
            includeNotifications: notices is not null, includeDarkAppearance: dark).ExportsAvailable;

        static bool InitializeWayland()
        {
            // Set the policy in GDK itself before initialization, independent of libc env propagation.
            gdk_set_allowed_backends("wayland");
            return gtk_init_check(0, 0) != 0;
        }

        var failure = GtkDarkAppearance.Prepare(dark, ExportsAvailable, InitializeWayland);
        if (failure is not null)
        {
            Console.Error.WriteLine(failure);
            return 3;
        }

        // Only a successfully initialized visible process samples theme data.
        var omarchyTheme = OmarchyPalette.Sample();
        bool paletteChecked = false;
        var windows = new Dictionary<string, NativeSlot>(StringComparer.Ordinal);
        var playback = JevPlayback.Initial;
        var baseline = specs;
        if (syntheticJev) specs = playback.WithWindow(baseline, recordedRule);
        uint timerId = 0;
        long renderedVersion = 0;
        bool renderFailed = false;
        int chosenRevision = 0;
        var hourPlay = new HourPlayback();
        var strategyPlay = strategies is null ? null : new StrategyPlayback(strategies.Last,strategies.StepMs);
        string? picked = null;
        Timer? timer = null;
        foreach (var spec in specs) Open(spec.Role);
        try
        {
            if (strategies is not null && strategyPlay is not null)
            {
                strategyPlay.Restart(Stopwatch.GetTimestamp());
                timer = _ =>
                {
                    try
                    {
                        if (strategyPlay.Tick(Stopwatch.GetTimestamp()))
                            PaintPlan(strategies.Windows(strategyPlay.Index,strategyPlay.Status,picked));
                    }
                    catch (Exception) { FailProjection(); }
                    if (renderFailed || strategyPlay.Status=="Complete") { timerId=0;return 0; }
                    return 1;
                };
                StartHourTimer();
            }
            if (hour is not null)
            {
                hourPlay.Restart(Stopwatch.GetTimestamp());
                timer = _ =>
                {
                    try
                    {
                        if (hourPlay.Tick(Stopwatch.GetTimestamp()))
                            PaintPlan(hour.View(hourPlay,symbols).InitialWindows);
                    }
                    catch (Exception) { FailProjection(); }
                    if (renderFailed || hourPlay.Status=="Complete") { timerId=0;return 0; }
                    return 1;
                };
                StartHourTimer();
            }
            if (feed is not null || syntheticJev)
            {
                var clock = Stopwatch.StartNew();
                timer = _ =>
                {
                    try
                    {
                        if (syntheticJev)
                        {
                            var next = playback.Step(clock.ElapsedMilliseconds);
                            if (next != playback)
                            {
                                playback = next;
                                specs = playback.WithWindow(baseline, recordedRule);
                                var decision = JevPlayback.Select(specs, JevPlayback.Role);
                                if (windows.TryGetValue(JevPlayback.Role, out var jevWindow))
                                    RenderJev(jevWindow, decision);
                            }
                        }
                        else if (feed is not null) RefreshFeed(force: false);
                    }
                    catch (Exception)
                    {
                        FailProjection();
                    }
                    return 1;
                };
                timerId = g_timeout_add(50, timer, 0);
                if (timerId == 0) throw new InvalidOperationException("GTK could not start its local projection timer.");
                feed?.Start();
            }
            if (!chart || !renderFailed) gtk_main();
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

        void StartHourTimer()
        {
            if (timerId != 0) return;
            timerId = g_timeout_add(100, timer!, 0);
            if (timerId == 0) throw new InvalidOperationException("GTK could not start the synthetic playback timer.");
        }

        void HourControl(string command)
        {
            if (strategies is not null && strategyPlay is not null)
            {
                bool updated;
                if(command=="Pause playback")
                {
                    updated=strategyPlay.Pause();
                    if(updated && timerId!=0) { g_source_remove(timerId);timerId=0; }
                }
                else if(command=="Resume playback")
                {
                    updated=strategyPlay.Resume(Stopwatch.GetTimestamp());
                    if(updated) StartHourTimer();
                }
                else
                {
                    strategyPlay.Restart(Stopwatch.GetTimestamp());
                    StartHourTimer();updated=true;
                }
                if(updated) PaintPlan(strategies.Windows(strategyPlay.Index,strategyPlay.Status,picked));
                return;
            }
            if (hour is null) return;
            bool changed;
            if (command == "Pause playback")
            {
                changed=hourPlay.Pause();
                if (changed && timerId!=0) { g_source_remove(timerId);timerId=0; }
            }
            else if (command == "Resume playback")
            {
                changed=hourPlay.Resume(Stopwatch.GetTimestamp());
                if (changed) StartHourTimer();
            }
            else
            {
                hourPlay.Restart(Stopwatch.GetTimestamp());
                StartHourTimer();changed=true;
            }
            if(changed) PaintPlan(hour.View(hourPlay,symbols).InitialWindows);
        }

        void RefreshFeed(bool force)
        {
#if EGM_SHADOW_ADVISORY_EVIDENCE
            if (shadow is not null)
            {
                var view = shadow.Read();
                if (shadowView is { } previous && NativeShadowDetailSession.SamePresentation(previous, view)) return;
                shadowView = view;
                PaintPlan(NativeShadowDetailSession.Windows(view));
                return;
            }
#endif
            var next = feed!.Latest; // Capture exactly one immutable mailbox value per paint.
            if (!force && next.Version == renderedVersion) return;
            var projected = paperTelemetry?.Build(next) ?? joint?.Invoke(next) ?? currentAdvisory?.Build(next) ?? explorerHistory?.Build(next) ??
                NativePresentation.Build(next.Projection, next.EndReason);
            PaintPlan(projected.InitialWindows);
            renderedVersion = next.Version;
        }

        void MoveReview(int distance)
        {
            var archive = historicalReview ?? throw new InvalidOperationException("No historical review.");
            int target = chosenRevision + distance;
            if (target < 0 || target >= archive.Count) return; // no wrap, no repaint, no new data.
            PaintPlan(archive[target].InitialWindows);
            chosenRevision = target;
        }

        void PaintPlan(NativeWindow[] nextSpecs, bool onlyExplorer=false)
        {
            foreach (var spec in nextSpecs)
            {
                if (onlyExplorer && spec.Role!="explorer") continue;
                if (!windows.TryGetValue(spec.Role, out var slot)) continue;
                if (slot.StreamViewport is { } viewport)
                {
                    var detail = spec.StreamDetail ?? throw new InvalidOperationException("Missing the current Detail projection.");
                    if (viewport.Summary != detail.Summary)
                        gtk_label_set_text(slot.Label, viewport.Summary = detail.Summary);
                    // Don't invalidate scroll/selection when presenting the same latest body.
                    if (viewport.Body != detail.TechnicalBody)
                        gtk_text_buffer_set_text(viewport.Buffer, viewport.Body = detail.TechnicalBody, -1);
                }
                else gtk_label_set_text(slot.Label, spec.Body);
                if (slot.CurrentAdvisories is { } rows) PaintCurrentAdvisories(rows, spec
#if EGM_SHADOW_ADVISORY_EVIDENCE
                    , shadowView
#endif
                    );
                if (slot.StreamChart is { } chartState && !ReferenceEquals(chartState.Plot, spec.RecordedQuotes))
                {
                    chartState.Plot = spec.RecordedQuotes;
                    gtk_widget_queue_draw(chartState.Area);
                }
                if (slot.Explorer is { } browser) PaintSymbolControls(browser);
                PaintFillInspector(slot,spec.FillInspection);
                if (slot.StrategyRows is { } rowsForStrategy) PaintStrategyRows(rowsForStrategy);
                if (slot.NoticeMenu is { } popup) PaintNotices(popup);
            }
            specs = nextSpecs;
        }

        void PaintSymbolControls(SymbolControls controls)
        {
            if (symbols is null || hour is null) return;
            var available=symbols.Results();
            gtk_label_set_text(controls.Status,available.Length==0?"No matching symbols. The selected chart stays open.":
                symbols.ShowFavorites?$"Favorites · {available.Length} matching":$"Symbol results · {available.Length} matching");
            gtk_button_set_label(controls.Favorite,symbols.FavoriteButton);
            gtk_button_set_label(controls.Filter,symbols.FilterButton);
            foreach (var (entry,widget) in controls.Rows)
            {
                gtk_button_set_label(widget,symbols.Row(entry));
                if (available.Any(x=>x.Key==entry.Key)) gtk_widget_show(widget);
                else gtk_widget_hide(widget);
            }
            int last=hour.LatestNativeFill(hourPlay);
            if (last<0)
            {
                gtk_label_set_text(controls.RecentLabel,"Recently Traded · no accepted native fills yet");
                gtk_widget_hide(controls.Recent);
            }
            else
            {
                string when=TimeSpan.FromMilliseconds(last*(long)HourPlayback.Dwell).ToString(@"hh\:mm\:ss",System.Globalization.CultureInfo.InvariantCulture);
                gtk_label_set_text(controls.RecentLabel,$"Recently Traded in this TEST run · last accepted fill {when}");
                gtk_widget_show(controls.Recent);
            }
        }

        void PaintFillInspector(NativeSlot slot,PaperHourMode.FillInspectionRequest? request)
        {
            if (slot.FillInspectorButton==0) return;
            slot.FillInspectorRequest=request;
            if (request is null) gtk_widget_hide(slot.FillInspectorButton);
            else
            {
                gtk_button_set_label(slot.FillInspectorButton,request.Clear ? "Clear fill inspection" : "Inspect latest recorded fill");
                gtk_widget_show(slot.FillInspectorButton);
            }
        }

        void AddFillInspector(NativeSlot owner,nint box,PaperHourMode session)
        {
            nint button=gtk_button_new_with_label("Inspect latest recorded fill");
            if(button==0) throw new InvalidOperationException("Could not create the recorded fill inspector.");
            owner.FillInspectorButton=button;
            gtk_widget_set_no_show_all(button,1);
            gtk_box_pack_start(box,button,0,0,0);
            Bind(owner,button,"clicked",()=>MenuOperation(()=>
            {
                if (!windows.TryGetValue("explorer",out var live) || !ReferenceEquals(live,owner) ||
                    owner.FillInspectorRequest is not { } request || !session.ApplyFillInspection(request))
                    return;
                PaintPlan(session.View(hourPlay,symbols).InitialWindows);
                if (!request.Clear) Open("detail");
            }));
        }

        void AddSymbolControls(NativeSlot owner,nint box)
        {
            var catalog=symbols ?? throw new InvalidOperationException("Missing symbol catalog.");
            var session=hour ?? throw new InvalidOperationException("Missing paper session.");
            var search=gtk_entry_new();
            var filter=gtk_button_new_with_label(catalog.FilterButton);
            var favorite=gtk_button_new_with_label(catalog.FavoriteButton);
            var status=gtk_label_new("");
            var results=gtk_box_new(1,3);
            var firstRow=gtk_box_new(0,3);
            var secondRow=gtk_box_new(0,3);
            var controls=gtk_box_new(0,6);
            var recentRow=gtk_box_new(0,6);
            var recentLabel=gtk_label_new("");
            var recent=gtk_button_new_with_label("TEST · native simulated fill");
            if (new[] { search, filter, favorite, status, results, firstRow, secondRow, controls, recentRow, recentLabel, recent }.Contains(0))
                throw new InvalidOperationException("Could not create the symbol Explorer controls.");
            gtk_entry_set_max_length(search,40);
            gtk_entry_set_placeholder_text(search,"Search stocks, crypto, or TEST");
            gtk_entry_set_text(search,catalog.Query);
            gtk_box_pack_start(controls,search,1,1,0);
            gtk_box_pack_start(controls,filter,0,0,0);
            gtk_box_pack_start(controls,favorite,0,0,0);
            gtk_label_set_line_wrap(status,1);
            gtk_label_set_xalign(status,0);
            gtk_label_set_line_wrap(recentLabel,1);
            gtk_label_set_xalign(recentLabel,0);
            List<(SymbolExplorer.Entry Entry,nint Widget)> buttons=[];
            foreach(var entry in catalog.Catalog)
            {
                var widget=gtk_button_new_with_label(catalog.Row(entry));
                if (widget==0) throw new InvalidOperationException("Could not create a symbol result row.");
                buttons.Add((entry,widget));
                gtk_widget_set_no_show_all(widget,1);
                gtk_box_pack_start(buttons.Count<=3?firstRow:secondRow,widget,0,0,0);
                Bind(owner,widget,"clicked",()=>Use(entry.Key));
            }
            gtk_box_pack_start(results,firstRow,0,1,0);
            gtk_box_pack_start(results,secondRow,0,1,0);
            gtk_widget_set_no_show_all(recent,1);
            gtk_box_pack_start(recentRow,recentLabel,1,1,0);
            gtk_box_pack_start(recentRow,recent,0,0,0);
            foreach(var child in new[] { controls,status,results,recentRow }) gtk_box_pack_start(box,child,0,1,0);
            var state=new SymbolControls(filter,favorite,status,recent,recentLabel,buttons.ToArray());
            owner.Explorer=state;
            Bind(owner,search,"changed",()=>MenuOperation(()=>
            {
                if (!IsCurrent()) return;
                catalog.Search(Marshal.PtrToStringUTF8(gtk_entry_get_text(search)) ?? "");
                PaintSymbolControls(state);
            }));
            Bind(owner,search,"activate",()=>
            {
                if (catalog.Results().FirstOrDefault() is { } first) Use(first.Key);
            });
            Bind(owner,filter,"clicked",()=>MenuOperation(()=>
            {
                if (!IsCurrent()) return;
                catalog.FilterFavorites();PaintSymbolControls(state);
            }));
            Bind(owner,favorite,"clicked",()=>MenuOperation(()=>
            {
                if (!IsCurrent()) return;
                catalog.ToggleFavorite();PaintSymbolControls(state);
            }));
            Bind(owner,recent,"clicked",()=>Use(SymbolExplorer.TestKey,true));

            bool IsCurrent()=>windows.TryGetValue("explorer",out var existing) && ReferenceEquals(existing,owner);
            void Use(string key,bool fromRecent=false)=>MenuOperation(()=>
            {
                if (!IsCurrent() || fromRecent && session.LatestNativeFill(hourPlay)<0) return;
                if (catalog.Select(key,fromRecent))
                    PaintPlan(session.View(hourPlay,catalog).InitialWindows,onlyExplorer:!session.HasFillInspector);
            });
        }

        void PaintStrategyRows(StrategyWidgets[] widgets)
        {
            if (strategies is null || strategyPlay is null) return;
            foreach(var row in strategies.Rows(strategyPlay.Index))
            {
                var w=widgets.Single(x=>x.Key==row.Key);
                gtk_button_set_label(w.Button,$"Open {row.Name} Detail · {row.Symbol}");
                string age=row.BlockedForMs is long ms
                    ? FormattableString.Invariant($" · blocked {ms/1000m:0.##} fixture seconds") : "";
                var tone=strategies.Tone(strategyPlay.Index,row);
                string tag=tone=="fault"?"Quote fault":tone=="veto"?"Native veto":"Normal";
                SetStrategyStatus(w.Status,$"{tag} · {row.Status}{age}. {row.StatusReason}",tone);
                string pnl=strategies.HasEconomics?row.PaperPnl:"Paper P&L unavailable";
                gtk_label_set_text(w.Facts,$"Held {row.HeldUnits} · Working leaves {row.WorkingLeaves} · {pnl}");
                for(int i=0;i<w.Nodes.Length;i++)
                {
                    var node=row.Nodes[i];
                    bool current=node.Key==row.CurrentStage;
                    string value=$"{node.Label}\n{(current?"Current: ":"")}{StrategyTimelineProjection.DisplayNode(node)}";
                    if(current) SetStrategyStatus(w.Nodes[i],value,tone);
                    else gtk_label_set_text(w.Nodes[i],value);
                }
            }
        }

        void AddStrategyRows(NativeSlot owner,nint box)
        {
            var session=strategies ?? throw new InvalidOperationException("Missing strategy fixture.");
            var clock=strategyPlay ?? throw new InvalidOperationException("Missing strategy playback.");
            List<StrategyWidgets> rendered=[];
            foreach(var row in session.Rows(clock.Index))
            {
                nint section=gtk_box_new(1,4), stages=gtk_box_new(0,5);
                nint button=gtk_button_new_with_label($"Open {row.Name} Detail · {row.Symbol}");
                nint status=gtk_label_new(""), facts=gtk_label_new("");
                if(new[]{section,stages,button,status,facts}.Contains(0))
                    throw new InvalidOperationException("Could not create a strategy row.");
                foreach(var label in new[]{status,facts})
                {
                    gtk_label_set_line_wrap(label,1);
                    gtk_label_set_xalign(label,0);
                }
                foreach(var child in new[]{button,status,stages,facts}) gtk_box_pack_start(section,child,0,1,0);
                List<nint> nodes=[];
                foreach (var _ in row.Nodes)
                {
                    nint label=gtk_label_new("");
                    if(label==0) throw new InvalidOperationException("Could not create a strategy stage node.");
                    gtk_label_set_line_wrap(label,1);
                    gtk_box_pack_start(stages,label,1,1,0);
                    nodes.Add(label);
                }
                gtk_box_pack_start(box,section,0,1,0);
                rendered.Add(new(row.Key,button,status,facts,nodes.ToArray()));
                Bind(owner,button,"clicked",()=>MenuOperation(()=>
                {
                    if(!windows.TryGetValue("strategies",out var current) || !ReferenceEquals(current,owner) ||
                       !session.IsKey(row.Key)) return;
                    picked=row.Key;
                    PaintPlan(session.Windows(clock.Index,clock.Status,picked));
                    Open("detail");
                }));
            }
            owner.StrategyRows=rendered.ToArray();
        }

        void PaintNotices(NoticeWidgets ui)
        {
            if(notices is null || strategyPlay is null) return;
            int cutoff=strategyPlay.Index;
            gtk_button_set_label(ui.Button,$"🔔 Notifications ({notices.Unread(cutoff)} unread)");
            var shown=notices.Items(ui.Snapshot,cutoff);
            gtk_label_set_text(ui.Header,shown.Length==0?"No notifications in this displayed cut.":
                $"Showing {shown.Length} · newest first. Refresh for new arrivals.");
            foreach(var (key,row) in ui.Rows)
            {
                var item=shown.SingleOrDefault(x=>x.Notice.Key==key);
                if(item is null)
                {
                    gtk_button_set_label(row,"");
                    gtk_widget_hide(row);
                }
                else
                {
                    gtk_button_set_label(row,(item.Read?"Read · ":"Mark read · ")+item.Notice.Body);
                    gtk_widget_show(row);
                }
            }
        }

        void AddNoticeMenu(NativeSlot owner,nint box)
        {
            var state=notices ?? throw new InvalidOperationException("Missing strategy notices.");
            var clock=strategyPlay ?? throw new InvalidOperationException("Missing strategy clock.");
            nint button=gtk_button_new_with_label("🔔 Notifications (0 unread)");
            if(button==0) throw new InvalidOperationException("Could not create the notifications button.");
            nint popup=gtk_popover_new(button), contents=gtk_box_new(1,4);
            nint header=gtk_label_new("No notifications in this displayed cut.");
            nint refresh=gtk_button_new_with_label("Refresh notifications");
            nint all=gtk_button_new_with_label("Mark all displayed read");
            nint close=gtk_button_new_with_label("Close notifications");
            if(new[]{popup,contents,header,refresh,all,close}.Contains(0))
                throw new InvalidOperationException("Could not create the local notifications popup.");
            gtk_popover_set_modal(popup,1);
            gtk_widget_set_no_show_all(popup,1);
            gtk_container_set_border_width(contents,8);
            gtk_container_add(popup,contents);
            gtk_label_set_line_wrap(header,1);
            foreach(var item in new[]{header,refresh,all}) gtk_box_pack_start(contents,item,0,1,0);
            var rows=state.SlotIds().Select(key=>
            {
                nint widget=gtk_button_new_with_label("");
                if(widget==0) throw new InvalidOperationException("Could not create a notifications row.");
                gtk_widget_set_no_show_all(widget,1);
                gtk_box_pack_start(contents,widget,0,1,0);
                return (Key:key,Widget:widget);
            }).ToArray();
            gtk_box_pack_start(contents,close,0,1,0);
            gtk_box_pack_start(box,button,0,1,0);
            var ui=new NoticeWidgets(button,header,rows);
            owner.NoticeMenu=ui;

            void IfRoster(Action body)=>MenuOperation(()=>
            {
                if(windows.TryGetValue("strategies",out var current) && ReferenceEquals(current,owner)) body();
            });
            Bind(owner,button,"clicked",()=>IfRoster(()=>
            {
                ui.Snapshot=state.Open(clock.Index);
                gtk_widget_show_all(contents);
                PaintNotices(ui);
                gtk_popover_popup(popup);
                gtk_widget_grab_focus(refresh);
            }));
            Bind(owner,refresh,"clicked",()=>IfRoster(()=>
            {
                if(ui.Snapshot is null) return;
                ui.Snapshot=state.Open(clock.Index);PaintNotices(ui);
            }));
            Bind(owner,all,"clicked",()=>IfRoster(()=>
            {
                state.MarkAll(ui.Snapshot,clock.Index);PaintNotices(ui);
            }));
            foreach(var (key,widget) in rows)
                Bind(owner,widget,"clicked",()=>IfRoster(()=>
                {
                    state.Mark(ui.Snapshot,clock.Index,key);PaintNotices(ui);
                }));
            Bind(owner,close,"clicked",()=>IfRoster(()=>
            {
                ui.Snapshot=null;PaintNotices(ui);gtk_popover_popdown(popup);
            }));
            Bind(owner,popup,"closed",()=>IfRoster(()=>
            {
                ui.Snapshot=null;PaintNotices(ui);
            }));
        }

        void FailProjection()
        {
            renderFailed = true;
            // Immediately clear any remaining rows before closing a partially painted opt-in view.
            foreach (var slot in windows.Values)
            {
                if (slot.StreamChart is { } chartState) chartState.Plot = null;
                if (slot.CurrentAdvisories is { } rows)
                {
                    try { PaintCurrentAdvisories(rows, null); }
                    catch (Exception) { /* The window is still closed below on any paint error. */ }
                }
            }
            feed?.Stop();
            if (gtk_main_level() != 0) gtk_main_quit();
        }

        void MenuOperation(Action action)
        {
            if (!latestOnMenu && !review)
            {
                action();
                return;
            }
            try
            {
                if (!renderFailed) action();
            }
            catch (Exception)
            {
                FailProjection();
            }
        }

        void OpenFromMenu(string role) => MenuOperation(() =>
        {
            // EOF or a new frame may land between GTK ticks. Repaint every window from
            // the same current authority update synchronously before reopen or present.
            if (latestOnMenu) RefreshFeed(force: true);
            // A same-cut reopen must not reuse an operation from the destroyed Chart.
            if (role=="explorer" && hour is { HasFillInspector:true } && !windows.ContainsKey(role))
                PaintPlan(hour.View(hourPlay,symbols).InitialWindows);
            Open(role);
        });

        void Open(string role)
        {
            if (windows.TryGetValue(role, out var existing))
            {
                gtk_window_present(existing.Handle);
                return;
            }
            var spec = JevPlayback.Select(specs, role);
            bool streamChart = changingChart && role == "explorer";
            var streamDetail = changingAdvisory && role == "detail" ? spec.StreamDetail ??
                throw new InvalidOperationException("Missing the current Detail projection.") : null;
            nint window = gtk_window_new(0); // GTK_WINDOW_TOPLEVEL, not transient or user-positioned.
            if (window == 0) throw new InvalidOperationException("GTK failed to create the requested top-level.");
            if (!paletteChecked)
            {
                paletteChecked = true;
                if (dark)
                {
                    bool? observedDark = GtkQuotePalette.EffectiveDark(window);
                    omarchyTheme = GtkDarkAppearance.UseStagedColors(omarchyTheme, observedDark);
                    Console.Error.WriteLine(GtkDarkAppearance.StyleStatus(observedDark));
                }
                else if (omarchyTheme is { } requested && GtkQuotePalette.EffectiveDark(window) is bool knownDark && requested.Dark != knownDark)
                    omarchyTheme = null;
            }
            nint label = spec.Scrollable ? 0 : gtk_label_new(streamDetail?.Summary ?? spec.Body); // Plain UTF-8 text, not markup.
            if ((spec.RecordedForecast is not null || streamDetail is not null || streamChart || paperTelemetry is not null) && label == 0)
                throw new InvalidOperationException("GTK could not create the forecast explanation or status.");
            var slot = new NativeSlot(window, label, []);
            windows.Add(spec.Role, slot);
            gtk_window_set_title(window, spec.Title);
            gtk_window_set_default_size(window, spec.Width, spec.Height);
            nint box = gtk_box_new(1, streamDetail is null ? 12 : 6);
            if (box == 0) throw new InvalidOperationException("GTK could not create the window layout.");
            gtk_container_set_border_width(box, streamDetail is null ? 14u : 8u);
            gtk_container_add(window, box);

            nint bar = gtk_menu_bar_new();
            nint root = gtk_menu_item_new_with_label("Views");
            nint menu = gtk_menu_new();
            gtk_menu_item_set_submenu(root, menu);
            gtk_menu_shell_append(bar, root);
            foreach (var target in specs)
            {
                // Detail is selected only by an explicit row, never a stale view menu.
                if (strategies is not null && target.Role!="strategies") continue;
                string name = target.MenuLabel ?? (target.Role switch
                {
                    "explorer" => "Explorer", "paper" => "Paper", "detail" => target.Scrollable ? "Order lifecycle" : "Detail",
                    _ => "Live (unavailable)"
                });
                nint item = gtk_menu_item_new_with_label(name);
                gtk_menu_shell_append(menu, item);
#if EGM_SHADOW_ADVISORY_EVIDENCE
                if (shadow is not null)
                    Bind(slot, item, "activate", () =>
                    {
                        if (windows.TryGetValue(spec.Role, out var owner) && ReferenceEquals(owner, slot))
                            OpenFromMenu(target.Role);
                    });
                else
#endif
                    Bind(slot, item, "activate", () => OpenFromMenu(target.Role));
            }
            if (feed is NativeReattachFeed reattach)
            {
                nint reconnect = gtk_menu_item_new_with_label(reattach.ReattachLabel);
                gtk_menu_shell_append(menu, reconnect);
                Bind(slot, reconnect, "activate", () => MenuOperation(() =>
                {
                    reattach.TryReattach(out _);
                    if (latestOnMenu) RefreshFeed(force: true);
                }));
            }
            if (hour is not null || strategies is not null)
            {
                nint controls = gtk_menu_item_new_with_label("Playback"), menuItems = gtk_menu_new();
                if (controls==0 || menuItems==0) throw new InvalidOperationException("GTK could not create playback controls.");
                gtk_menu_item_set_submenu(controls,menuItems);
                gtk_menu_shell_append(bar,controls);
                foreach (string command in new[] {"Pause playback","Resume playback","Restart session"})
                {
                    nint item=gtk_menu_item_new_with_label(command);
                    if(item==0) throw new InvalidOperationException("GTK could not create a playback control.");
                    gtk_menu_shell_append(menuItems,item);
                    Bind(slot,item,"activate",()=>MenuOperation(()=>
                    {
                        if (windows.TryGetValue(role,out var current) && ReferenceEquals(current,slot)) HourControl(command);
                    }));
                }
            }
            if (review)
            {
                nint reviewRoot = gtk_menu_item_new_with_label("Recorded review");
                nint reviewMenu = gtk_menu_new();
                if (reviewRoot == 0 || reviewMenu == 0)
                    throw new InvalidOperationException("GTK could not create the historical review menu.");
                gtk_menu_item_set_submenu(reviewRoot, reviewMenu);
                gtk_menu_shell_append(bar, reviewRoot);
                AddReviewStep("Previous recorded cut", -1);
                AddReviewStep("Next recorded cut", 1);

                void AddReviewStep(string caption, int distance)
                {
                    nint item = gtk_menu_item_new_with_label(caption);
                    if (item == 0) throw new InvalidOperationException("GTK could not create a historical navigation item.");
                    gtk_menu_shell_append(reviewMenu, item);
                    Bind(slot, item, "activate", () => MenuOperation(() =>
                    {
                        if (windows.TryGetValue(role, out var liveSlot) && ReferenceEquals(liveSlot, slot))
                            MoveReview(distance);
                    }));
                }
            }
            gtk_box_pack_start(box, bar, 0, 1, 0);
            if (symbols is not null && role=="explorer")
            {
                AddSymbolControls(slot,box);
                if (hour is { HasFillInspector:true } session) AddFillInspector(slot,box,session);
            }
            if (streamDetail is not null)
            {
                gtk_label_set_xalign(label, 0);
                gtk_label_set_line_wrap(label, 1);
                gtk_box_pack_start(box, label, 0, 1, 0);
                slot.CurrentAdvisories = Enumerable.Range(0, 4).Select(_ => AddCurrentAdvisory(box, omarchyTheme)).ToArray();

                nint scroller = gtk_scrolled_window_new(0, 0);
                nint view = gtk_text_view_new();
                if (scroller == 0 || view == 0) throw new InvalidOperationException("GTK could not create the current Detail viewport.");
                gtk_scrolled_window_set_policy(scroller, 2, 1); // Horizontal never; vertical automatic.
                gtk_scrolled_window_set_propagate_natural_height(scroller, 0);
                gtk_text_view_set_wrap_mode(view, 3); // GTK_WRAP_WORD_CHAR.
                gtk_text_view_set_editable(view, 0);
                gtk_widget_set_can_focus(view, 1);
                gtk_text_view_set_cursor_visible(view, 1); // Keep normal focus, selection and copy without editing.
                nint buffer = gtk_text_view_get_buffer(view);
                if (buffer == 0) throw new InvalidOperationException("GTK could not create the current Detail text buffer.");
                gtk_text_buffer_set_text(buffer, streamDetail.TechnicalBody, -1);
                slot.StreamViewport = new(buffer, streamDetail);
                gtk_container_add(scroller, view);
                gtk_box_pack_start(box, scroller, 1, 1, 0);
            }
            else if (spec.Scrollable)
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
                bool compact = streamChart || spec.Jev is not null || spec.RecordedQuotes is not null ||
                    spec.RecordedForecast is { Rows.Length: > 0 } || spec.RecordedNativeRule is not null;
                gtk_box_pack_start(box, label, compact ? 0 : 1, 1, 0);
                if (spec.RecordedForecast is { } forecast)
                    foreach (var row in forecast.Rows) AddRecordedBar(box, row.Label, row.BarText, row.BarFraction, omarchyTheme);
                if (spec.RecordedNativeRule is { } rule)
                {
                    string detail = rule.Heading + "\n" + rule.Disposition + ": " + rule.Explanation;
                    if (rule.Percent is int percent)
                        AddRecordedBar(box, detail, FormattableString.Invariant($"{percent}%"), percent / 100.0, omarchyTheme);
                    else
                    {
                        nint caption = gtk_label_new(detail);
                        if (caption == 0) throw new InvalidOperationException("GTK could not create the hard-rule explanation.");
                        gtk_label_set_xalign(caption, 0);
                        gtk_label_set_line_wrap(caption, 1);
                        gtk_box_pack_start(box, caption, 0, 1, 0);
                    }
                }
                if (spec.Jev is { } data)
                {
                    slot.Jev = new(
                        AddJevGroup(box, data.OptionHeading, data.OptionWeights, omarchyTheme),
                        AddJevGroup(box, data.RuleHeading, data.DemoHardRules, omarchyTheme));
                    if (data.RecordedPaperRule is { } historicalRule)
                    {
                        // This receipt is immutable across Jev ticks. Build its independent group only when opening.
                        nint scroller = gtk_scrolled_window_new(0, 0);
                        nint historicalBox = gtk_box_new(1, 8);
                        if (scroller == 0 || historicalBox == 0)
                            throw new InvalidOperationException("GTK could not create the historical rule pane.");
                        gtk_scrolled_window_set_policy(scroller, 2, 1);
                        gtk_container_add(scroller, historicalBox);
                        gtk_box_pack_start(box, scroller, 1, 1, 0);
                        var section = AddJevGroup(historicalBox, historicalRule.Heading, historicalRule.Rows, omarchyTheme, historicalRule.Context);
                        PaintRows(section.Rows, historicalRule.Rows);
                    }
                    RenderJev(slot, spec);
                }
            }
            if (strategies is not null && role=="strategies")
            {
                if(notices is not null) AddNoticeMenu(slot,box);
                AddStrategyRows(slot,box);
            }
            if (streamChart || spec.RecordedQuotes is not null)
            {
                nint area = GtkRecordedQuotes.Create();
                if (area == 0) throw new InvalidOperationException("GTK could not create the recorded quote chart.");
                if (streamChart) slot.StreamChart = new(area, spec.RecordedQuotes);
                GtkRecordedQuotes.Draw draw = (widget, cairo, _) =>
                {
                    try
                    {
                        if (streamChart)
                        {
                            if (renderFailed) return 0;
                            GtkRecordedQuotes.RequireHealthyContext(cairo);
                            if (!review && hour is null)
                                RefreshFeed(force: false); // A live queued draw can precede the next periodic tick.
                        }
                        var plot = streamChart ? slot.StreamChart!.Plot : spec.RecordedQuotes;
                        if (plot is not null && !renderFailed)
                            GtkRecordedQuotes.Render(widget, cairo, plot, omarchyTheme, clearIfTooSmall: streamChart);
                        else if (streamChart) GtkRecordedQuotes.Clear(widget, cairo, omarchyTheme);
                        if (streamChart) GtkRecordedQuotes.RequireHealthyContext(cairo);
                    }
                    catch (Exception)
                    {
                        if (streamChart) FailProjection();
                        else
                        {
                            renderFailed = true;
                            if (gtk_main_level() != 0) gtk_main_quit();
                        }
                    }
                    finally { GC.KeepAlive(slot); }
                    return 0;
                };
                slot.Draw = draw; // Hold the exact Cdecl delegate for the life of this chart window.
                if (g_signal_connect_draw(area, "draw", draw, 0, 0, 0) == 0)
                    throw new InvalidOperationException("GTK could not bind the recorded quote draw callback.");
                gtk_box_pack_start(box, area, 1, 1, 0);
            }
            Bind(slot, window, "destroy", () =>
            {
                slot.FillInspectorRequest=null;
                if (windows.TryGetValue(spec.Role, out var current) && current.Handle == window &&
                    (slot.FillInspectorButton==0 || ReferenceEquals(current,slot))
#if EGM_SHADOW_ADVISORY_EVIDENCE
                    && (shadow is null || ReferenceEquals(current, slot))
#endif
                    )
                {
                    windows.Remove(spec.Role);
                    if (strategies is not null && strategyPlay is not null && spec.Role=="detail")
                    {
                        picked=null;
                        specs=strategies.Windows(strategyPlay.Index,strategyPlay.Status,null);
                    }
                }
                if (windows.Count == 0 && gtk_main_level() != 0)
                {
                    feed?.Stop();
                    gtk_main_quit();
                }
            });
            gtk_widget_show_all(window);
            if (slot.Explorer is { } browser) PaintSymbolControls(browser);
            PaintFillInspector(slot,spec.FillInspection);
            if (slot.StrategyRows is { } rowsForStrategy) PaintStrategyRows(rowsForStrategy);
            if (slot.NoticeMenu is { } popup) PaintNotices(popup);
            if (slot.CurrentAdvisories is { } currentRows) PaintCurrentAdvisories(currentRows, spec
#if EGM_SHADOW_ADVISORY_EVIDENCE
                , shadowView
#endif
                );
            if (spec.Jev is not null) RenderJev(slot, spec);
        }
    }

    private static void SetStrategyStatus(nint widget,string value,string tone)
    {
        if(tone=="veto" || GtkQuotePalette.EffectiveDark(widget) is not bool dark)
        {
            gtk_label_set_text(widget,value);return;
        }
        var background=GtkQuotePalette.Read(widget,null).Background;
        var color=(tone,dark) switch
        {
            ("fault",true)=>new GtkQuoteColor(1,.57,.55),
            ("fault",false)=>new GtkQuoteColor(.64,.13,.11),
            ("normal",true)=>new GtkQuoteColor(.49,.90,.63),
            _=>new GtkQuoteColor(.08,.37,.17)
        };
        if(color.Contrast(background)<4.5)
        {
            gtk_label_set_text(widget,value);return;
        }
        static string Hex(double c)=>((int)Math.Round(c*255)).ToString("X2",System.Globalization.CultureInfo.InvariantCulture);
        gtk_label_set_markup(widget,$"<span foreground=\"#{Hex(color.Red)}{Hex(color.Green)}{Hex(color.Blue)}\">"+
            System.Security.SecurityElement.Escape(value)+"</span>");
    }

    private static CurrentAdvisoryWidget AddCurrentAdvisory(nint box, OmarchyPalette? theme)
    {
        nint line = gtk_box_new(0, 6);
        nint label = gtk_label_new("");
        nint bar = gtk_progress_bar_new();
        if (line == 0 || label == 0 || bar == 0) throw new InvalidOperationException("Could not create the current advisory row.");
        theme?.StyleProgress(bar);
        gtk_label_set_xalign(label, 0);
        gtk_label_set_line_wrap(label, 1);
        gtk_widget_set_no_show_all(line, 1);
        gtk_widget_set_no_show_all(label, 1);
        gtk_widget_set_no_show_all(bar, 1);
        gtk_box_pack_start(line, label, 0, 1, 0);
        gtk_box_pack_start(line, bar, 1, 1, 0);
        gtk_box_pack_start(box, line, 0, 1, 0);
        return new(line, label, bar);
    }

    private static void PaintCurrentAdvisories(CurrentAdvisoryWidget[] rows, NativeWindow? spec
#if EGM_SHADOW_ADVISORY_EVIDENCE
        , ShadowView? privateView = null
#endif
        )
    {
        var weights = spec?.RecordedForecast?.Rows;
#if EGM_SHADOW_ADVISORY_EVIDENCE
        if (privateView is not null) weights = privateView.Rows.ToArray();
#endif
        if (rows.Length != 4 || weights is not (null or { Length: 0 or 3 }))
            throw new InvalidOperationException("Invalid current advisory widget projection.");
        for (int i = 0; i < 3; i++)
        {
            if (weights is { Length: 3 })
            {
                var weight = weights[i];
                Paint(rows[i], weight.Label, weight.BarText, weight.BarFraction);
            }
            else Paint(rows[i], "", "", null);
        }
        if (spec?.RecordedNativeRule is { Percent: int percent } rule)
            Paint(rows[3], "Unit cap · " + rule.Disposition,
                FormattableString.Invariant($"{percent}%"), percent / 100.0);
        else Paint(rows[3], "", "", null);

        static void Paint(CurrentAdvisoryWidget row, string label, string text, double? fraction)
        {
            // Hide before rewrites so no hidden row can transiently retain old evidence.
            gtk_widget_hide(row.Container);
            gtk_widget_hide(row.Caption);
            gtk_widget_hide(row.Bar);
            gtk_label_set_text(row.Caption, label);
            gtk_progress_bar_set_fraction(row.Bar, fraction ?? 0);
            gtk_progress_bar_set_text(row.Bar, text);
            gtk_progress_bar_set_show_text(row.Bar, fraction is null ? 0 : 1);
            if (fraction is not null)
            {
                gtk_widget_show(row.Caption);
                gtk_widget_show(row.Bar);
                gtk_widget_show(row.Container);
            }
        }
    }

    private static void AddRecordedBar(nint box, string label, string text, double fraction, OmarchyPalette? theme)
    {
        nint caption = gtk_label_new(label);
        nint bar = gtk_progress_bar_new();
        if (caption == 0 || bar == 0) throw new InvalidOperationException("GTK could not create a recorded percentage row.");
        theme?.StyleProgress(bar);
        gtk_label_set_xalign(caption, 0);
        gtk_box_pack_start(box, caption, 0, 1, 0);
        gtk_progress_bar_set_fraction(bar, fraction);
        gtk_progress_bar_set_text(bar, text);
        gtk_progress_bar_set_show_text(bar, 1);
        gtk_box_pack_start(box, bar, 0, 1, 0);
    }

    private static JevGroup AddJevGroup(nint box, string heading, JevRow[] rows, OmarchyPalette? theme, string? context = null)
    {
        nint section = gtk_label_new(heading);
        if (section == 0) throw new InvalidOperationException("GTK could not create a Jev section.");
        gtk_label_set_xalign(section, 0);
        gtk_box_pack_start(box, section, 0, 1, 0);
        if (context is not null)
        {
            nint label = gtk_label_new(context);
            if (label == 0) throw new InvalidOperationException("GTK could not create a Jev section description.");
            gtk_label_set_xalign(label, 0);
            gtk_label_set_line_wrap(label, 1);
            gtk_box_pack_start(box, label, 0, 1, 0);
        }
        return new(section, rows.Select(row =>
        {
            nint text = gtk_label_new("");
            nint bar = gtk_progress_bar_new();
            if (text == 0 || bar == 0) throw new InvalidOperationException("GTK could not create a Jev row.");
            theme?.StyleProgress(bar);
            gtk_label_set_xalign(text, 0);
            gtk_label_set_line_wrap(text, 1);
            gtk_widget_set_no_show_all(bar, 1);
            gtk_box_pack_start(box, text, 0, 1, 0);
            gtk_box_pack_start(box, bar, 0, 1, 0);
            return new JevWidget(row.Id, text, bar);
        }).ToArray());
    }

    private static void RenderJev(NativeSlot slot, NativeWindow spec)
    {
        if (slot.Jev is not { } widgets || spec.Jev is not { } data)
            throw new InvalidOperationException("Missing a stable Jev widget plan.");
        gtk_label_set_text(slot.Label, spec.Body);
        gtk_label_set_text(widgets.Options.Heading, data.OptionHeading);
        gtk_label_set_text(widgets.Rules.Heading, data.RuleHeading);
        PaintRows(widgets.Options.Rows, data.OptionWeights);
        PaintRows(widgets.Rules.Rows, data.DemoHardRules);
    }

    private static void PaintRows(JevWidget[] widgets, JevRow[] rows)
    {
        if (widgets.Length != rows.Length) throw new InvalidOperationException("Unexpected Jev row count.");
        foreach (var (widget, row) in widgets.Zip(rows))
        {
            if (widget.Id != row.Id) throw new InvalidOperationException("Unexpected Jev row identity.");
            gtk_label_set_text(widget.Label, row.Text);
            gtk_progress_bar_set_fraction(widget.Bar, row.BarFraction ?? 0);
            gtk_progress_bar_set_text(widget.Bar, row.BarText);
            gtk_progress_bar_set_show_text(widget.Bar, row.BarVisible ? 1 : 0);
            if (!row.BarVisible) gtk_widget_hide(widget.Bar);
            else gtk_widget_show(widget.Bar);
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

    private sealed record CurrentAdvisoryWidget(nint Container, nint Caption, nint Bar);
    private sealed class CurrentStreamViewport(nint buffer, CurrentStreamDetail initial)
    {
        internal nint Buffer { get; } = buffer;
        internal string Summary { get; set; } = initial.Summary;
        internal string Body { get; set; } = initial.TechnicalBody;
    }
    private sealed record JevWidget(string Id, nint Label, nint Bar);
    private sealed record JevGroup(nint Heading, JevWidget[] Rows);
    private sealed record JevWidgets(JevGroup Options, JevGroup Rules);
    private sealed class StreamQuoteChart(nint area, RecordedQuotePlot? initial)
    {
        internal nint Area { get; } = area;
        internal RecordedQuotePlot? Plot { get; set; } = initial;
    }
    private sealed record NativeSlot(nint Handle, nint Label, List<Signal> Callbacks)
    {
        internal JevWidgets? Jev { get; set; }
        internal CurrentAdvisoryWidget[]? CurrentAdvisories { get; set; }
        internal CurrentStreamViewport? StreamViewport { get; set; }
        internal GtkRecordedQuotes.Draw? Draw { get; set; }
        internal StreamQuoteChart? StreamChart { get; set; }
        internal SymbolControls? Explorer { get; set; }
        internal nint FillInspectorButton { get; set; }
        internal PaperHourMode.FillInspectionRequest? FillInspectorRequest { get; set; }
        internal StrategyWidgets[]? StrategyRows { get; set; }
        internal NoticeWidgets? NoticeMenu { get;set; }
    }
    private sealed record SymbolControls(nint Filter,nint Favorite,nint Status,nint Recent,nint RecentLabel,
        (SymbolExplorer.Entry Entry,nint Widget)[] Rows);
    private sealed record StrategyWidgets(string Key,nint Button,nint Status,nint Facts,nint[] Nodes);
    private sealed record NoticeWidgets(nint Button,nint Header,(string Key,nint Widget)[] Rows)
    {
        internal StrategyNotifications.Display? Snapshot { get;set; }
    }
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
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_label_set_markup(nint label,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string markup);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_label_set_xalign(nint label, float align);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_label_set_line_wrap(nint label, int wrap);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_label_set_selectable(nint label, int selectable);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_scrolled_window_new(nint horizontal, nint vertical);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_scrolled_window_set_policy(nint window, int horizontal, int vertical);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_scrolled_window_set_propagate_natural_height(nint window, int propagate);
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
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_widget_queue_draw(nint widget);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_widget_show_all(nint widget);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_widget_set_can_focus(nint widget, int focus);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_widget_set_no_show_all(nint widget, int value);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_widget_show(nint widget);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_widget_hide(nint widget);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_entry_new();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_entry_get_text(nint entry);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_entry_set_max_length(nint entry,int length);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_entry_set_text(nint entry,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string text);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_entry_set_placeholder_text(nint entry,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string text);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_button_new_with_label(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string text);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_button_set_label(nint button,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string text);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_popover_new(nint relativeTo);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_popover_set_modal(nint popup,int modal);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_popover_popup(nint popup);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_popover_popdown(nint popup);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_widget_grab_focus(nint widget);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern nint gtk_progress_bar_new();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_progress_bar_set_fraction(nint bar, double value);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_progress_bar_set_text(nint bar,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string text);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_progress_bar_set_show_text(nint bar, int show);
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_main();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern uint gtk_main_level();
    [DllImport(Gtk, CallingConvention = CallingConvention.Cdecl)] private static extern void gtk_main_quit();
    [DllImport(Gdk, CallingConvention = CallingConvention.Cdecl)] private static extern void gdk_set_allowed_backends(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string backends);
    [DllImport(GObject, CallingConvention = CallingConvention.Cdecl)] private static extern nuint g_signal_connect_data(
        nint instance, [MarshalAs(UnmanagedType.LPUTF8Str)] string signal, Signal handler, nint data, nint destroy, uint flags);
    [DllImport(GObject, CallingConvention = CallingConvention.Cdecl, EntryPoint = "g_signal_connect_data")]
    private static extern nuint g_signal_connect_draw(nint instance,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string signal, GtkRecordedQuotes.Draw handler, nint data, nint destroy, int flags);
    [DllImport(GLib, CallingConvention = CallingConvention.Cdecl)] private static extern uint g_timeout_add(uint interval, Timer callback, nint data);
    [DllImport(GLib, CallingConvention = CallingConvention.Cdecl)] private static extern int g_source_remove(uint id);
}
