/* Minimal GTK ABI double: verify native entry, keyed selection, and independent window lifetimes. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void (*callback)(void *, void *);
typedef struct { callback event; int dead; } widget;
static widget parts[150], *paper, *detail, *review, *buttons[40];
static int n, windows, clicked, quit, presents;

static widget *make(void) { assert(n < 150); return &parts[n++]; }

void gdk_set_allowed_backends(const char *backends) { assert(!strcmp(backends, "wayland")); }
int gtk_init_check(void *argc, void *argv) { assert(!argc && !argv); puts("INIT"); return 1; }
void *gtk_window_new(int kind)
{
    assert(kind == 0);
    ++windows;
    return make();
}
void gtk_window_set_title(void *w, const char *s)
{
    assert(w);
    if (!strcmp(s, "EGM | Paper Strategies | OFFLINE")) paper = w;
    else if (!strcmp(s, "EGM | Strategy Detail | OFFLINE")) detail = w;
    else { assert(!strcmp(s, "EGM | Unresolved Sessions | OFFLINE")); review = w; }
    printf("WINDOW:%s\n", s);
}
void gtk_window_set_default_size(void *w, int a, int b) { assert(w && a > 0 && b > 0); }
void gtk_container_set_border_width(void *w, unsigned px) { assert(w && px > 0); }
void gtk_window_present(void *w) { assert((w == detail || w == review) && !((widget *)w)->dead); ++presents; }
void gtk_widget_show_all(void *w) { assert(w == paper || w == detail || w == review); }
void *gtk_box_new(int o, int space) { assert(o == 1 && space > 0); return make(); }
void gtk_box_pack_start(void *b, void *ch, int e, int f, unsigned pad)
{ assert(b && ch && e == f && pad == 0); }
void gtk_container_add(void *w, void *child) { assert(w && child); }
void *gtk_label_new(const char *txt)
{
    assert(txt);
    if (review && !review->dead) printf("CARD<\n%s\n>CARD\n", txt);
    return make();
}
void gtk_label_set_line_wrap(void *w, int v) { assert(w && v); }
void gtk_label_set_selectable(void *w, int v) { assert(w && v); }
void gtk_label_set_text(void *w, const char *txt) { assert(w && txt); printf("SELECT:%s\n", txt); }
void *gtk_scrolled_window_new(void *h, void *v) { assert(!h && !v); return make(); }
void *gtk_button_new_with_label(const char *s)
{
    assert(s && clicked < 40);
    printf("BUTTON:%s\n", s); return buttons[clicked++] = make();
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
    assert(w && !w->event && cb && !data && !cleanup && !flags);
    assert(!strcmp(sig, (w == paper || w == detail || w == review) ? "destroy" : "clicked"));
    w->event = cb;
    return 1;
}
void gtk_widget_destroy(widget *w)
{
    assert(w && !w->dead && w->event); w->dead = 1; w->event(w, NULL);
}
void gtk_main_quit(void) { ++quit; }
static void click(int index)
{
    assert(index >= 0 && index < clicked && buttons[index]->event);
    buttons[index]->event(buttons[index], NULL);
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

void gtk_main(void)
{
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
    buttons[4]->event(buttons[4], NULL);
    assert(windows == 2 && presents == 1 && !quit);
    gtk_widget_destroy(detail);
    assert(!quit);
    buttons[7]->event(buttons[7], NULL);
    assert(windows == 3 && presents == 1 && !quit);
    buttons[0]->event(buttons[0], NULL);
    assert(windows == 3 && presents == 2 && !quit);
    gtk_widget_destroy(paper);
    assert(quit == 1 && detail->dead);
    puts("CLOSED");
}
