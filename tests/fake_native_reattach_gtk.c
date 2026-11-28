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
struct packed { void *child; int expand, fill; unsigned padding; };
struct box { void *id; int orientation, spacing; struct packed child[8]; unsigned count; };
struct advisory {
    struct box line;
    void *caption, *bar;
    char caption_text[1024], bar_text[128];
    double fraction;
    int line_visible, caption_visible, bar_visible;
    int line_no_show_all, caption_no_show_all, bar_no_show_all, show_text;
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
    struct box layout;
    char summary[4096];
    void *menu_bar, *scroller, *view, *buffer, *viewport_child;
    unsigned captions, bars, lines, buffer_writes;
    int hpolicy, vpolicy, propagate_set, propagate, wrap, editable_set, editable, focus, caret;
    void *window_child;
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
void *gtk_box_new(int o, int s)
{
#ifdef STREAM_ADVISORY
    if (!building) abort();
    struct box *box;
    if (!building->layout.id) box = &building->layout;
    else {
        if (building->lines >= 4) abort();
        box = &building->advisory[building->lines++].line;
    }
    box->orientation = o;
    box->spacing = s;
    return box->id = make();
#else
    (void)o; (void)s; return make();
#endif
}
void gtk_box_pack_start(void *b, void *c, int a, int f, unsigned p)
{
#ifdef STREAM_ADVISORY
    struct box *box = &building->layout;
    if (box->id != b) {
        box = NULL;
        for (unsigned i=0; i<building->lines; ++i)
            if (building->advisory[i].line.id == b) box = &building->advisory[i].line;
    }
    if (!box || box->count >= sizeof box->child / sizeof *box->child) abort();
    box->child[box->count++] = (struct packed){ c, a, f, p };
#else
    (void)b; (void)c; (void)a; (void)f; (void)p;
#endif
}
void gtk_container_add(void *b, void *c)
{
#ifdef STREAM_ADVISORY
    if (b == building->widget && !building->window_child) building->window_child = c;
    else if (b == building->scroller && !building->viewport_child) building->viewport_child = c;
    else abort();
#else
    (void)b; (void)c;
#endif
}
#ifdef STREAM_ADVISORY
void *gtk_scrolled_window_new(void *h, void *v)
{
    if (h || v || building->scroller) abort();
    return building->scroller = make();
}
void gtk_scrolled_window_set_policy(void *w, int h, int v)
{
    if (w != building->scroller) abort();
    building->hpolicy = h;
    building->vpolicy = v;
}
#ifndef NO_STREAM_VIEWPORT
void gtk_scrolled_window_set_propagate_natural_height(void *w, int flag)
{
    if (w != building->scroller || building->propagate_set) abort();
    building->propagate_set = 1;
    building->propagate = flag;
}
#endif
void *gtk_text_view_new(void)
{
    if (building->view) abort();
    return building->view = make();
}
void gtk_text_view_set_editable(void *w, int edit)
{
    if (w != building->view || building->editable_set) abort();
    building->editable_set = 1;
    building->editable = edit;
}
void gtk_text_view_set_cursor_visible(void *w, int visible)
{
    if (w != building->view) abort();
    building->caret = visible;
}
void gtk_text_view_set_wrap_mode(void *w, int wrap)
{
    if (w != building->view) abort();
    building->wrap = wrap;
}
void gtk_widget_set_can_focus(void *w, int focus)
{
    if (w != building->view) abort();
    building->focus = focus;
}
void *gtk_text_view_get_buffer(void *w)
{
    if (w != building->view || building->buffer) abort();
    return building->buffer = make();
}
void gtk_text_buffer_set_text(void *b, const char *s, int count)
{
    if (count != -1) abort();
    for (unsigned i=0; i<window_count; ++i) {
        struct window *w = &windows[i];
        if (w->buffer != b) continue;
        if (!w->open || (w->buffer_writes && !strcmp(w->body, s))) abort();
        ++w->buffer_writes;
        ++w->writes;
        text(w->body, sizeof w->body, s);
        return;
    }
    abort();
}
static void verify_stream_layout(const struct window *x)
{
    if (!x->window_child || x->window_child != x->layout.id || x->layout.orientation != 1 ||
        x->layout.count != 7 || x->lines != 4 || x->bars != 4 || x->captions != 4 ||
        x->layout.child[0].child != x->menu_bar || x->layout.child[1].child != x->label ||
        x->layout.child[6].child != x->scroller || x->viewport_child != x->view ||
        !x->view || !x->buffer || !x->buffer_writes || x->hpolicy != 2 || x->vpolicy != 1 ||
        !x->propagate_set || x->propagate || !x->editable_set || x->editable ||
        x->wrap != 3 || !x->focus || !x->caret) abort();
    for (unsigned i = 0; i < 7; ++i) {
        const struct packed *item = &x->layout.child[i];
        if (item->expand != (i==6) || !item->fill || item->padding) abort();
    }
    for (unsigned i = 0; i < 4; ++i) {
        const struct advisory *r = &x->advisory[i];
        if (x->layout.child[i+2].child != r->line.id || r->line.orientation != 0 || r->line.count != 2 ||
            r->line.child[0].child != r->caption || r->line.child[1].child != r->bar ||
            r->line.child[0].expand || !r->line.child[1].expand ||
            !r->line_no_show_all || r->line_visible != r->bar_visible ||
            r->line_visible != r->caption_visible) abort();
    }
    if (strncmp(x->summary, "Offline synthetic paper\n", 24) || strlen(x->summary) > 140 ||
        strstr(x->summary, "Selected run:") || strstr(x->summary, "held ") ||
        !strstr(x->body, "Selected run:")) abort();
}
#endif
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
#ifdef STREAM_ADVISORY
    text(building->summary, sizeof building->summary, s);
#endif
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
#ifdef STREAM_ADVISORY
        text(x->summary, sizeof x->summary, s);
        if (x->buffer) return;
#endif
        text(x->body, sizeof x->body, s);
        ++x->writes;
        return;
    }
    abort();
}
void gtk_label_set_xalign(void *w, float x) { (void)w; (void)x; }
void gtk_label_set_line_wrap(void *w, int v) { (void)w; (void)v; }
void gtk_label_set_selectable(void *w, int v) { (void)w; (void)v; }
void *gtk_menu_bar_new(void)
{
#ifdef STREAM_ADVISORY
    return building->menu_bar = make();
#else
    return make();
#endif
}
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
        a->line_visible=!a->line_no_show_all;
        a->caption_visible=a->line_visible && !a->caption_no_show_all;
        a->bar_visible=a->line_visible && !a->bar_no_show_all;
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
            if (w != a->bar && w != a->caption && w != a->line.id) continue;
            if (!x->open) abort();
            *caption=(w==a->line.id) ? 2 : (w==a->caption);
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
    if (c==2) a->line_no_show_all=hide;
    else if (c) a->caption_no_show_all=hide;
    else a->bar_no_show_all=hide;
}
static void show(void *w, int visible)
{
    int c; struct advisory *a=optional_row(w,&c);
    if (c==2) a->line_visible=visible;
    else if (c) a->caption_visible=visible;
    else a->bar_visible=visible;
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
        verify_stream_layout(x);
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
                verify_stream_layout(&windows[detail]);
                if (windows[detail].buffer_writes != 1) abort();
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
        } else if (!strcmp(command, "layout")) {
            for (unsigned i=0; i<window_count; ++i) {
                const struct window *x=&windows[i];
                if (!x->open) continue;
                if (x->buffer) {
                    verify_stream_layout(x);
                    printf("viewport:%u:%lu:%u:", i, (unsigned long)(uintptr_t)x->buffer, x->buffer_writes);
                    hex(x->summary); putchar('\n');
                } else {
                    if (x->lines || x->bars || x->scroller || x->view) abort();
                    printf("plain:%u\n", i);
                }
            }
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
