/* Minimal same-run playback ABI test double. It observes actual managed callbacks, not a display. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef void (*signal_cb)(void *, void *);
typedef int (*timer_cb)(void *);
typedef void (*closure_cb)(void *, void *);
enum { W_WINDOW, W_OTHER, W_LABEL, W_BAR };
struct widget {
    int omitted, visible, show_text, wrapped, selectable, markup;
    unsigned writes;
    double fraction;
    char text[1800];
};
static struct widget widgets[40];
static uintptr_t count;
static void *label[6], *bar[4], *win, *blocker;
static size_t label_count, bar_count;
static signal_cb close_fn, click_fn;
static timer_cb tick_fn;
static unsigned int main_level, timer_installs, removals;

static struct widget *item(void *id)
{
    uintptr_t n = (uintptr_t)id;
    if (!n || n > count) abort();
    return &widgets[n];
}
static void *make(int role)
{
    if (++count >= sizeof widgets / sizeof *widgets) abort();
    void *id = (void *)count;
    if (role == W_LABEL) {
        if (label_count >= sizeof label / sizeof *label) abort();
        label[label_count++] = id;
    } else if (role == W_BAR) {
        if (bar_count >= sizeof bar / sizeof *bar) abort();
        bar[bar_count++] = id;
    }
    return id;
}
static void overwrite(void *id, const char *txt)
{
    struct widget *p = item(id);
    if (strlen(txt) >= sizeof p->text) abort();
    strcpy(p->text, txt);
    ++p->writes;
}
void gdk_set_allowed_backends(const char *s) { printf("backend:%s\n", s); }
int gtk_init_check(void *argc, void *argv) { (void)argc; (void)argv; puts("init"); return 1; }
void *gtk_window_new(int type) { (void)type; puts("window"); return win = make(W_WINDOW); }
void gtk_window_set_title(void *w, const char *s) { (void)w; printf("title:%s\n", s); }
void gtk_window_set_default_size(void *w, int a, int b) { (void)w; (void)a; (void)b; }
void gtk_window_present(void *w) { (void)w; puts("UNEXPECTED present"); }
#ifndef OMIT_BLOCKING_ORDER_BUTTON
void *gtk_button_new_with_label(const char *txt)
{
    if (blocker || strcmp(txt, "Show blocking order") != 0) abort();
    return blocker = make(W_OTHER);
}
#endif
void *gtk_box_new(int o, int s) { (void)o; (void)s; return make(W_OTHER); }
void gtk_box_pack_start(void *b, void *c, int a, int f, unsigned p)
{ (void)b; (void)c; (void)a; (void)f; (void)p; }
void gtk_container_add(void *b, void *c) { (void)b; (void)c; }
void gtk_container_set_border_width(void *b, unsigned w) { (void)b; (void)w; }
void *gtk_label_new(const char *txt) { void *p = make(W_LABEL); overwrite(p, txt); return p; }
void gtk_label_set_text(void *w, const char *txt) { item(w)->markup = 0; overwrite(w, txt); }
#ifndef OMIT_RULE_MARKUP
void gtk_label_set_markup(void *w, const char *txt)
{
    if (w != label[4]) abort(); /* Only the native rule caption takes markup. */
    item(w)->markup = 1;
    overwrite(w, txt);
}
#endif
void gtk_label_set_xalign(void *w, float a) { (void)w; (void)a; }
void gtk_label_set_line_wrap(void *w, int v) { item(w)->wrapped = v; }
void gtk_label_set_selectable(void *w, int v) { item(w)->selectable = v; }
void *gtk_menu_bar_new(void) { puts("UNEXPECTED menu bar"); return make(W_OTHER); }
void *gtk_menu_new(void) { puts("UNEXPECTED menu"); return make(W_OTHER); }
void *gtk_menu_item_new_with_label(const char *l) { (void)l; puts("UNEXPECTED control"); return make(W_OTHER); }
void gtk_menu_item_set_submenu(void *a, void *b) { (void)a; (void)b; }
void gtk_menu_shell_append(void *a, void *b) { (void)a; (void)b; }
void gtk_widget_show_all(void *w)
{
    (void)w;
    for (uintptr_t i = 1; i <= count; ++i)
        if (!widgets[i].omitted) widgets[i].visible = 1;
    puts("show-all");
}
void gtk_widget_set_no_show_all(void *w, int flag) { item(w)->omitted = flag; }
void gtk_widget_show(void *w) { item(w)->visible = 1; }
#ifndef OMIT_PLAYBACK_VISIBILITY
void gtk_widget_hide(void *w) { item(w)->visible = 0; }
#endif
void *gtk_progress_bar_new(void) { return make(W_BAR); }
void gtk_progress_bar_set_fraction(void *w, double f) { item(w)->fraction = f; }
void gtk_progress_bar_set_text(void *w, const char *s) { overwrite(w, s); }
void gtk_progress_bar_set_show_text(void *w, int b) { item(w)->show_text = b; }

unsigned long g_signal_connect_data(void *w, const char *s, signal_cb cb, void *data, closure_cb destroy, int flags)
{
    (void)data; (void)destroy; (void)flags;
    if (w == blocker && !strcmp(s, "clicked") && !click_fn) {
        click_fn = cb;
        return 2;
    }
    if (w != win || strcmp(s, "destroy") != 0 || close_fn) {
        puts("UNEXPECTED signal");
        return 0;
    }
    close_fn = cb;
    puts("bind-destroy");
    return 1;
}
unsigned int gtk_main_level(void) { return main_level; }
void gtk_main_quit(void) { main_level = 0; puts("quit"); }
unsigned int g_timeout_add(unsigned int dt, timer_cb cb, void *d)
{
    (void)d;
    ++timer_installs;
    tick_fn = cb;
    printf("timer-install:%u\n", dt);
    return 23;
}
int g_source_remove(unsigned int id)
{
    ++removals;
    printf("timer-remove:%u\n", id);
    return 1;
}
static void snapshot(unsigned phase)
{
    if (label_count != 6 || bar_count != 4 || !main_level) abort();
    printf("phase:%u\n", phase);
    printf("body<%s>\n", item(label[0])->text);
    struct widget *rule = item(label[4]);
    printf("rule-style:%d:%d:%d\n", rule->markup, rule->wrapped, rule->selectable);
    for (size_t i = 0; i < 4; ++i) {
        struct widget *p = item(bar[i]), *caption = item(label[i + 1]);
        printf("row:%zu:%d:%d:%d:%.9f:<%s><%s>\n", i, caption->visible, p->visible,
               p->show_text, p->fraction, caption->text, p->text);
    }
    puts("phase-end");
}
static void click(unsigned phase, int should_show)
{
    struct widget before[40];
    memcpy(before, widgets, sizeof widgets);
    click_fn(blocker, NULL);
    for (uintptr_t i = 1; i <= count; ++i)
        if ((!should_show || i != (uintptr_t)label[5]) &&
            memcmp(&widgets[i], &before[i], sizeof widgets[i]) != 0) abort();
    if (should_show && !item(label[5])->visible) abort();
    printf("click:%u:%d:<%s>\n", phase, item(blocker)->visible, item(label[5])->text);
}
void gtk_main(void)
{
    main_level = 1;
    puts("main");
    if (!click_fn || !close_fn || !tick_fn || timer_installs != 1) abort();
    snapshot(1);
    if (item(label[5])->visible) abort();
    click(1, 0);
    const char *unlink_report = getenv("EGM_RECORD_PLAYBACK_UNLINK_ARTIFACT");
    if (unlink_report) {
        if (unlink(unlink_report) != 0) abort();
        puts("private-report-removed");
    }
    if (getenv("EGM_RECORD_PLAYBACK_CLOSE_EARLY")) {
        puts("close-before-tick");
        close_fn(win, NULL);
    } else {
        int more = tick_fn(NULL);
        printf("tick:1:%d\n", more);
        if (more != 1) abort();
        snapshot(2);
        click(2, 0);
        more = tick_fn(NULL);
        printf("tick:2:%d\n", more);
        if (more != 0) abort();
        snapshot(3);
        if (item(label[5])->visible) abort();
        click(3, 1);
        click(3, 1);
    }
    unsigned before = item(label[0])->writes;
    int stale = tick_fn(NULL); /* model a spurious late invocation, not GTK's guaranteed schedule */
    printf("stale-tick:%d:%u:%u\n", stale, before, item(label[0])->writes);
    if (main_level) {
        puts("close-after-timer");
        close_fn(win, NULL);
    }
    click(4, 0);
    if (timer_installs != 1) abort();
    printf("main-return:%u:%u\n", main_level, removals);
}
