/* The actual managed static window uses the existing native GTK test ABI. */
#define EGM_DEMO_ABI
#define gtk_menu_item_new_with_label base_menu_item
#define g_signal_connect_data base_connect
#define gtk_main base_main
#include "fake_recorded_forecast_gtk.c"
#undef gtk_menu_item_new_with_label
#undef g_signal_connect_data
#undef gtk_main

static void *watchlist_menu;
static signal_cb watchlist_activate;

void *gtk_menu_item_new_with_label(const char *label)
{
    void *item = base_menu_item(label);
    if (!strcmp(label, "Watchlist")) watchlist_menu = item;
    return item;
}

unsigned long g_signal_connect_data(void *instance, const char *name, signal_cb callback, void *data,
                                   closure_cb notify, int flags)
{
    if (instance == watchlist_menu && !strcmp(name, "activate")) watchlist_activate = callback;
    return base_connect(instance, name, callback, data, notify, flags);
}

void gtk_main(void)
{
    puts("watchlist-main");
    main_level = 1;
    if (!watchlist_activate || !watchlist_menu || destroy_count != 1 || timer_callback) {
        puts("WRONG WINDOW OR TIMER");
        return;
    }
    const char *dest = getenv("EGM_WATCHLIST_TEST_REPLACE_PATH");
    const char *source = getenv("EGM_WATCHLIST_TEST_REPLACE_WITH");
    if (dest || source) {
        if (!dest || !source || rename(source, dest)) {
            puts("FAILED REPLACEMENT");
            return;
        }
        puts("receipt-replaced-after-show");
    }
    puts("present-existing-watchlist");
    watchlist_activate(watchlist_menu, NULL);
    destroys[0].callback(destroys[0].widget, NULL);
    printf("watchlist-main-return:%u\n", main_level);
}
