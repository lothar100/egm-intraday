/* Exercise the managed forecast launch/callback path; these are stubs, not GTK or display verification. */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef void (*signal_cb)(void *, void *);
typedef int (*timer_cb)(void *);
typedef void (*closure_cb)(void *, void *);
static uintptr_t next_widget;
static void *activation_widget, *destroy_widget;
static signal_cb activate, destroy;
static unsigned int main_level;

static void *new_widget(void) { return (void *)(++next_widget); }
static unsigned long show_id(void *value) { return (unsigned long)(uintptr_t)value; }

int gtk_init_check(void *argc, void *argv) { (void)argc; (void)argv; puts("init"); return 1; }
void gdk_set_allowed_backends(const char *backends) { printf("backend:%s\n", backends); }
void *gtk_window_new(int type) { (void)type; void *id = new_widget(); printf("window:%lu\n", show_id(id)); return id; }
void gtk_window_set_title(void *window, const char *title) { (void)window; printf("title:%s\n", title); }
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
void *gtk_menu_item_new_with_label(const char *label) { printf("menu:%s\n", label); return new_widget(); }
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
    if (strcmp(name, "activate") == 0) { activate = callback; activation_widget = instance; }
    if (strcmp(name, "destroy") == 0) { destroy = callback; destroy_widget = instance; }
    return 1;
}

void gtk_main(void)
{
    puts("main");
    main_level = 1;
    if (activate) { puts("activate"); activate(activation_widget, NULL); }
    if (destroy) { puts("destroy"); destroy(destroy_widget, NULL); }
    printf("main-return:%u\n", main_level);
}

unsigned int gtk_main_level(void) { return main_level; }
void gtk_main_quit(void) { puts("quit"); main_level = 0; }
unsigned int g_timeout_add(unsigned int interval, timer_cb callback, void *data)
{ (void)interval; (void)callback; (void)data; puts("UNEXPECTED TIMER"); return 1; }
int g_source_remove(unsigned int id) { (void)id; puts("UNEXPECTED TIMER REMOVE"); return 1; }
