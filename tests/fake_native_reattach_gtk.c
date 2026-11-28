/* Disposable Linux ABI double. Only real managed callbacks can change test widget state. */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef PACED_STREAM_DEMO
#include <time.h>
#include <unistd.h>
#endif

typedef void (*callback)(void *, void *);
typedef int (*tick_cb)(void *);
typedef void (*closure_cb)(void *, void *);
struct menu { char name[64]; callback activate; void *widget, *context; };
#ifdef STREAM_ADVISORY
struct advisory {
    void *caption, *bar;
    char caption_text[1024], bar_text[128];
    double fraction;
    int caption_visible, bar_visible, caption_no_show_all, bar_no_show_all, show_text;
};
#endif
struct window {
    char title[128], body[4096];
    void *widget, *label, *context;
    callback destroy;
    unsigned writes, presents, menus;
    int open;
    struct menu menu[8];
#ifdef STREAM_ADVISORY
    struct advisory advisory[4];
    unsigned captions, bars;
#endif
};
static struct window windows[16], *building;
static unsigned window_count, level;
static uintptr_t widget_id;
static tick_cb timer;
static void *timer_context;

static void *make(void) { return (void *)++widget_id; }
static void text(char *out, size_t size, const char *in)
{
    if (strlen(in) >= size) abort();
    strcpy(out, in);
}
static struct window *lookup(void *w)
{
    for (unsigned i = 0; i < window_count; i++) if (windows[i].widget == w) return &windows[i];
    abort();
}
#ifndef PACED_STREAM_DEMO
static void hex(const char *str)
{
    for (; *str; str++) printf("%02x", (unsigned char)*str);
}
#endif
void gdk_set_allowed_backends(const char *s) { printf("backend:%s\n", s); }
int gtk_init_check(void *a, void *b) { (void)a; (void)b; puts("init"); return 1; }
void *gtk_window_new(int kind)
{
    (void)kind;
    if (window_count == sizeof windows / sizeof *windows) abort();
    building = &windows[window_count++];
    building->open = 1;
    return building->widget = make();
}
void gtk_window_set_title(void *w, const char *s) { text(lookup(w)->title, sizeof building->title, s); }
void gtk_window_set_default_size(void *w, int a, int b) { (void)w; (void)a; (void)b; }
void gtk_window_present(void *w) { ++lookup(w)->presents; }
void *gtk_box_new(int o, int s) { (void)o; (void)s; return make(); }
void gtk_box_pack_start(void *b, void *c, int a, int f, unsigned p)
{ (void)b; (void)c; (void)a; (void)f; (void)p; }
void gtk_container_add(void *b, void *c) { (void)b; (void)c; }
void gtk_container_set_border_width(void *b, unsigned w) { (void)b; (void)w; }
void *gtk_label_new(const char *s)
{
    if (!building) abort();
#ifdef STREAM_ADVISORY
    if (building->label) {
        if (building->captions >= 4) abort();
        struct advisory *a=&building->advisory[building->captions++];
        text(a->caption_text, sizeof a->caption_text, s);
        return a->caption=make();
    }
#else
    if (building->label) abort();
#endif
    text(building->body, sizeof building->body, s);
    ++building->writes;
    return building->label = make();
}
void gtk_label_set_text(void *w, const char *s)
{
    for (unsigned i = 0; i < window_count; i++) {
        struct window *x = &windows[i];
#ifdef STREAM_ADVISORY
        for (unsigned j=0; j<x->captions; ++j) {
            struct advisory *a=&x->advisory[j];
            if (a->caption != w) continue;
            if (!x->open) abort();
            text(a->caption_text, sizeof a->caption_text, s);
            return;
        }
#endif
        if (x->label != w) continue;
        if (!x->open) abort();
        text(x->body, sizeof x->body, s);
        ++x->writes;
        return;
    }
    abort();
}
void gtk_label_set_xalign(void *w, float x) { (void)w; (void)x; }
void gtk_label_set_line_wrap(void *w, int v) { (void)w; (void)v; }
void gtk_label_set_selectable(void *w, int v) { (void)w; (void)v; }
void *gtk_menu_bar_new(void) { return make(); }
void *gtk_menu_new(void) { return make(); }
void *gtk_menu_item_new_with_label(const char *name)
{
    if (!building || building->menus == sizeof building->menu / sizeof *building->menu) abort();
    struct menu *m = &building->menu[building->menus++];
    text(m->name, sizeof m->name, name);
    return m->widget = make();
}
void gtk_menu_item_set_submenu(void *a, void *b) { (void)a; (void)b; }
void gtk_menu_shell_append(void *a, void *b) { (void)a; (void)b; }
void gtk_widget_show_all(void *w)
{
    struct window *x=lookup(w);
    if (!x->open) abort();
#ifdef STREAM_ADVISORY
    for (unsigned j=0; j<x->bars; ++j) {
        struct advisory *a=&x->advisory[j];
        a->caption_visible=!a->caption_no_show_all;
        a->bar_visible=!a->bar_no_show_all;
    }
#endif
}

#ifdef STREAM_ADVISORY
static struct advisory *optional_row(void *w, int *caption)
{
    for (unsigned i=0; i<window_count; ++i) {
        struct window *x=&windows[i];
        for (unsigned j=0; j<x->bars; ++j) {
            struct advisory *a=&x->advisory[j];
            if (w != a->bar && w != a->caption) continue;
            if (!x->open) abort();
            *caption=(w==a->caption);
            return a;
        }
    }
    abort();
}
#ifndef NO_ADVISORY_PROGRESS
void *gtk_progress_bar_new(void)
{
    if (!building || building->bars>=building->captions || building->bars>=4) abort();
    return building->advisory[building->bars++].bar=make();
}
#endif
void gtk_progress_bar_set_fraction(void *w, double value)
{ int c; struct advisory *a=optional_row(w,&c); if (c) abort(); a->fraction=value; }
void gtk_progress_bar_set_text(void *w, const char *value)
{ int c; struct advisory *a=optional_row(w,&c); if (c) abort(); text(a->bar_text,sizeof a->bar_text,value); }
void gtk_progress_bar_set_show_text(void *w, int value)
{ int c; struct advisory *a=optional_row(w,&c); if (c) abort(); a->show_text=value; }
void gtk_widget_set_no_show_all(void *w, int hide)
{
    int c; struct advisory *a=optional_row(w,&c);
    if (c) a->caption_no_show_all=hide; else a->bar_no_show_all=hide;
}
static void show(void *w, int visible)
{
    int c; struct advisory *a=optional_row(w,&c);
    if (c) a->caption_visible=visible; else a->bar_visible=visible;
}
void gtk_widget_hide(void *w) { show(w,0); }
void gtk_widget_show(void *w) { show(w,1); }
#endif

unsigned long g_signal_connect_data(void *w, const char *name, callback cb, void *data, closure_cb notify, int flags)
{
    (void)notify; (void)flags;
    if (strcmp(name, "destroy") == 0) {
        struct window *x = lookup(w);
        if (x->destroy) abort();
        x->destroy = cb;
        x->context = data;
        return 1;
    }
    if (strcmp(name, "activate") != 0 || !building) abort();
    for (unsigned i = 0; i < building->menus; i++) {
        struct menu *m = &building->menu[i];
        if (m->widget != w) continue;
        if (m->activate) abort();
        m->activate = cb;
        m->context = data;
        return 1;
    }
    abort();
}
unsigned int gtk_main_level(void) { return level; }
void gtk_main_quit(void) { level = 0; puts("quit"); }
unsigned int g_timeout_add(unsigned int dt, tick_cb callback_, void *data)
{
    if (timer) abort();
    timer = callback_; timer_context = data;
    printf("timer-install:%u\n", dt);
    return 23;
}
int g_source_remove(unsigned int id)
{
    if (!timer || id != 23) abort();
    timer = NULL;
    printf("timer-remove:%u\n", id);
    fflush(stdout);
    return 1;
}
#ifdef PACED_STREAM_DEMO
static long long milliseconds(void)
{
    struct timespec tick;
    if (clock_gettime(CLOCK_MONOTONIC, &tick) != 0) abort();
    return (long long)tick.tv_sec * 1000 + tick.tv_nsec / 1000000;
}

static void native_destroy(unsigned id)
{
    struct window *x = &windows[id];
    if (!x->open || !x->destroy) abort();
    x->open = 0;
    x->destroy(x->widget, x->context);
}

static void paced_loop(void)
{
    // No extra descriptor to the real launcher: this test-only library observes
    // actual callback/widget state in its own local private trace.
    const char *path = getenv("EGM_PACED_GTK_TEST_TRACE");
    const char *mode = getenv("EGM_PACED_GTK_TEST_MODE");
    FILE *trace = path ? fopen(path, "w") : NULL;
    if (!trace || !mode || !timer || window_count != 4) abort();
    int previous = -2, was_stale = -1;
    unsigned detail = 2;
    long long start = milliseconds();
    fprintf(trace, "ready:%ld\n", (long)getpid());
    for (unsigned i = 0; i < 4; ++i)
        fprintf(trace, "view:%s:%d\n", windows[i].title, windows[i].open);
    fflush(trace);
    while (level && milliseconds() - start < 20000) {
        if (timer(timer_context) != 1) abort();
        struct window *x = &windows[detail];
        if (!x->open || x->bars != 4) abort();
        int rev = -1;
        const char *revision = strstr(x->body, "Revision: ");
        if (revision) (void)sscanf(revision, "Revision: %d", &rev);
        int stale = strstr(x->body, "Local input ended: endOfStream") != NULL;
        if (rev != previous || stale != was_stale) {
            fprintf(trace, "sample:%d:%d:%lld", rev, stale, milliseconds() - start);
            for (unsigned j = 0; j < 4; ++j) {
                const struct advisory *a = &x->advisory[j];
                if (!a->caption_no_show_all || !a->bar_no_show_all ||
                    a->caption_visible != a->bar_visible || a->bar_visible != a->show_text ||
                    (!a->bar_visible && (a->fraction || *a->caption_text || *a->bar_text))) abort();
                fprintf(trace, ":%s", a->bar_visible ? a->bar_text : "-");
            }
            fprintf(trace, ":%d:%d\n", strstr(x->body, "receipt at or after the deadline") != NULL,
                    strstr(x->body, "Not evaluated") != NULL);
            fflush(trace);
            previous = rev;
            was_stale = stale;
            if (rev == 1 && !strcmp(mode, "normal")) {
                native_destroy(detail);
                if (!level) abort();
                unsigned fired = 0;
                for (unsigned i = 0; i < windows[0].menus; ++i) {
                    struct menu *m = &windows[0].menu[i];
                    if (!strcmp(m->name, "Detail") && m->activate) {
                        m->activate(m->widget, m->context);  /* Reopen. */
                        m->activate(m->widget, m->context);  /* Now present the same window. */
                        ++fired;
                    }
                }
                if (fired != 1 || window_count != 5 || !windows[4].open || windows[4].presents != 1 ||
                    strcmp(windows[4].title, x->title) || !strstr(windows[4].body, "Revision: 1")) abort();
                detail = 4;
                fputs("reopened:detail\n", trace);
                fflush(trace);
            }
            if ((rev >= 0 && !strcmp(mode, "early")) || (stale && !strcmp(mode, "normal"))) {
                for (unsigned i = 0; i < window_count; ++i)
                    if (windows[i].open) native_destroy(i);
            }
        }
        struct timespec pause = { .tv_nsec = 5000000 };
        (void)nanosleep(&pause, NULL);
    }
    if (level) abort();
    fputs("last-window-closed\n", trace);
    fclose(trace);
}
#endif

void gtk_main(void)
{
    level = 1;
    puts("ready");
    fflush(stdout);
#ifdef PACED_STREAM_DEMO
    paced_loop();
#else
    const char *control = getenv("EGM_GTK_ABI_CONTROL_FD");
    if (!control) abort();
    FILE *input = fdopen(atoi(control), "r");
    if (!input) abort();
    char command[128];
    while (level && fgets(command, sizeof command, input)) {
        command[strcspn(command, "\n")] = 0;
        unsigned id;
        int offset = 0;
        if (!strcmp(command, "tick")) {
            if (!timer || timer(timer_context) != 1) abort();
        } else if (!strcmp(command, "dump")) {
            for (unsigned i = 0; i < window_count; i++) {
                struct window *x = &windows[i];
                printf("view:%u:%d:%u:%u:", i, x->open, x->writes, x->presents);
                hex(x->title); putchar(':'); hex(x->body); putchar('\n');
            }
#ifdef STREAM_ADVISORY
        } else if (!strcmp(command, "bars")) {
            for (unsigned i=0; i<window_count; ++i) {
                struct window *x=&windows[i];
                for (unsigned j=0; j<x->bars; ++j) {
                    struct advisory *a=&x->advisory[j];
                    printf("row:%u:%u:%d:%d:%d:%d:%d:%.12g:", i,j,a->caption_visible,a->bar_visible,
                        a->caption_no_show_all,a->bar_no_show_all,a->show_text,a->fraction);
                    hex(a->caption_text); putchar(':'); hex(a->bar_text); putchar('\n');
                }
            }
#endif
        } else if (sscanf(command, "activate %u %n", &id, &offset) == 1 && offset > 0 && id < window_count) {
            struct window *x = &windows[id];
            if (!x->open) abort();
            int fired = 0;
            for (unsigned i = 0; i < x->menus; i++) {
                struct menu *m = &x->menu[i];
                if (!strcmp(m->name, command + offset) && m->activate) {
                    m->activate(m->widget, m->context); fired++;
                }
            }
            if (fired != 1) abort();
        } else if (sscanf(command, "close %u", &id) == 1 && id < window_count) {
            struct window *x = &windows[id];
            if (!x->open || !x->destroy) abort();
            x->open = 0;
            x->destroy(x->widget, x->context);
        } else abort();
        puts("done");
        fflush(stdout);
    }
    fclose(input);
    if (level) abort(); /* Exit only on actual native destroy -> quit. */
#endif
}
