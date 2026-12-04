/* Minimal GTK ABI double: verify native entry, keyed selection, and independent window lifetimes. */
#include <assert.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef void (*callback)(void *, void *);
typedef struct widget {
    callback event;
    void *data;
    struct widget *parent;
    int dead, on_destroy, limit;
    char text[520];
} widget;
static widget parts[800], *paper, *detail, *review, *notices, *prompt, *buttons[200];
static int n, windows, clicked, quit, presents;

static widget *make(void) { assert(n < 800); return &parts[n++]; }

static void trace(const char *event)
{
    const char *path = getenv("EGM_TEST_GTK_TRACE");
    if (!path) return;
    FILE *f = fopen(path, "a");
    assert(f);
    fprintf(f, "%s\n", event);
    assert(!fclose(f));
}

static int fault(const char *name)
{
    const char *mode = getenv("EGM_TEST_GTK_FAULT");
    return mode && !strcmp(mode, name);
}

#ifdef TEST_APP_DARK
typedef struct { uintptr_t type; uint64_t data[2]; } value;
_Static_assert(sizeof(value) == 24 && _Alignof(value) == 8, "expected Linux x64 GValue");
static int settings, preference;
static const char property[] = "gtk-application-prefer-dark-theme";

#ifndef OMIT_DARK_SETTINGS
void *gtk_settings_get_default(void)
{
    trace("settings");
    return fault("null-settings") ? NULL : &settings;
}
#endif

uintptr_t g_type_from_name(const char *name)
{
    assert(!strcmp(name, "gboolean"));
    trace("type");
    return fault("wrong-type") ? 0 : 20;
}
value *g_value_init(value *v, uintptr_t type)
{
    assert(type == 20 && !v->type && !v->data[0] && !v->data[1]);
    trace("value-init");
    if (fault("value-init")) return NULL;
    v->type = type;
    return v;
}
void g_value_set_boolean(value *v, int flag)
{
    assert(v->type == 20 && (flag == 0 || flag == 1));
    trace(flag ? "set-one" : "clear");
    v->data[0] = flag;
}
void g_object_set_property(void *obj, const char *name, const value *v)
{
    assert(obj == &settings && !strcmp(name, property) && v->type == 20 && v->data[0] == 1);
    trace("write-property");
    preference = 1;
}
#ifndef OMIT_DARK_GETTER
void g_object_get_property(void *obj, const char *name, value *v)
{
    assert(obj == &settings && !strcmp(name, property) && v->type == 20 && !v->data[0]);
    trace("read-property");
    if (!fault("unchanged-getter")) v->data[0] = fault("false-getter") ? 0 : preference;
}
#endif
int g_value_get_boolean(const value *v)
{
    assert(v->type == 20);
    trace("get-boolean");
    return (int)v->data[0];
}
void g_value_unset(value *v)
{
    assert(v->type == 20);
    trace("unset");
    memset(v, 0, sizeof *v);
}
#endif

void gdk_set_allowed_backends(const char *backends)
{
    assert(!strcmp(backends, "wayland"));
    trace("wayland");
}
int gtk_init_check(void *argc, void *argv)
{
    assert(!argc && !argv);
    trace("init");
    puts("INIT");
    return !fault("init");
}
void *gtk_window_new(int kind)
{
    assert(kind == 0);
    trace("window");
    ++windows;
    return make();
}
void gtk_window_set_title(void *w, const char *s)
{
    assert(w);
    if (!strcmp(s, "EGM | Paper Strategies | OFFLINE")) paper = w;
    else if (!strcmp(s, "EGM | Strategy Detail | OFFLINE")) detail = w;
    else if (!strcmp(s, "EGM | Queue Notices | OFFLINE")) notices = w;
    else if (!strcmp(s, "EGM | Open saved review | OFFLINE")) prompt = w;
    else { assert(!strcmp(s, "EGM | Unresolved Sessions | OFFLINE")); review = w; }
    printf("WINDOW:%s\n", s);
}
void gtk_window_set_default_size(void *w, int a, int b) { assert(w && a > 0 && b > 0); }
void gtk_container_set_border_width(void *w, unsigned px) { assert(w && px > 0); }
void gtk_window_present(void *w) { assert((w == detail || w == review || w == notices || w == prompt) && !((widget *)w)->dead); ++presents; }
void gtk_widget_show_all(void *w) { assert(w == paper || w == detail || w == review || w == notices || w == prompt); }
void *gtk_box_new(int o, int space) { assert(o == 1 && space > 0); return make(); }
void gtk_box_pack_start(void *b, void *ch, int e, int f, unsigned pad)
{ assert(b && ch && e == f && pad == 0); ((widget *)ch)->parent = b; }
void gtk_container_add(void *w, void *child) { assert(w && child); ((widget *)child)->parent = w; }
void *gtk_label_new(const char *txt)
{
    assert(txt);
    if (notices && !notices->dead && *txt) printf("NOTICE:%s\n", txt);
    if (review && !review->dead) printf("CARD<\n%s\n>CARD\n", txt);
    return make();
}
void gtk_label_set_line_wrap(void *w, int v) { assert(w && v); }
void gtk_label_set_selectable(void *w, int v) { assert(w && v); }
void gtk_label_set_text(void *w, const char *txt) { assert(w && txt); printf("SELECT:%s\n", txt); }
void *gtk_scrolled_window_new(void *h, void *v) { assert(!h && !v); return make(); }
void *gtk_button_new_with_label(const char *s)
{
    assert(s && clicked < 200);
    widget *button = buttons[clicked++] = make();
    assert(strlen(s) < sizeof button->text);
    strcpy(button->text, s);
    printf("BUTTON:%s\n", s);
    return button;
}
void gtk_button_set_label(widget *w, const char *s)
{
    assert(w && !w->dead && s);
    assert(strlen(s) < sizeof w->text); strcpy(w->text, s);
    printf("COUNT:%s\n", s);
}
void *gtk_text_view_new(void) { return make(); }
void gtk_text_view_set_editable(void *w, int v) { assert(w && !v); }
void gtk_text_view_set_cursor_visible(void *w, int v) { assert(w && !v); }
void gtk_text_view_set_wrap_mode(void *w, int v) { assert(w && v == 3); }
void *gtk_text_view_get_buffer(void *w) { assert(w); return make(); }
void gtk_text_buffer_set_text(void *w, const char *s, int len)
{ assert(w && s && len == -1 && !detail->dead); printf("BODY<\n%s\n>BODY\n", s); }
unsigned long g_signal_connect_data(widget *w, const char *sig, callback cb, void *data, void *cleanup, int flags)
{
    assert(w && !w->event && cb && !cleanup && !flags);
    w->on_destroy = !strcmp(sig, "destroy");
    assert(w->on_destroy ? !data : !strcmp(sig, "clicked"));
    w->event = cb;
    w->data = data;
    return 1;
}
void gtk_widget_destroy(widget *w)
{
    assert(w && !w->dead);
    w->dead = 1;
    if (w->event && w->on_destroy) w->event(w, w->data);
    w->event = NULL;
    w->data = NULL;
    memset(w->text, 0, sizeof w->text);
    for (int i = 0; i < n; ++i)
        if (parts[i].parent == w && !parts[i].dead) gtk_widget_destroy(&parts[i]);
}
void *gtk_entry_new(void) { return make(); }
void gtk_entry_set_max_length(widget *entry, int limit)
{ assert(entry && (limit == 65 || limit == 129) && !entry->text[0]); entry->limit = limit; }
const char *gtk_entry_get_text(widget *entry)
{ assert(entry && !entry->dead && entry->limit); return entry->text; }
void gtk_main_quit(void) { ++quit; }
static void click(int index)
{
    assert(index >= 0 && index < clicked && buttons[index]->event);
    buttons[index]->event(buttons[index], buttons[index]->data);
}

static void unresolved_review(void)
{
    assert(windows == 2 && clicked == 10 && !presents && !quit);
    puts("READY");
    fflush(stdout);
    assert(getchar() == '\n');
    click(9);
    int count = clicked - 10;
    assert(windows == 3 && review && !review->dead);
    click(9);
    assert(windows == 3 && presents == 1);
    gtk_widget_destroy(detail);
    for (int i = 0; i < count; ++i) click(10 + i);
    assert(!quit && (count == 0 || !detail->dead));
    gtk_widget_destroy(review);
    click(9);
    assert(!review->dead && clicked == 10 + 2 * count);
    if (count) click(clicked - 1);
    click(0);
    gtk_widget_destroy(paper);
    assert(quit == 1 && detail->dead && review->dead);
    puts("CLOSED");
}

static void parent_comparison(void)
{
    assert(windows == 2 && clicked == 10 && !quit);
    puts("READY");
    fflush(stdout);
    assert(getchar() == '\n');
    click(5);  /* skipped child */
    click(1);  /* rejected duplicate */
    gtk_widget_destroy(detail);
    click(4);  /* reopen the evaluated child after the inputs have moved */
    click(7);  /* rejected alias with the same name */
    click(0);  /* root */
    assert(windows == 3 && presents == 4 && !quit);
    gtk_widget_destroy(paper);
    assert(quit == 1 && detail->dead);
    puts("CLOSED");
}

static void queue_notices(int count)
{
    int opener = clicked - 1, first = clicked;
    assert(windows == 2 && !presents && !quit);
    puts("READY");
    fflush(stdout);
    assert(getchar() == '\n');
    click(opener);
    click(opener);
    assert(windows == 3 && presents == 1 && notices && !notices->dead);
    assert(clicked == first + (count ? 3 : 0));
    if (count) {
        click(first);       /* Previous at the beginning. */
        click(first + 2);   /* Mark the same occurrence twice. */
        click(first + 2);
        click(first + 1);
    }
    gtk_widget_destroy(notices);
    first = clicked;
    click(opener);
    assert(windows == 4 && !notices->dead && clicked == first + (count ? 3 : 0));
    if (count) {
        for (int i = 1; i < count; ++i) {
            click(first + 2);
            click(first + 1);
        }
        click(first + 2);   /* Last occurrence already reviewed. */
        for (int i = 1; i < count; ++i) click(first);
    }
    gtk_widget_destroy(paper);
    assert(quit == 1 && detail->dead && notices->dead);
    puts("CLOSED");
}

/* Drive the production callbacks from the retained verifier while it holds or moves inputs. */
static void switch_session(void)
{
    char line[600];
    callback stale = NULL;
    widget *previous = NULL;
    void *old_token = NULL;
    while (!quit) {
        puts("AWAIT");
        fflush(stdout);
        assert(fgets(line, sizeof line, stdin));
        line[strcspn(line, "\n")] = 0;
        if (!strncmp(line, "click ", 6) || !strncmp(line, "keep ", 5)) {
            int clicked_now = line[0] == 'c';
            const char *label = strchr(line, ' ') + 1;
            widget *found = NULL;
            for (int i = 0; i < clicked; ++i)
                if (!buttons[i]->dead && !strcmp(buttons[i]->text, label)) {
                    assert(!found); found = buttons[i];
                }
            assert(found && found->event);
            if (clicked_now) found->event(found, found->data);
            else { previous = found; stale = found->event; old_token = found->data; }
        } else if (!strncmp(line, "name ", 5) || !strncmp(line, "pin ", 4)) {
            const char *value = strchr(line, ' ') + 1;
            int limit = line[0] == 'n' ? 129 : 65;
            widget *entry = NULL;
            for (int i = 0; i < n; ++i) if (!parts[i].dead && parts[i].limit == limit) {
                assert(!entry); entry = &parts[i];
            }
            assert(entry && strlen(value) <= (size_t)limit);
            strcpy(entry->text, value);
        } else if (!strcmp(line, "stale")) {
            assert(previous && previous->dead && !previous->event);
            stale(previous, old_token);  /* Deliberately replay a retired token after disposal. */
        } else if (!strcmp(line, "close detail")) gtk_widget_destroy(detail);
        else if (!strcmp(line, "close main")) gtk_widget_destroy(paper);
        else { assert(0 && "unexpected switch test command"); }
    }
    assert(quit == 1 && paper->dead && detail->dead && (!prompt || prompt->dead) && (!notices || notices->dead));
    puts("CLOSED");
}

void gtk_main(void)
{
    if (getenv("EGM_TEST_SWITCH")) {
        switch_session();
        return;
    }
    if (getenv("EGM_TEST_QUEUE_NOTICES")) {
        queue_notices(atoi(getenv("EGM_TEST_QUEUE_NOTICES")));
        return;
    }
    if (getenv("EGM_TEST_COMPARE_PARENT")) {
        parent_comparison();
        return;
    }
    if (getenv("EGM_TEST_UNRESOLVED")) {
        unresolved_review();
        return;
    }
    assert(windows == 2 && presents == 0 && clicked == 9 && !quit);
    puts("READY");
    fflush(stdout);
    assert(getchar() == '\n');
    buttons[4]->event(buttons[4], buttons[4]->data);
    assert(windows == 2 && presents == 1 && !quit);
    gtk_widget_destroy(detail);
    assert(!quit);
    buttons[7]->event(buttons[7], buttons[7]->data);
    assert(windows == 3 && presents == 1 && !quit);
    buttons[0]->event(buttons[0], buttons[0]->data);
    assert(windows == 3 && presents == 2 && !quit);
    gtk_widget_destroy(paper);
    assert(quit == 1 && detail->dead);
    puts("CLOSED");
}
