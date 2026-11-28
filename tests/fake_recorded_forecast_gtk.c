/* Exercise managed forecast and demo callbacks; these are stubs, not GTK or display verification. */
#ifdef EGM_DEMO_ABI
#define _POSIX_C_SOURCE 200809L
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#endif
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef void (*signal_cb)(void *, void *);
typedef int (*timer_cb)(void *);
typedef void (*closure_cb)(void *, void *);
static uintptr_t next_widget;
#ifdef EGM_DEMO_ABI
struct handler { void *widget; signal_cb callback; };
static struct handler destroys[32];
static size_t destroy_count;
static void *forecast_menu, *forecast_window;
static signal_cb forecast_activate;
static timer_cb timer_callback;
#else
static void *activation_widget, *destroy_widget;
static signal_cb activate, destroy;
#endif
static unsigned int main_level;
#ifdef EGM_DEMO_ABI
void gtk_widget_show(void *widget) { printf("widget-show:%lu\n", (unsigned long)(uintptr_t)widget); }
void gtk_widget_hide(void *widget) { printf("widget-hide:%lu\n", (unsigned long)(uintptr_t)widget); }
void gtk_widget_set_no_show_all(void *widget, int state) { (void)widget; (void)state; }
void *gtk_scrolled_window_new(void *h, void *v) { (void)h; (void)v; return (void *)(++next_widget); }
void gtk_scrolled_window_set_policy(void *window, int h, int v) { (void)window; (void)h; (void)v; }
void *gtk_text_view_new(void) { return (void *)(++next_widget); }
void gtk_text_view_set_editable(void *view, int edit) { (void)view; printf("text-editable:%d\n", edit); }
void gtk_text_view_set_cursor_visible(void *view, int visible) { (void)view; printf("text-cursor:%d\n", visible); }
void gtk_text_view_set_wrap_mode(void *view, int mode) { (void)view; (void)mode; }
void *gtk_text_view_get_buffer(void *view) { return view; }
void gtk_text_buffer_set_text(void *buffer, const char *text, int length)
{ (void)buffer; printf("text-buffer:%d<%s>\n", length, text); }
#endif


static void *new_widget(void) { return (void *)(++next_widget); }
static unsigned long show_id(void *value) { return (unsigned long)(uintptr_t)value; }

int gtk_init_check(void *argc, void *argv) { (void)argc; (void)argv; puts("init"); return 1; }
void gdk_set_allowed_backends(const char *backends) { printf("backend:%s\n", backends); }
void *gtk_window_new(int type) { (void)type; void *id = new_widget(); printf("window:%lu\n", show_id(id)); return id; }
void gtk_window_set_title(void *window, const char *title)
{
#ifdef EGM_DEMO_ABI
    if (strcmp(title, "Recorded Forecast (synthetic)") == 0) forecast_window = window;
#endif
    (void)window;
    printf("title:%s\n", title);
}
void gtk_window_set_default_size(void *window, int w, int h) { (void)window; (void)w; (void)h; }
void gtk_window_present(void *window) { printf("present:%lu\n", show_id(window)); }
void *gtk_box_new(int orientation, int spacing) { (void)orientation; (void)spacing; return new_widget(); }
void gtk_box_pack_start(void *box, void *child, int expand, int fill, unsigned int padding)
{ (void)box; (void)child; (void)expand; (void)fill; (void)padding; }
void gtk_container_add(void *to, void *child) { (void)to; (void)child; }
void gtk_container_set_border_width(void *to, unsigned int w) { (void)to; (void)w; }
void *gtk_label_new(const char *text) { printf("label<%s>\n", text); return new_widget(); }
void gtk_label_set_text(void *label, const char *text) { (void)label; printf("set-label:%s\n", text); }
void gtk_label_set_xalign(void *label, float align) { (void)label; (void)align; }
void gtk_label_set_line_wrap(void *label, int wrap) { (void)label; (void)wrap; }
void gtk_label_set_selectable(void *label, int selectable) { (void)label; (void)selectable; }
void *gtk_menu_bar_new(void) { return new_widget(); }
void *gtk_menu_new(void) { return new_widget(); }
void *gtk_menu_item_new_with_label(const char *label)
{
    printf("menu:%s\n", label);
    void *id = new_widget();
#ifdef EGM_DEMO_ABI
    if (!forecast_menu && strcmp(label, "Recorded forecast") == 0) forecast_menu = id;
#endif
    return id;
}
void gtk_menu_item_set_submenu(void *item, void *menu) { (void)item; (void)menu; }
void gtk_menu_shell_append(void *shell, void *item) { (void)shell; (void)item; }
void gtk_widget_show_all(void *window) { printf("show:%lu\n", show_id(window)); }

#ifndef OMIT_PROGRESS_ABI
void *gtk_progress_bar_new(void) { void *id = new_widget(); printf("bar:%lu\n", show_id(id)); return id; }
void gtk_progress_bar_set_fraction(void *bar, double fraction)
{ printf("fraction:%lu:%.9f\n", show_id(bar), fraction); }
void gtk_progress_bar_set_text(void *bar, const char *text) { printf("text:%lu:%s\n", show_id(bar), text); }
void gtk_progress_bar_set_show_text(void *bar, int show) { printf("show-text:%lu:%d\n", show_id(bar), show); }
#endif

unsigned long g_signal_connect_data(void *instance, const char *name, signal_cb callback, void *data,
    closure_cb notify, int flags)
{
    (void)data;
    (void)notify;
    (void)flags;
    printf("bind:%s\n", name);
#ifdef EGM_DEMO_ABI
    if (instance == forecast_menu && strcmp(name, "activate") == 0) forecast_activate = callback;
    if (strcmp(name, "destroy") == 0) {
        if (destroy_count == sizeof destroys / sizeof *destroys) return 0;
        destroys[destroy_count++] = (struct handler){instance, callback};
    }
#else
    if (strcmp(name, "activate") == 0) { activate = callback; activation_widget = instance; }
    if (strcmp(name, "destroy") == 0) { destroy = callback; destroy_widget = instance; }
#endif
    return 1;
}

void gtk_main(void)
{
    puts("main");
    main_level = 1;
#ifdef EGM_DEMO_ABI
    const char *hold = getenv("EGM_DEMO_HOLD_FILE");
    if (hold) {
        FILE *ready = fopen(hold, "w");
        if (ready) { fprintf(ready, "%ld\n", (long)getpid()); fclose(ready); }
        for (;;) pause();
    }
    if (forecast_activate && forecast_window) {
        puts("activate-existing-forecast");
        forecast_activate(forecast_menu, NULL);
        for (size_t i = 0; i < destroy_count; ++i) {
            if (destroys[i].widget == forecast_window) {
                puts("destroy-forecast");
                destroys[i].callback(destroys[i].widget, NULL);
                destroys[i].callback = NULL;
                break;
            }
        }
        puts("activate-reopen-forecast");
        forecast_activate(forecast_menu, NULL);
    }
    if (timer_callback) {
        struct timespec delay = {0, 850000000};
        nanosleep(&delay, NULL);
        puts("tick");
        timer_callback(NULL);
    }
    for (size_t i = 0; i < destroy_count; ++i)
        if (destroys[i].callback) destroys[i].callback(destroys[i].widget, NULL);
#else
    if (activate) { puts("activate"); activate(activation_widget, NULL); }
    if (destroy) { puts("destroy"); destroy(destroy_widget, NULL); }
#endif
    printf("main-return:%u\n", main_level);
}

unsigned int gtk_main_level(void) { return main_level; }
void gtk_main_quit(void) { puts("quit"); main_level = 0; }
unsigned int g_timeout_add(unsigned int interval, timer_cb callback, void *data)
{
    (void)data;
#ifdef EGM_DEMO_ABI
    printf("timer-install:%u\n", interval);
    timer_callback = callback;
#else
    (void)interval;
    (void)callback;
    puts("UNEXPECTED TIMER");
#endif
    return 1;
}

int g_source_remove(unsigned int id)
{
#ifdef EGM_DEMO_ABI
    printf("timer-remove:%u\n", id);
#else
    (void)id;
    puts("UNEXPECTED TIMER REMOVE");
#endif
    return 1;
}
