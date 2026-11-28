/* Disposable Linux ABI double. Only real managed callbacks can change test widget state. */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void (*callback)(void *, void *);
typedef int (*tick_cb)(void *);
typedef void (*closure_cb)(void *, void *);
struct menu { char name[64]; callback activate; void *widget, *context; };
struct window {
    char title[128], body[4096];
    void *widget, *label, *context;
    callback destroy;
    unsigned writes, presents, menus;
    int open;
    struct menu menu[8];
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
static void hex(const char *str)
{
    for (; *str; str++) printf("%02x", (unsigned char)*str);
}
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
    if (!building || building->label) abort();
    text(building->body, sizeof building->body, s);
    ++building->writes;
    return building->label = make();
}
void gtk_label_set_text(void *w, const char *s)
{
    for (unsigned i = 0; i < window_count; i++) {
        struct window *x = &windows[i];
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
void gtk_widget_show_all(void *w) { if (!lookup(w)->open) abort(); }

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
void gtk_main(void)
{
    level = 1;
    puts("ready");
    fflush(stdout);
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
}
