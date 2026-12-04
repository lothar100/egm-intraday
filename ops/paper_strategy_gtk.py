"""Local GTK 3 presentation of the already verified, in-memory strategy browser plan."""
import ctypes as c
import os
import re
import sys


def wayland_configured():
    address = os.environ.get("WAYLAND_DISPLAY", "")
    return (sys.platform == "linux" and address not in (".", "..") and
            re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", address) is not None and
            os.path.isabs(os.environ.get("XDG_RUNTIME_DIR", "")) and
            not os.environ.get("WAYLAND_SOCKET"))


def display(plan):
    if not wayland_configured():
        print("Paper strategy browser needs a local Linux Wayland session for --gtk.", file=sys.stderr)
        return 3
    try:
        gtk = Gtk()
    except (OSError, AttributeError):
        print("Paper strategy browser needs the GTK 3 native libraries.", file=sys.stderr)
        return 3
    gtk.gdk_set_allowed_backends(b"wayland")
    if not gtk.gtk_init_check(None, None):
        print("GTK could not open a local Wayland display for the paper strategy browser.", file=sys.stderr)
        return 3
    Browser(gtk, plan).run()
    return 0


class Gtk:
    def __init__(self):
        p, i, u, s, v = c.c_void_p, c.c_int, c.c_uint, c.c_char_p, None
        self.callback = c.CFUNCTYPE(None, p, p)
        gtk = c.CDLL("libgtk-3.so.0")
        gdk = c.CDLL("libgdk-3.so.0")
        gobj = c.CDLL("libgobject-2.0.so.0")
        signatures = [
            (gdk, "gdk_set_allowed_backends", v, s),
            (gobj, "g_signal_connect_data", c.c_ulong, p, s, self.callback, p, p, i),
            (gtk, "gtk_init_check", i, p, p), (gtk, "gtk_main", v), (gtk, "gtk_main_quit", v),
            (gtk, "gtk_window_new", p, i), (gtk, "gtk_window_set_title", v, p, s),
            (gtk, "gtk_window_set_default_size", v, p, i, i), (gtk, "gtk_window_present", v, p),
            (gtk, "gtk_widget_show_all", v, p), (gtk, "gtk_widget_destroy", v, p),
            (gtk, "gtk_box_new", p, i, i), (gtk, "gtk_box_pack_start", v, p, p, i, i, u),
            (gtk, "gtk_container_add", v, p, p), (gtk, "gtk_container_set_border_width", v, p, u),
            (gtk, "gtk_label_new", p, s), (gtk, "gtk_label_set_line_wrap", v, p, i),
            (gtk, "gtk_label_set_selectable", v, p, i), (gtk, "gtk_label_set_text", v, p, s),
            (gtk, "gtk_button_new_with_label", p, s), (gtk, "gtk_scrolled_window_new", p, p, p),
            (gtk, "gtk_text_view_new", p), (gtk, "gtk_text_view_set_editable", v, p, i),
            (gtk, "gtk_text_view_set_cursor_visible", v, p, i), (gtk, "gtk_text_view_set_wrap_mode", v, p, i),
            (gtk, "gtk_text_view_get_buffer", p, p), (gtk, "gtk_text_buffer_set_text", v, p, s, i),
        ]
        for library, name, ret, *args in signatures:
            fun = getattr(library, name)
            fun.restype, fun.argtypes = ret, args
            setattr(self, name, fun)


def attempt_button_label(row):
    comparison = row.get("parentComparison")
    if comparison is None:
        return row["title"]
    name = row["title"].partition(" | ")[0]
    status = comparison["status"]
    if status == "compared":
        counts = [f'{split["split"].title()} {split["paired"]}/{split["total"]}' for split in comparison["splits"]]
        label = f"Sessions resolved on both sides: {' · '.join(counts)} (pinned roster)"
    elif status == "root":
        label = "Root · no parent"
    elif status == "rejected":
        label = f'Rejected · {comparison["reason"]}'
    elif status == "skipped":
        label = f'{comparison["role"].title()} skipped as sealed'
    elif status == "noAttachment":
        label = "No evaluation ledger attached"
    elif status == "missingResult":
        label = f'No recorded {comparison["role"]} result'
    else:
        raise ValueError("Unknown parent comparison status")
    return f"{name} | {label}"


def session_evidence(entry):
    owner = entry["journalAttemptId"]
    if owner is None:
        owner = ("Multiple exact-version attempts" if entry["ownerStatus"] == "ambiguous"
                 else "No exact-version attempt")
    return "\n".join([
        f'Unresolved · {entry["split"]} / {entry["sessionId"]} · {entry["remainingUnits"]} units remaining',
        f'Receipt {entry["receiptOrdinal"]} · SHA-256 {entry["receiptSha256"]}',
        f'Cohort {entry["cohortOrdinal"]} ({entry["cohortId"]}) · seal SHA-256 {entry["sealSha256"]}',
        f'Receipt attempt {entry["receiptAttemptOrdinal"]} · ID {entry["receiptAttemptId"]}',
        f'Current journal attempt ID: {owner}',
        f'Version SHA-256: {entry["versionSha256"]} · session record {entry["sessionOrdinal"]}',
    ])


class Browser:
    def __init__(self, gtk, plan):
        self.g = gtk
        self.plan = plan
        self.rows = {r["attemptId"]: r for r in plan["attempts"]}
        self.paper = self.detail = self.buffer = None
        # Keep C trampolines alive throughout gtk_main. Reopened Details share one destroy callback.
        self.callbacks = []
        self.detail_closed = self.g.callback(self.close_detail)
        self.review = None
        self.review_callbacks = []
        self.review_closed = self.g.callback(self.close_review)
        self.selected = plan["selectedAttemptId"]

    def bind(self, widget, signal, action, callbacks=None):
        fn = self.g.callback(lambda *_: action())
        keep = self.callbacks if callbacks is None else callbacks
        keep.append(fn)
        self.g.g_signal_connect_data(widget, signal, fn, None, None, 0)

    def window(self, title, width, height):
        w = self.g.gtk_window_new(0)
        self.g.gtk_window_set_title(w, title)
        self.g.gtk_window_set_default_size(w, width, height)
        self.g.gtk_container_set_border_width(w, 10)
        return w

    def select(self, key, occurrence=None):
        self.selected = key
        row = self.rows[key]
        self.g.gtk_label_set_text(self.selection, f'Selected: {row["title"]}'.encode())
        new = self.detail is None
        if new:
            self.detail = self.window(b"EGM | Strategy Detail | OFFLINE", 700, 540)
            scroller = self.g.gtk_scrolled_window_new(None, None)
            view = self.g.gtk_text_view_new()
            self.g.gtk_text_view_set_editable(view, 0)
            self.g.gtk_text_view_set_cursor_visible(view, 0)
            self.g.gtk_text_view_set_wrap_mode(view, 3)  # GTK_WRAP_WORD_CHAR
            self.g.gtk_container_add(scroller, view)
            self.g.gtk_container_add(self.detail, scroller)
            self.buffer = self.g.gtk_text_view_get_buffer(view)
            self.g.g_signal_connect_data(self.detail, b"destroy", self.detail_closed, None, None, 0)
        body = row["detail"]
        if occurrence is not None:
            body = session_evidence(occurrence) + "\n\n" + body
        self.g.gtk_text_buffer_set_text(self.buffer, body.encode(), -1)
        if new:
            self.g.gtk_widget_show_all(self.detail)
        else:
            self.g.gtk_window_present(self.detail)

    def close_detail(self, *_unused):
        self.detail = self.buffer = None

    def close_review(self, *_unused):
        self.review = None
        self.review_callbacks.clear()

    def open_review(self):
        if self.review is not None:
            self.g.gtk_window_present(self.review)
            return
        self.review = self.window(b"EGM | Unresolved Sessions | OFFLINE", 720, 520)
        scroller = self.g.gtk_scrolled_window_new(None, None)
        items = self.g.gtk_box_new(1, 8)
        self.g.gtk_container_add(scroller, items)
        self.g.gtk_container_add(self.review, scroller)
        entries = self.plan["unresolvedSessions"]
        if not entries:
            label = self.g.gtk_label_new(b"No unresolved scored sessions in the supplied receipts.")
            self.g.gtk_box_pack_start(items, label, 0, 0, 0)
        for entry in entries:
            label = self.g.gtk_label_new(session_evidence(entry).encode())
            self.g.gtk_label_set_line_wrap(label, 1)
            self.g.gtk_label_set_selectable(label, 1)
            self.g.gtk_box_pack_start(items, label, 0, 0, 0)
            if entry["journalAttemptId"] is not None:
                button = self.g.gtk_button_new_with_label(b"Open owning Strategy Detail")
                self.g.gtk_box_pack_start(items, button, 0, 0, 0)
                self.bind(button, b"clicked", lambda e=entry: self.select(e["journalAttemptId"], e),
                          self.review_callbacks)
        self.g.g_signal_connect_data(self.review, b"destroy", self.review_closed, None, None, 0)
        self.g.gtk_widget_show_all(self.review)

    def close_paper(self):
        if self.review is not None:
            self.g.gtk_widget_destroy(self.review)
        if self.detail is not None:
            self.g.gtk_widget_destroy(self.detail)
        self.g.gtk_main_quit()

    def run(self):
        self.paper = self.window(b"EGM | Paper Strategies | OFFLINE", 680, 500)
        box = self.g.gtk_box_new(1, 8)
        self.g.gtk_container_add(self.paper, box)
        warning = self.plan["scope"] + "\nCurrent head at open: " + self.plan["headSha256"]
        if "parentComparison" in self.rows[self.selected]:
            warning += "\nSelect an attempt to compare it with its recorded parent in Strategy Detail."
        heading = self.g.gtk_label_new(warning.encode())
        self.g.gtk_label_set_line_wrap(heading, 1)
        self.g.gtk_label_set_selectable(heading, 1)
        self.g.gtk_box_pack_start(box, heading, 0, 0, 0)
        self.selection = self.g.gtk_label_new(b"")
        self.g.gtk_box_pack_start(box, self.selection, 0, 0, 0)
        scroller = self.g.gtk_scrolled_window_new(None, None)
        items = self.g.gtk_box_new(1, 4)
        self.g.gtk_container_add(scroller, items)
        self.g.gtk_box_pack_start(box, scroller, 1, 1, 0)
        for key, row in self.rows.items():
            button = self.g.gtk_button_new_with_label(attempt_button_label(row).encode())
            self.g.gtk_box_pack_start(items, button, 0, 0, 0)
            self.bind(button, b"clicked", lambda k=key: self.select(k))
        if "unresolvedSessions" in self.plan:
            review = self.g.gtk_button_new_with_label(b"Review unresolved sessions")
            self.g.gtk_box_pack_start(box, review, 0, 0, 0)
            self.bind(review, b"clicked", self.open_review)
        self.bind(self.paper, b"destroy", self.close_paper)
        self.g.gtk_widget_show_all(self.paper)
        self.select(self.selected)
        self.g.gtk_main()
