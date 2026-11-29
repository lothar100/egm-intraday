/* Extend the existing offline GTK double only in this separate build. */
#define EGM_DEMO_ABI
#define gtk_window_set_title base_title
#define gtk_menu_item_new_with_label base_menu_item
#define g_signal_connect_data base_connect
#define gtk_main base_main
#include "fake_recorded_forecast_gtk.c"
#undef gtk_window_set_title
#undef gtk_menu_item_new_with_label
#undef g_signal_connect_data
#undef gtk_main

static void *advisory_window, *rules_window, *current_window, *advisory_item;
static signal_cb open_advisory;

void gtk_window_set_title(void *window, const char *title)
{
    base_title(window, title);
    current_window = window;
    if (!strcmp(title, "EGM | Advisory required | OFFLINE")) advisory_window = window;
    if (!strcmp(title, "EGM | Rules only | OFFLINE")) rules_window = window;
}

void *gtk_menu_item_new_with_label(const char *label)
{
    void *item = base_menu_item(label);
    if (current_window == rules_window && !strcmp(label, "Advisory required")) advisory_item = item;
    return item;
}

unsigned long g_signal_connect_data(void *instance, const char *name, signal_cb callback, void *data,
                                   closure_cb notify, int flags)
{
    if (instance == advisory_item && !strcmp(name, "activate")) open_advisory = callback;
    return base_connect(instance, name, callback, data, notify, flags);
}

static void destroy_paired(void *window)
{
    for (size_t i = 0; i < destroy_count; ++i)
        if (destroys[i].widget == window && destroys[i].callback) {
            signal_cb method = destroys[i].callback;
            destroys[i].callback = NULL;
            method(window, NULL);
            return;
        }
    puts("MISSING DESTROY");
}

void gtk_main(void)
{
    puts("paired-main");
    main_level = 1;
    if (!advisory_window || !rules_window || advisory_window == rules_window || !open_advisory) {
        puts("MISSING PAIR");
        return;
    }
    const char *report = getenv("EGM_ORDERED_REPLACE_DESTINATION");
    const char *replacement = getenv("EGM_ORDERED_REPLACE_SOURCE");
    if (report || replacement) {
        if (!report || !replacement || rename(replacement, report) != 0) {
            puts("REPLACEMENT FAILED");
            return;
        }
        puts("report-replaced");
    }
    void *original = advisory_window;
    puts("present-existing-advisory");
    open_advisory(advisory_item, NULL);
    puts("close-original-advisory");
    destroy_paired(original);
    if (!main_level) puts("QUIT TOO SOON");
    puts("reopen-advisory-from-rules");
    open_advisory(advisory_item, NULL);
    if (advisory_window == original) puts("DID NOT REOPEN");
    puts("close-rules");
    destroy_paired(rules_window);
    if (!main_level) puts("QUIT TOO SOON");
    puts("close-last-advisory");
    destroy_paired(advisory_window);
    printf("paired-main-return:%u\n", main_level);
}
