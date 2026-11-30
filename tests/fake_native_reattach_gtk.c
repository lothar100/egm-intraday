/* Disposable Linux ABI double. Only real managed callbacks can change test widget state. */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#ifdef THEME_PROBE
#include <math.h>
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if defined(PACED_STREAM_DEMO) || defined(PACED_EXPLORER) || defined(REVIEW_LAUNCHER)
#include <time.h>
#include <unistd.h>
#endif

typedef void (*callback)(void *, void *);
typedef int (*tick_cb)(void *);
typedef void (*closure_cb)(void *, void *);
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
struct search_widget {
    void *id, *on_click_data, *on_change_data;
    char kind, text[512];
    callback on_click, on_change;
    int shown, no_show, limit;
#ifdef NOTIFICATIONS_GTK
    void *parent, *content;
    callback closed;
    void *closed_data;
    int modal;
#endif
};
#endif
#ifdef EXPLORER_HISTORY
typedef int (*draw_cb)(void *, void *, void *);
#endif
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
    struct menu menu[10];
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    struct search_widget browser[48];
    unsigned browser_count;
#endif
#ifdef EXPLORER_HISTORY
    void *area, *draw_context;
    draw_cb draw;
    unsigned area_packed, queued, dots, lines, cairo_paints;
    double positions[128][2];
#ifdef THEME_PROBE
    double palette[8][3];
    unsigned colors;
#endif
    int depth, width, height;
#endif
#ifdef STREAM_ADVISORY
    struct advisory advisory[4];
    struct box layout;
    char summary[4096];
    void *menu_bar, *scroller, *view, *buffer, *viewport_child;
    unsigned captions, bars, stream_lines, buffer_writes;
    int hpolicy, vpolicy, propagate_set, propagate, wrap, editable_set, editable, focus, caret;
    void *window_child;
#endif
};
static struct window windows[16], *building;
static unsigned window_count, level;
static uintptr_t widget_id;
static tick_cb timer;
static void *timer_context;
#ifdef NOTIFICATIONS_GTK
static void *keyboard_focus;
#endif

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
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
static struct search_widget *browser_item(void *w)
{
    for (unsigned i=0; i<window_count; ++i)
        for (unsigned j=0; j<windows[i].browser_count; ++j)
            if(windows[i].browser[j].id==w){if(!windows[i].open)abort();return &windows[i].browser[j];}
    return NULL;
}
static int building_explorer(void)
{
    if (!building) return 0;
#ifdef STRATEGIES_GTK
    if (strstr(building->title,"Strategies")) return 1;
#endif
    return strstr(building->title,"Explorer")!=NULL;
}
static struct search_widget *browser_new(char kind,const char *caption)
{
    if(!building_explorer() || building->browser_count>=sizeof building->browser/sizeof *building->browser)abort();
    struct search_widget *s=&building->browser[building->browser_count++];
    s->kind=kind;s->id=make();
    text(s->text,sizeof s->text,caption);
    return s;
}
void *gtk_entry_new(void){return browser_new('E',"")->id;}
const char *gtk_entry_get_text(void *w)
{struct search_widget *s=browser_item(w);if(!s||s->kind!='E')abort();return s->text;}
void gtk_entry_set_text(void *w,const char *input)
{struct search_widget *s=browser_item(w);if(!s||s->kind!='E')abort();text(s->text,sizeof s->text,input);}
void gtk_entry_set_placeholder_text(void *w,const char *cap)
{struct search_widget *s=browser_item(w);if(!s||s->kind!='E'||!strstr(cap,"crypto"))abort();}
void gtk_entry_set_max_length(void *w,int limit)
{struct search_widget *s=browser_item(w);if(!s||s->kind!='E'||limit!=40)abort();s->limit=limit;}
void *gtk_button_new_with_label(const char *cap){return browser_new('B',cap)->id;}
void gtk_button_set_label(void *w,const char *cap)
{struct search_widget *s=browser_item(w);if(!s||s->kind!='B')abort();text(s->text,sizeof s->text,cap);}
#ifdef NOTIFICATIONS_GTK
static int effectively_shown(struct search_widget *s)
{
    for(unsigned parents=0;s && parents<6;++parents){
        if(!s->shown)return 0;
        s=s->parent?browser_item(s->parent):NULL;
    }
    if(s)abort();
    return 1;
}
void *gtk_popover_new(void *anchor)
{
    struct search_widget *s=browser_item(anchor);
    if(!s||s->kind!='B'||!strstr(s->text,"Notifications"))abort();
    return browser_new('P',"")->id;
}
void gtk_popover_set_modal(void *w,int modal)
{struct search_widget *s=browser_item(w);if(!s||s->kind!='P'||modal!=1)abort();s->modal=modal;}
void gtk_popover_popup(void *w)
{struct search_widget *s=browser_item(w);if(!s||s->kind!='P'||!s->content||!s->modal||!s->closed)abort();s->shown=1;}
void gtk_popover_popdown(void *w)
{
    struct search_widget *s=browser_item(w);
    if(!s||s->kind!='P'||!s->shown||!s->closed)abort();
    s->shown=0;keyboard_focus=NULL;s->closed(s->id,s->closed_data);
}
void gtk_widget_grab_focus(void *w)
{
    struct search_widget *s=browser_item(w);
    if(!s||s->kind!='B'||!effectively_shown(s))abort();
    keyboard_focus=w;
}
#endif
#endif
#if !defined(PACED_STREAM_DEMO) && !defined(PACED_EXPLORER) && !defined(REVIEW_LAUNCHER)
static void hex(const char *str)
{
    for (; *str; str++) printf("%02x", (unsigned char)*str);
}
#endif
void gdk_set_allowed_backends(const char *s) {
#if defined(REVIEW_LAUNCHER) || defined(SYMBOL_EXPLORER_AUTOTEST) || defined(STRATEGIES_AUTOTEST)
    if (strcmp(s,"wayland")) abort();
#else
    printf("backend:%s\n", s);
#endif
}
int gtk_init_check(void *a, void *b) {
    (void)a; (void)b;
#ifdef REVIEW_LAUNCHER
    // Already verified in the managed presenter; callbacks must not reopen any product.
    const char *const paths[]={"native.frames","native-quotes.json","native-quote-clock.json","joint.json"};
    for (unsigned i=0;i<4;++i) if (unlink(paths[i])) abort();
#elif !defined(SYMBOL_EXPLORER_AUTOTEST) && !defined(STRATEGIES_AUTOTEST)
    puts("init");
#endif
    return 1;
}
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
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    else if (building_explorer()) return browser_new('X',"")->id;
#endif
    else {
        if (building->stream_lines >= 4) abort();
        box = &building->advisory[building->stream_lines++].line;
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
#ifdef EXPLORER_HISTORY
    if (building && building->area == c) {
        if (a != 1 || f != 1 || p || building->area_packed) abort();
        ++building->area_packed;
    }
#endif
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    struct search_widget *s=browser_item(b);
    if(s){
        struct search_widget *child=browser_item(c);
        if(s->kind!='X'||!child)abort();
#ifdef NOTIFICATIONS_GTK
        child->parent=b;
#endif
        return;
    }
#endif
#ifdef STREAM_ADVISORY
    struct box *box = &building->layout;
    if (box->id != b) {
        box = NULL;
        for (unsigned i=0; i<building->stream_lines; ++i)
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
#ifdef NOTIFICATIONS_GTK
    struct search_widget *popup=browser_item(b);
    if(popup){
        struct search_widget *child=browser_item(c);
        if(popup->kind!='P'||!child||child->kind!='X'||popup->content)abort();
        child->parent=b;popup->content=c;return;
    }
#endif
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
        x->layout.count != 7 || x->stream_lines != 4 || x->bars != 4 || x->captions != 4 ||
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
    const char *review = "Recorded Joint review · read only";
    int historical = !strncmp(x->body,review,strlen(review));
    int hourly = strstr(x->summary,"SYNTHETIC PAPER TEST")!=NULL;
    const char *heading = historical ? review : "Offline synthetic paper\n";
    if (strncmp(x->summary, heading, strlen(heading)) || strlen(x->summary) > (historical || hourly ? 512u : 140u) ||
        strstr(x->summary, "Selected run:") || strstr(x->summary, "held ") ||
        !strstr(x->body, "Selected run:")) abort();
}
#endif
void gtk_container_set_border_width(void *b, unsigned w) { (void)b; (void)w; }
void *gtk_label_new(const char *s)
{
    if (!building) abort();
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    if(building->label && building_explorer())return browser_new('L',s)->id;
#endif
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
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    struct search_widget *browser=browser_item(w);
    if(browser){if(browser->kind!='L')abort();text(browser->text,sizeof browser->text,s);return;}
#endif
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
#ifdef STRATEGIES_GTK
void gtk_label_set_markup(void *w,const char *s)
{
    if(strncmp(s,"<span foreground=\"#",19)!=0 || strstr(s,"</span>")==NULL)abort();
    gtk_label_set_text(w,s);
}
#endif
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
#ifdef NOTIFICATIONS_GTK
    struct search_widget *root=browser_item(w);
    if(root){
        if(root->kind!='X')abort();
        root->shown=1;
        for(unsigned i=0;i<window_count;++i)
            for(unsigned j=0;j<windows[i].browser_count;++j){
                struct search_widget *s=&windows[i].browser[j];
                if(s->parent==w)s->shown=!s->no_show;
            }
        return;
    }
#endif
    struct window *x=lookup(w);
    if (!x->open) abort();
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    for(unsigned j=0;j<x->browser_count;++j)x->browser[j].shown=!x->browser[j].no_show;
#endif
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
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    struct search_widget *s=browser_item(w);if(s){s->no_show=hide;return;}
#endif
    int c; struct advisory *a=optional_row(w,&c);
    if (c==2) a->line_no_show_all=hide;
    else if (c) a->caption_no_show_all=hide;
    else a->bar_no_show_all=hide;
}
static void show(void *w, int visible)
{
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    struct search_widget *s=browser_item(w);if(s){s->shown=visible;return;}
#endif
    int c; struct advisory *a=optional_row(w,&c);
    if (c==2) a->line_visible=visible;
    else if (c) a->caption_visible=visible;
    else a->bar_visible=visible;
}
void gtk_widget_hide(void *w) { show(w,0); }
void gtk_widget_show(void *w) { show(w,1); }
#endif

#ifdef EXPLORER_HISTORY
static struct window *plot_area(void *w)
{
    for (unsigned i=0; i<window_count; ++i)
        if (windows[i].area == w && windows[i].open) return &windows[i];
    abort();
}

void *gtk_drawing_area_new(void)
{
    if (!building || !strstr(building->title,"Explorer") || building->area) abort();
    if (getenv("EGM_TEST_FAIL_DRAWING_AREA")) return NULL;
    building->width=300;
    building->height=180;
    return building->area = make();
}
int gtk_widget_get_allocated_width(void *w) { return plot_area(w)->width; }
int gtk_widget_get_allocated_height(void *w) { return plot_area(w)->height; }
#ifndef NO_EXPLORER_QUEUE
void gtk_widget_queue_draw(void *w) { ++plot_area(w)->queued; }
#endif
static struct window *cairo(void *c)
{
    for (unsigned i=0; i<window_count; ++i)
        if (c == &windows[i] && windows[i].area && windows[i].open) return &windows[i];
    abort();
}
#ifndef NO_EXPLORER_STATUS
int cairo_status(void *c)
{
    const char *fault=getenv("EGM_TEST_EXPLORER_CAIRO_STATUS");
    struct window *w=cairo(c);
    if (fault && (!strcmp(fault,"before") || (!strcmp(fault,"after") && w->cairo_paints))) return 32;
    return 0;
}
#endif
void cairo_save(void *c) { ++cairo(c)->depth; }
void cairo_restore(void *c) { if (--cairo(c)->depth) abort(); }
#ifdef THEME_PROBE
struct fake_rgba { double r,g,b,a; };
static const char *palette_mode(void) { const char *m=getenv("EGM_CAIRO_THEME_CASE"); return m?m:"light"; }
static int dark_palette(void) { return !strcmp(palette_mode(),"dark") || !strcmp(palette_mode(),"missing"); }
void *gtk_widget_get_style_context(void *w)
{
#ifdef STRATEGIES_GTK
    if (browser_item(w)) return w;
#endif
#ifdef OMARCHY_FILE_PROBE
    for (unsigned i=0;i<window_count;++i) {
        struct window *q=&windows[i];
        if (q->widget==w) return w;
        for(unsigned j=0;j<q->bars;++j) if(q->advisory[j].bar==w) return w;
    }
#endif
    return plot_area(w);
}
unsigned gtk_style_context_get_state(void *w) { if (!w) abort();return 0; }
void gtk_style_context_get_color(void *w, unsigned state, struct fake_rgba *c)
{
    if (!w || state) abort();
    if (!strcmp(palette_mode(),"malformed")) { *c=(struct fake_rgba){NAN,2,-1,0};return; }
    double f=dark_palette()? .92:.10;
    *c=(struct fake_rgba){f,f,f,1};
}
int gtk_style_context_lookup_color(void *w,const char *name,struct fake_rgba *c)
{
    if (!w) abort();
    if (!strcmp(palette_mode(),"missing")) return 0;
    if (!strcmp(palette_mode(),"malformed")) { *c=(struct fake_rgba){2,-1,NAN,0};return 1; }
    double b=dark_palette()?.14:.93;
    if (!strcmp(name,"theme_bg_color")) *c=(struct fake_rgba){b,b,b,1};
    else if (!strcmp(name,"accent_color")) *c=!strcmp(palette_mode(),"low")?
        (struct fake_rgba){b,b,b,1}:dark_palette()?
        (struct fake_rgba){.30,.72,1,1}:(struct fake_rgba){.05,.37,.59,1};
    else if (!strcmp(name,"warning_color")) *c=dark_palette()?
        (struct fake_rgba){1,.70,.30,1}:(struct fake_rgba){.55,.25,.04,1};
    else return 0;
    return 1;
}
#ifdef OMARCHY_FILE_PROBE
void *gtk_css_provider_new(void) { return calloc(1, 512); }
int gtk_css_provider_load_from_data(void *p,const char *css,long size,void **error)
{
    if (!p || size!=-1 || !error || *error || !css || strlen(css)>=512) abort();
    strcpy(p,css);
    return 1;
}
void g_object_unref(void *p) { if (!p) abort();free(p); }
void g_error_free(void *p) { if (!p) abort();free(p); }
void gtk_style_context_add_provider(void *target,void *p,unsigned prio)
{
    if (!target || !p || prio!=600) abort();
    int bar=0;
    for (unsigned i=0;i<window_count;i++)
        for (unsigned j=0;j<windows[i].bars;j++)
            if (windows[i].advisory[j].bar==target) ++bar;
    if (bar!=1) abort(); // Provider must touch one actual progress widget, never a screen or window.
    const char *path=getenv("EGM_TEST_OMARCHY_PROVIDER_TRACE");
    FILE *out=path?fopen(path,"a"):NULL;
    if (!out) abort();
    fprintf(out,"%s\n",(const char *)p);fclose(out);
}
#endif

#endif
void cairo_set_source_rgb(void *c, double r, double g, double b)
{
    struct window *w=cairo(c);
#ifdef THEME_PROBE
    if (w->colors >= 8) abort();
    w->palette[w->colors][0]=r;w->palette[w->colors][1]=g;w->palette[w->colors++][2]=b;
#else
    (void)w; (void)r; (void)g; (void)b;
#endif
}
void cairo_paint(void *c)
{
    // Simulate a persistent surface: the previous marks survive until a managed
    // Cairo background paint reaches it, not merely until the next draw callback.
    struct window *w=cairo(c);
    ++w->cairo_paints;
    w->dots=w->lines=0;
}
void cairo_set_line_width(void *c, double w) { (void)cairo(c); (void)w; }
void cairo_set_dash(void *c, const double *d, int n, double o)
{ (void)cairo(c); (void)d; (void)n; (void)o; }
void cairo_move_to(void *c, double x, double y) { (void)cairo(c); (void)x; (void)y; }
void cairo_line_to(void *c, double x, double y)
{
    if (x < 12 || x > 288 || y < 12 || y > 168) abort();
    ++cairo(c)->lines;
}
void cairo_new_path(void *c) { (void)cairo(c); }
#ifndef NO_EXPLORER_CAIRO
void cairo_arc(void *c, double x, double y, double r, double first, double last)
{
    struct window *s=cairo(c);
    (void)r; (void)first; (void)last;
    if (s->dots >= sizeof s->positions/sizeof *s->positions || x < 12 || x > 288 || y < 12 || y > 168) abort();
    s->positions[s->dots][0]=x;
    s->positions[s->dots++][1]=y;
}
#endif
void cairo_fill(void *c) { (void)cairo(c); }
void cairo_stroke(void *c) { (void)cairo(c); }

static void draw_chart(struct window *s)
{
    if (!s->open || !s->area || !s->area_packed || !s->draw || s->depth) abort();
    s->cairo_paints=0;
#ifdef THEME_PROBE
    s->colors=0;
#endif
    if (s->draw(s->area,s,s->draw_context) || s->depth) abort();
}
#endif

unsigned long g_signal_connect_data(void *w, const char *name, callback cb, void *data, closure_cb notify, int flags)
{
    (void)notify; (void)flags;
#ifdef EXPLORER_HISTORY
    if (!strcmp(name, "draw")) {
        struct window *x=plot_area(w);
        if (x->draw) abort();
        union { callback ordinary; draw_cb drawing; } bridge = {.ordinary=cb};
        x->draw=bridge.drawing;
        x->draw_context=data;
        return 1;
    }
#endif
    if (strcmp(name, "destroy") == 0) {
        struct window *x = lookup(w);
        if (x->destroy) abort();
        x->destroy = cb;
        x->context = data;
        return 1;
    }
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
    struct search_widget *s=browser_item(w);
#ifdef NOTIFICATIONS_GTK
    if(s&&s->kind=='P'&&!strcmp(name,"closed")){
        if(s->closed)abort();
        s->closed=cb;s->closed_data=data;return 1;
    }
#endif
    if(s && s->kind=='E' && !strcmp(name,"changed")){
        if(s->on_change)abort();
        s->on_change=cb;s->on_change_data=data;return 1;
    }
    if(s && ((s->kind=='E'&&!strcmp(name,"activate"))||(s->kind=='B'&&!strcmp(name,"clicked")))){
        if(s->on_click)abort();
        s->on_click=cb;s->on_click_data=data;return 1;
    }
#endif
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
void gtk_main_quit(void) {
    level = 0;
#if !defined(REVIEW_LAUNCHER) && !defined(SYMBOL_EXPLORER_AUTOTEST) && !defined(STRATEGIES_AUTOTEST)
    puts("quit");
#endif
}
unsigned int g_timeout_add(unsigned int dt, tick_cb callback_, void *data)
{
    if (timer) abort();
    timer = callback_; timer_context = data;
#if !defined(SYMBOL_EXPLORER_AUTOTEST) && !defined(STRATEGIES_AUTOTEST)
    printf("timer-install:%u\n", dt);
#else
    if (dt!=100) abort();
#endif
    return 23;
}
int g_source_remove(unsigned int id)
{
    if (!timer || id != 23) abort();
    timer = NULL;
#if !defined(SYMBOL_EXPLORER_AUTOTEST) && !defined(STRATEGIES_AUTOTEST)
    printf("timer-remove:%u\n", id);
    fflush(stdout);
#endif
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

#ifdef PACED_EXPLORER
static void paced_explorer(void)
{
    if (!timer || window_count != 4 || !windows[0].area || windows[1].area ||
        windows[2].area || windows[3].area) abort();
    const char *trace=getenv("EGM_EXPLORER_TEST_TRACE");
    FILE *log=trace ? fopen(trace,"w") : NULL;
    if (!log) abort();
    fprintf(log,"ready:%ld\n",(long)getpid());
    for (unsigned i=0; i<window_count; ++i) fprintf(log,"view:%s\n",windows[i].title);
    fflush(log);
    int previous=-2, last_stale=-1;
    struct timespec now, start;
    if (clock_gettime(CLOCK_MONOTONIC,&start)) abort();
    while (level) {
        if (clock_gettime(CLOCK_MONOTONIC,&now) || now.tv_sec-start.tv_sec > 30) abort();
        if (timer(timer_context)!=1) abort();
        draw_chart(&windows[0]);
        const char *status=windows[0].body;
        const char *place=strstr(status,"Revision: ");
        int rev=-1;
        if (place) (void)sscanf(place,"Revision: %d",&rev);
        int stale=strstr(status,"Local input ended: endOfStream")!=NULL;
        if (rev!=previous || stale!=last_stale) {
#ifdef JOINT_OPERATOR
            struct window *detail=&windows[2];
            verify_stream_layout(detail);
            int detail_rev=-1;
            const char *detail_place=strstr(detail->body,"Revision: ");
            if (detail_place) (void)sscanf(detail_place,"Revision: %d",&detail_rev);
            if (detail_rev!=rev || (strstr(detail->body,"Local input ended: endOfStream")!=NULL)!=stale) abort();
            fprintf(log,"observed:%d:%d:%u:%u",rev,stale,windows[0].dots,windows[0].lines);
            for (unsigned j=0; j<4; ++j) {
                const struct advisory *a=&detail->advisory[j];
                if (!a->caption_no_show_all || !a->bar_no_show_all || a->caption_visible!=a->bar_visible ||
                    a->bar_visible!=a->show_text || (!a->bar_visible && (a->fraction || *a->caption_text || *a->bar_text))) abort();
                fprintf(log,":%s",a->bar_visible ? a->bar_text : "-");
            }
            fputc('\n',log);
#else
            fprintf(log,"observed:%d:%d:%u:%u\n",rev,stale,windows[0].dots,windows[0].lines);
#endif
            fflush(log);
            previous=rev;
            last_stale=stale;
        }
        if (stale) {
            for (unsigned i=0; i<window_count; ++i) {
                struct window *x=&windows[i];
                if (!x->open || !x->destroy) abort();
                x->open=0;
                x->destroy(x->widget,x->context);
            }
        } else {
            struct timespec pause={.tv_nsec=7000000};
            (void)nanosleep(&pause,NULL);
        }
    }
    fputs("closed\n",log);
    fclose(log);
}
#endif

#ifdef REVIEW_LAUNCHER
static void review_step(unsigned id, const char *name)
{
    struct window *w=&windows[id];
    if (!w->open) abort();
    unsigned fired=0;
    for (unsigned j=0;j<w->menus;++j) {
        struct menu *m=&w->menu[j];
        if (!strcmp(m->name,name) && m->activate) {
            m->activate(m->widget,m->context);
            ++fired;
        }
    }
    if (fired!=1) abort();
}
static void review_close(unsigned id)
{
    struct window *x=&windows[id];
    if (!x->open || !x->destroy) abort();
    x->open=0;
    x->destroy(x->widget,x->context);
}
static void review_capture(FILE *log, unsigned revision, unsigned detail_id)
{
    if (timer || !windows[0].area) abort();
    char marker[80];
    snprintf(marker,sizeof marker,"Recorded Joint review · read only · r%u",revision);
    for (unsigned i=0;i<window_count;++i) {
        struct window *w=&windows[i];
        if (w->open && strncmp(w->body,marker,strlen(marker))) abort();
    }
    struct window *d=&windows[detail_id];
    verify_stream_layout(d);
    draw_chart(&windows[0]);
    fprintf(log,"review:%u:%u:%u",revision,windows[0].dots,windows[0].lines);
    for (unsigned j=0;j<4;++j) {
        const struct advisory *a=&d->advisory[j];
        if (!a->caption_no_show_all || !a->bar_no_show_all || a->caption_visible!=a->bar_visible ||
            a->bar_visible!=a->show_text || (!a->bar_visible && (a->fraction || *a->caption_text || *a->bar_text))) abort();
        fprintf(log,":%s",a->bar_visible ? a->bar_text : "-");
    }
    fputc('\n',log);
    fflush(log);
}
static void manual_review(void)
{
    const char *trace=getenv("EGM_JOINT_REVIEW_ABI_TRACE");
    FILE *log=trace ? fopen(trace,"w") : NULL;
    if (!log || timer || window_count!=4 || windows[1].area || windows[2].area || windows[3].area) abort();
    fprintf(log,"ready:%ld\n",(long)getpid());
    fflush(log);
    if (getenv("EGM_JOINT_REVIEW_ABI_WAIT")) {
        for (;;) {
            struct timespec delay={.tv_nsec=10000000};
            (void)nanosleep(&delay,NULL);
        }
    }
    review_step(3,"Previous recorded cut");
    review_capture(log,0,2);
    review_step(1,"Next recorded cut");
    review_capture(log,1,2);
    review_step(2,"Next recorded cut");
    review_capture(log,2,2);
    review_close(2);
    review_step(0,"Next recorded cut");
    review_step(0,"Detail");
    if (window_count!=5) abort();
    review_capture(log,3,4);
    review_step(4,"Next recorded cut");
    review_step(3,"Next recorded cut");
    review_capture(log,4,4);
    review_step(0,"Previous recorded cut");
    review_capture(log,3,4);
    review_step(1,"Previous recorded cut");
    review_capture(log,2,4);
    for (unsigned i=0;i<window_count;++i) if (windows[i].open) review_close(i);
    if (level || timer) abort();
    fputs("closed\n",log);
    fclose(log);
}
#endif

void gtk_main(void)
{
    level = 1;
#ifdef STRATEGIES_AUTOTEST
    {
    if(window_count!=1 || !strstr(windows[0].title,"Strategies") || !timer)abort();
    struct window *row=&windows[0];
    struct search_widget *first=NULL,*second=NULL;
    for(unsigned n=0;n<row->browser_count;++n){
        struct search_widget *s=&row->browser[n];
        if(s->kind=='B'&&strstr(s->text,"Momentum Watch"))first=s;
        if(s->kind=='B'&&strstr(s->text,"Range Guard"))second=s;
    }
    if(!first||!second||!first->on_click||!second->on_click)abort();
#ifdef NOTIFICATIONS_GTK
    struct search_widget *bell=NULL,*popover=NULL;
    for(unsigned n=0;n<row->browser_count;++n){
        struct search_widget *s=&row->browser[n];
        if(s->kind=='B'&&strstr(s->text,"Notifications (0 unread)"))bell=s;
        if(s->kind=='P')popover=s;
    }
    if(!bell||!popover||!bell->on_click||popover->shown)abort();
    gtk_widget_grab_focus(bell->id);
    bell->on_click(bell->id,bell->on_click_data);
    if(!popover->shown||!keyboard_focus)abort();
    gtk_popover_popdown(popover->id);
#endif
    first->on_click(first->id,first->on_click_data);
    if(window_count!=2||!strstr(windows[1].title,"Strategy Detail")||!strstr(windows[1].body,"Momentum Watch"))abort();
    second->on_click(second->id,second->on_click_data);
    if(window_count!=2||!strstr(windows[1].body,"Range Guard")||strstr(windows[1].body,"Momentum Watch"))abort();
    for(unsigned i=0;i<window_count;++i){
        struct window *w=&windows[i];
        if(!w->open||!w->destroy)abort();
        w->open=0;w->destroy(w->widget,w->context);
    }
    if(level)abort();
    return;
    }
#endif
#ifdef SYMBOL_EXPLORER_AUTOTEST
    {
    if (window_count!=4 || !timer) abort();
    struct window *ex=&windows[0];
    struct search_widget *input=NULL,*favorite=NULL,*apple=NULL;
    for(unsigned n=0;n<ex->browser_count;++n){
        struct search_widget *s=&ex->browser[n];
        if(s->kind=='E')input=s;
        if(s->kind=='B'&&strstr(s->text,"Add favorite"))favorite=s;
        if(s->kind=='B'&&strstr(s->text,"AAPL"))apple=s;
    }
    if(!input||!favorite||!apple||!input->on_change||!input->on_click||!favorite->on_click||!apple->shown)abort();
    text(input->text,sizeof input->text,"Apple");
    input->on_change(input->id,input->on_change_data);
    input->on_click(input->id,input->on_click_data);
    if(!strstr(ex->body,"AAPL")||!strstr(ex->body,"Fictional bid 159.62")||
       !strstr(windows[1].body,"TEST")||!strstr(windows[1].body,"00:00:00"))abort();
    favorite->on_click(favorite->id,favorite->on_click_data);
    if(!strstr(apple->text,"favorite"))abort();
    for(unsigned i=0;i<window_count;++i){
        struct window *w=&windows[i];
        if(!w->open||!w->destroy)abort();
        w->open=0;w->destroy(w->widget,w->context);
    }
    if(level)abort();
    return;
    }
#endif
#ifdef REVIEW_LAUNCHER
    manual_review();
#else
    puts("ready");
    fflush(stdout);
#ifdef PACED_STREAM_DEMO
    paced_loop();
#elif defined(PACED_EXPLORER)
    paced_explorer();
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
            if (!timer) abort();
            int again=timer(timer_context);
#ifdef STRATEGIES_GTK
            if (again==0){timer=NULL;puts("timer-complete");}
            else if(again!=1)abort();
#else
            if(again!=1)abort();
#endif
#ifdef EXPLORER_HISTORY
        } else if (!strcmp(command,"areas")) {
            for (unsigned i=0; i<window_count; ++i)
                if (windows[i].open && windows[i].area)
                    printf("area:%u:%lu:%u\n",i,(unsigned long)(uintptr_t)windows[i].area,windows[i].queued);
        } else if (sscanf(command,"size %u",&id)==1 && id<window_count) {
            struct window *x=&windows[id];
            int width,height;
            if (!x->open || !x->area || sscanf(command,"size %u %d %d",&id,&width,&height)!=3 ||
                width<0 || height<0) abort();
            x->width=width;
            x->height=height;
#ifdef THEME_PROBE
        } else if (sscanf(command,"palette %u",&id)==1 && id<window_count) {
            struct window *x=&windows[id];draw_chart(x);
            printf("palette:%u:%u:%u",x->cairo_paints,x->dots,x->lines);
            for (unsigned k=0;k<x->colors;k++)
                printf(":%.8f,%.8f,%.8f",x->palette[k][0],x->palette[k][1],x->palette[k][2]);
            putchar('\n');
#endif
        } else if (sscanf(command,"draw %u",&id)==1 && id<window_count) {
            struct window *x=&windows[id];
            draw_chart(x);
            printf("paint:%u:%u:%u:%u",id,x->queued,x->dots,x->lines);
            for (unsigned j=0; j<x->dots; ++j)
                printf(":%.8f,%.8f",x->positions[j][0],x->positions[j][1]);
            putchar('\n');
#endif
#if defined(SYMBOL_EXPLORER) || defined(STRATEGIES_GTK)
#ifdef STRATEGIES_GTK
        } else if (sscanf(command,"menus %u",&id)==1 && id<window_count) {
            struct window *x=&windows[id];if(!x->open)abort();
            for(unsigned j=0;j<x->menus;++j)
                if(x->menu[j].activate) printf("menu:%s\n",x->menu[j].name);
#endif
        } else if (sscanf(command,"browser %u",&id)==1 && id<window_count) {
            struct window *x=&windows[id];if(!x->open)abort();
            for(unsigned j=0;j<x->browser_count;++j){
                struct search_widget *s=&x->browser[j];
                if(s->kind=='X'||s->kind=='P')continue;
#ifdef NOTIFICATIONS_GTK
                printf("browser:%u:%c:%d:",j,s->kind,effectively_shown(s));
#else
                printf("browser:%u:%c:%d:",j,s->kind,s->shown);
#endif
                hex(s->text);putchar('\n');
            }
        } else if (sscanf(command,"query %u %n",&id,&offset)==1 && offset>0 && id<window_count) {
            struct window *x=&windows[id];int fired=0;if(!x->open)abort();
            for(unsigned j=0;j<x->browser_count;++j){
                struct search_widget *s=&x->browser[j];
                if(s->kind=='E'&&s->on_change){
                    if(strlen(command+offset)>(size_t)s->limit)abort();
                    text(s->text,sizeof s->text,command+offset);
                    s->on_change(s->id,s->on_change_data);++fired;
                }
            }
            if(fired!=1)abort();
        } else if (sscanf(command,"button %u %n",&id,&offset)==1 && offset>0 && id<window_count) {
            unsigned pos;
            struct window *x=&windows[id];
            if(!x->open||sscanf(command+offset,"%u",&pos)!=1||pos>=x->browser_count)abort();
            struct search_widget *s=&x->browser[pos];
            if(!s->on_click)abort();
#ifdef NOTIFICATIONS_GTK
            if(!effectively_shown(s))abort();
#else
            if(!s->shown)abort();
#endif
            s->on_click(s->id,s->on_click_data);
#ifdef NOTIFICATIONS_GTK
        } else if (sscanf(command,"focus %u %n",&id,&offset)==1 && offset>0 && id<window_count) {
            unsigned pos;struct window *x=&windows[id];
            if(!x->open||sscanf(command+offset,"%u",&pos)!=1||pos>=x->browser_count)abort();
            gtk_widget_grab_focus(x->browser[pos].id);
        } else if (!strcmp(command,"key Return")) {
            struct search_widget *s=browser_item(keyboard_focus);
            if(!s||!effectively_shown(s)||!s->on_click)abort();
            s->on_click(s->id,s->on_click_data);
        } else if (sscanf(command,"escape %u",&id)==1 && id<window_count) {
            struct window *x=&windows[id];int closed=0;
            if(!x->open)abort();
            for(unsigned j=0;j<x->browser_count;++j){
                struct search_widget *s=&x->browser[j];
                if(s->kind=='P'&&s->shown){gtk_popover_popdown(s->id);++closed;}
            }
            if(closed!=1)abort();
#endif
#endif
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
                    if (x->stream_lines || x->bars || x->scroller || x->view) abort();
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
#endif
}
