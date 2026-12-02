/* Closed controlled GTK ABI, forwarding the unchanged painter to actual libcairo. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef EGM_PHYSICAL_CAIRO
#error expected the preverified fixed fixture-host Cairo library path
#endif
static void *lib;
static void *sym(const char *n) {
    if(!lib)lib=dlopen(EGM_PHYSICAL_CAIRO,RTLD_NOW|RTLD_LOCAL|RTLD_DEEPBIND);
    if(!lib)abort();
    void *p=dlsym(lib,n);
    if(!p)abort();
    return p;
}
static unsigned axes,moves,lines,arcs,strokes,fills,paint,creates,windows,timers;
static unsigned starts,menus,menus_seen,draws,destroys,theme_queries;
static const int width=360,height=240;
static double stroke_lines[3][2];
static unsigned path_lines;
static int level,dark;
typedef struct { double r,g,b,a; } Color;
typedef int (*Draw)(void*,void*,void*);
typedef void (*Simple)(void*,void*);
static Draw draw;
static Simple destroy;
static void *draw_data,*destroy_data,*draw_widget;
static int widgets[20], used;
static void *new_widget(void) { if(used>=20)abort(); return &widgets[used++]; }
static void hex(const char *role,const char *text) {
    printf("%s:",role);
    for(const unsigned char *p=(const unsigned char*)text;*p;p++)printf("%02x",*p);
    putchar('\n');
}
void gdk_set_allowed_backends(const char *s){if(strcmp(s,"wayland"))abort();}
int gtk_init_check(void *a,void *b){
    (void)a;(void)b;
    const char *mode=getenv("EGM_TEST_STYLE");
    if(!mode || (strcmp(mode,"dark")&&strcmp(mode,"light")))abort();
    dark=strcmp(mode,"dark")==0;
    puts("fixture-gtk-init");return 1;
}
void *gtk_window_new(int k){if(k||windows++)abort();return new_widget();}
void gtk_window_set_title(void *w,const char *s){(void)w;hex("title",s);}
void gtk_window_set_default_size(void *w,int x,int y){(void)w;if(x!=width||y!=height)abort();}
void gtk_window_present(void *w){(void)w;abort();}
void *gtk_box_new(int o,int spacing){(void)o;(void)spacing;return new_widget();}
void gtk_box_pack_start(void *w,void *x,int e,int f,unsigned p){(void)w;(void)x;(void)e;(void)f;(void)p;}
void gtk_container_add(void *x,void *y){(void)x;(void)y;}
void gtk_container_set_border_width(void *x,unsigned b){(void)x;(void)b;}
void *gtk_label_new(const char *s){hex("caption",s);return new_widget();}
void gtk_label_set_text(void *x,const char *s){(void)x;(void)s;abort();}
void gtk_label_set_xalign(void *x,float f){(void)x;(void)f;}
void gtk_label_set_line_wrap(void *x,int b){(void)x;(void)b;}
void gtk_label_set_selectable(void *x,int b){(void)x;if(!b)abort();}
void *gtk_menu_bar_new(void){return new_widget();}
void *gtk_menu_new(void){return new_widget();}
void *gtk_menu_item_new_with_label(const char *s){menus_seen++;hex("menu",s);return new_widget();}
void gtk_menu_item_set_submenu(void *x,void *y){(void)x;(void)y;}
void gtk_menu_shell_append(void *x,void *y){(void)x;(void)y;}
void gtk_widget_show_all(void *w){(void)w;starts++;}
void *gtk_drawing_area_new(void){creates++;return new_widget();}
int gtk_widget_get_allocated_width(void *w){(void)w;return width;}
int gtk_widget_get_allocated_height(void *w){(void)w;return height;}
unsigned long g_signal_connect_data(void *w,const char *s,void *cb,void *data,void *free_cb,int flags){
    (void)free_cb;(void)flags;
    if(!strcmp(s,"draw")){if(draw)abort();draw=(Draw)cb;draw_data=data;draw_widget=w;}
    else if(!strcmp(s,"destroy")){if(destroy)abort();destroy=(Simple)cb;destroy_data=data;}
    else if(!strcmp(s,"activate")){menus++;}
    else abort();
    return 1;
}
unsigned g_timeout_add(unsigned a,void *b,void *c){(void)a;(void)b;(void)c;timers++;abort();}
int g_source_remove(unsigned a){(void)a;abort();}
unsigned gtk_main_level(void){return (unsigned)level;}
void gtk_main_quit(void){if(level!=1)abort();level=0;}
void *gtk_widget_get_style_context(void *x){return x;}
unsigned gtk_style_context_get_state(void *x){(void)x;return 0;}
void gtk_style_context_get_color(void *x,unsigned state,Color *col){
    (void)x;(void)state;theme_queries++;
    const double v=dark?.92:.08;
    *col=(Color){v,v,v,1};
}
int gtk_style_context_lookup_color(void *x,const char *name,Color *col){
    (void)x;
    if(strcmp(name,"theme_bg_color"))return 0;
    const double v=dark?.08:.94;
    *col=(Color){v,v,v,1};return 1;
}
void cairo_save(void *p){((void(*)(void*))sym("cairo_save"))(p);}
void cairo_restore(void *p){((void(*)(void*))sym("cairo_restore"))(p);}
void cairo_set_source_rgb(void *p,double r,double g,double b){((void(*)(void*,double,double,double))sym("cairo_set_source_rgb"))(p,r,g,b);}
void cairo_paint(void *p){paint++;((void(*)(void*))sym("cairo_paint"))(p);}
void cairo_set_line_width(void *p,double w){((void(*)(void*,double))sym("cairo_set_line_width"))(p,w);}
void cairo_set_dash(void *p,const double *d,int n,double v){((void(*)(void*,const double*,int,double))sym("cairo_set_dash"))(p,d,n,v);}
void cairo_new_path(void *p){path_lines=0;((void(*)(void*))sym("cairo_new_path"))(p);}
void cairo_move_to(void *p,double x,double y){
    moves++;
    if(x!=12||y!=12)abort();
    ((void(*)(void*,double,double))sym("cairo_move_to"))(p,x,y);
}
void cairo_line_to(void *p,double x,double y){
    lines++;
    if(path_lines>=2)abort();
    stroke_lines[path_lines][0]=x;stroke_lines[path_lines][1]=y;path_lines++;
    ((void(*)(void*,double,double))sym("cairo_line_to"))(p,x,y);
}
void cairo_arc(void *p,double x,double y,double r,double a,double b){
    arcs++;
    if(x<12||x>348||y<12||y>228||(r!=2.5&&r!=4.5))abort();
    printf("marker:%.10f:%.10f:%.1f\n",x,y,r);
    ((void(*)(void*,double,double,double,double,double))sym("cairo_arc"))(p,x,y,r,a,b);
}
void cairo_stroke(void *p){
    strokes++;
    if(path_lines){
        if(path_lines!=2||stroke_lines[0][0]!=12||stroke_lines[0][1]!=228||
            stroke_lines[1][0]!=348||stroke_lines[1][1]!=228||axes)abort();
        axes++;
    }
    ((void(*)(void*))sym("cairo_stroke"))(p);
}
void cairo_fill(void *p){if(path_lines)abort();fills++;((void(*)(void*))sym("cairo_fill"))(p);}
void gtk_main(void){
    if(level||starts!=1||!destroy||menus!=1||menus_seen!=2||windows!=1||timers)abort();
    level=1;
    if(draw){
        void *surface=((void*(*)(int,int,int))sym("cairo_image_surface_create"))(0,width,height);
        void *cr=((void*(*)(void*))sym("cairo_create"))(surface);
        if(!surface||!cr||draw(draw_widget,cr,draw_data)||
           ((int(*)(void*))sym("cairo_status"))(cr))abort();
        ((void(*)(void*))sym("cairo_surface_flush"))(surface);
        unsigned char *pixels=((unsigned char*(*)(void*))sym("cairo_image_surface_get_data"))(surface);
        unsigned background=dark?20:240;
        if(!pixels||pixels[0]!=background||pixels[1]!=background||pixels[2]!=background||pixels[3]!=255||!theme_queries)abort();
        ((void(*)(void*))sym("cairo_destroy"))(cr);
        ((void(*)(void*))sym("cairo_surface_destroy"))(surface);
        draws++;
    }
    if(creates!=draws)abort();
    destroy(&widgets[0],destroy_data);destroys++;
    if(level)abort();
    printf("witness:%s:%u:%u:%u:%u:%u:%u:%u:%u:%u:%u\n",
        dark?"dark":"light",draws,axes,moves,lines,arcs,strokes,fills,paint,destroys,timers);
    fflush(stdout);
}
