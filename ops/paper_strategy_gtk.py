"""Local GTK 3 presentation of the already verified, in-memory strategy browser plan."""
import ctypes as c
from itertools import count
import os
import re
import sys

from strategy_lifecycle import JournalBusy


def wayland_configured():
    address = os.environ.get("WAYLAND_DISPLAY", "")
    return (sys.platform == "linux" and address not in (".", "..") and
            re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", address) is not None and
            os.path.isabs(os.environ.get("XDG_RUNTIME_DIR", "")) and
            not os.environ.get("WAYLAND_SOCKET"))


# Linux x64 GValue has three aligned eight-byte slots. GObject owns their contents.
class GValue(c.Structure):
    _fields_ = [("storage", c.c_uint64 * 3)]


def display(plan, *, dark=False, switch=None):
    if not wayland_configured():
        print("Paper strategy browser needs a local Linux Wayland session for --gtk.", file=sys.stderr)
        return 3
    if dark and (os.uname().machine != "x86_64" or c.sizeof(c.c_size_t) != 8 or
                 c.sizeof(c.c_void_p) != 8 or c.sizeof(GValue) != 24 or c.alignment(GValue) != 8):
        print("App Dark requires the Linux x64 GTK 3 ABI.", file=sys.stderr)
        return 3
    try:
        gtk = Gtk(dark=dark, notices="queueNotices" in plan, switching=switch is not None)
    except (OSError, AttributeError):
        print("Paper strategy browser needs the GTK 3 native libraries.", file=sys.stderr)
        return 3
    gtk.gdk_set_allowed_backends(b"wayland")
    if not gtk.gtk_init_check(None, None):
        print("GTK could not open a local Wayland display for the paper strategy browser.", file=sys.stderr)
        return 3
    if dark and not gtk.request_dark():
        print("GTK could not verify the app-local dark preference.", file=sys.stderr)
        return 3
    Browser(gtk, plan, switch).run()
    return 0


class Gtk:
    def __init__(self, *, dark=False, notices=False, switching=False):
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
        if switching:
            signatures.extend([(gtk, "gtk_entry_new", p), (gtk, "gtk_entry_get_text", s, p),
                               (gtk, "gtk_entry_set_max_length", v, p, i)])
        if notices:
            signatures.append((gtk, "gtk_button_set_label", v, p, s))
        if dark:
            value, gtype = c.POINTER(GValue), c.c_size_t
            signatures.extend([
                (gtk, "gtk_settings_get_default", p),
                (gobj, "g_type_from_name", gtype, s),
                (gobj, "g_value_init", value, value, gtype),
                (gobj, "g_value_set_boolean", v, value, i),
                (gobj, "g_value_get_boolean", i, value),
                (gobj, "g_object_set_property", v, p, s, value),
                (gobj, "g_object_get_property", v, p, s, value),
                (gobj, "g_value_unset", v, value),
            ])
        for library, name, ret, *args in signatures:
            fun = getattr(library, name)
            fun.restype, fun.argtypes = ret, args
            setattr(self, name, fun)

    def request_dark(self):
        settings = self.gtk_settings_get_default()  # Borrowed.
        boolean = self.g_type_from_name(b"gboolean")
        if not settings or boolean != 20:  # G_TYPE_BOOLEAN
            return False
        value = GValue()
        ptr = c.byref(value)
        if not self.g_value_init(ptr, boolean):
            return False
        try:
            prop = b"gtk-application-prefer-dark-theme"
            self.g_value_set_boolean(ptr, 1)
            self.g_object_set_property(settings, prop, ptr)
            self.g_value_set_boolean(ptr, 0)
            self.g_object_get_property(settings, prop, ptr)
            return self.g_value_get_boolean(ptr) == 1
        finally:
            self.g_value_unset(ptr)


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
    def __init__(self, gtk, plan, switch):
        self.g = gtk
        self.switch = switch
        self.prompt = None
        self.checking = False
        self.prompt_actions = []
        self.prompt_closed = self.g.callback(self.close_prompt)
        self.actions = {}
        self.tokens = count(1)
        self.clicked = self.g.callback(self.dispatch)
        self.paper_closed = self.g.callback(self.close_paper)
        self.paper = self.detail = self.buffer = None
        # Tokens are owned by the list of controls that registered them.
        self.callbacks = []
        self.detail_closed = self.g.callback(self.close_detail)
        self.review = None
        self.review_callbacks = []
        self.review_closed = self.g.callback(self.close_review)
        self.notices_window = None
        self.reviewed_notices = set()
        self.notice_callbacks = []
        self.notices_closed = self.g.callback(self.close_notices)
        self.set_plan(plan)

    def set_plan(self, plan):
        self.plan = plan
        self.rows = {r["attemptId"]: r for r in plan["attempts"]}
        self.selected = plan["selectedAttemptId"]
        self.notice_index = 0
        self.reviewed_notices.clear()

    def dispatch(self, _widget, token):
        action = self.actions.get(token)
        if action is not None:
            action()

    def bind(self, widget, signal, action, callbacks=None):
        # A single session-owned C trampoline outlives every widget. A retired
        # token cannot address an action on a later plan, even if GTK reuses a pointer.
        token = next(self.tokens)
        (self.callbacks if callbacks is None else callbacks).append(token)
        self.actions[token] = action
        self.g.g_signal_connect_data(widget, signal, self.clicked, token, None, 0)

    def retire(self, tokens):
        for token in tokens:
            del self.actions[token]
        tokens.clear()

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

    def close_detail(self, widget, _data):
        if widget != self.detail:
            return
        self.detail = self.buffer = None

    def close_review(self, widget, _data):
        if widget != self.review:
            return
        self.review = None
        self.retire(self.review_callbacks)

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

    def notice_count_label(self):
        unread = len(self.plan["queueNotices"]) - len(self.reviewed_notices)
        return f"Queue notices ({unread} unread)".encode()

    def close_notices(self, widget, _data):
        if widget != self.notices_window:
            return
        self.notices_window = None
        self.retire(self.notice_callbacks)

    def show_notice(self, step=0, mark=False):
        entries = self.plan["queueNotices"]
        self.notice_index = max(0, min(len(entries) - 1, self.notice_index + step))
        entry = entries[self.notice_index]
        key = (entry["receiptSha256"], entry["cohortOrdinal"])
        if mark and key not in self.reviewed_notices:
            self.reviewed_notices.add(key)
            self.g.gtk_button_set_label(self.notice_opener, self.notice_count_label())
        state = "Reviewed" if key in self.reviewed_notices else "Unread"
        if entry["outcome"] == "evaluationFailed":
            outcome = f'Evaluation failure reported by receipt · {entry["recordedFailureReason"]}'
        else:
            outcome = "Evaluation deferred by queue capacity/backpressure"
        text = "\n".join([
            f"Notice {self.notice_index + 1} of {len(entries)} · {state}", outcome,
            f'Supplied receipt {entry["receiptOrdinal"]} · SHA-256 {entry["receiptSha256"]}',
            f'Physical cohort {entry["cohortOrdinal"]} ({entry["cohortId"]}) · seal SHA-256 {entry["sealSha256"]}',
        ])
        self.g.gtk_label_set_text(self.notice_card, text.encode())

    def open_notices(self):
        if self.notices_window is not None:
            self.g.gtk_window_present(self.notices_window)
            return
        self.notices_window = self.window(b"EGM | Queue Notices | OFFLINE", 720, 380)
        box = self.g.gtk_box_new(1, 8)
        self.g.gtk_container_add(self.notices_window, box)
        heading = self.g.gtk_label_new(b"Recorded outcomes from supplied historical receipts")
        self.g.gtk_box_pack_start(box, heading, 0, 0, 0)
        entries = self.plan["queueNotices"]
        self.notice_card = self.g.gtk_label_new(b"" if entries else b"No reported failures or capacity deferrals.")
        self.g.gtk_label_set_selectable(self.notice_card, 1)
        self.g.gtk_label_set_line_wrap(self.notice_card, 1)
        self.g.gtk_box_pack_start(box, self.notice_card, 1, 1, 0)
        if entries:
            self.show_notice()
            for label, action in ((b"Previous notice", lambda: self.show_notice(-1)),
                                  (b"Next notice", lambda: self.show_notice(1)),
                                  (b"Mark reviewed", lambda: self.show_notice(mark=True))):
                button = self.g.gtk_button_new_with_label(label)
                self.g.gtk_box_pack_start(box, button, 0, 0, 0)
                self.bind(button, b"clicked", action, self.notice_callbacks)
        self.g.g_signal_connect_data(self.notices_window, b"destroy", self.notices_closed, None, None, 0)
        self.g.gtk_widget_show_all(self.notices_window)

    def close_prompt(self, widget, _data):
        if widget == self.prompt:
            self.prompt = self.filename = self.digest = self.feedback = None
            self.retire(self.prompt_actions)

    def ask_switch(self):
        if self.prompt is not None:
            self.g.gtk_window_present(self.prompt)
            return
        self.prompt = self.window(b"EGM | Open saved review | OFFLINE", 550, 240)
        box = self.g.gtk_box_new(1, 8)
        self.g.gtk_container_add(self.prompt, box)

        def entry(label, limit):
            self.g.gtk_box_pack_start(box, self.g.gtk_label_new(label), 0, 0, 0)
            widget = self.g.gtk_entry_new()
            # Leave room for an invalid overlength value, so truncation cannot turn it valid.
            self.g.gtk_entry_set_max_length(widget, limit + 1)
            self.g.gtk_box_pack_start(box, widget, 0, 0, 0)
            return widget

        self.filename = entry(b"Review filename in this folder", 128)
        self.digest = entry(b"Separately retained review SHA-256", 64)
        self.feedback = self.g.gtk_label_new(b"")
        self.g.gtk_box_pack_start(box, self.feedback, 0, 0, 0)
        for label, action in ((b"Open review", self.submit_switch),
                              (b"Cancel", lambda: self.g.gtk_widget_destroy(self.prompt))):
            button = self.g.gtk_button_new_with_label(label)
            self.g.gtk_box_pack_start(box, button, 0, 0, 0)
            self.bind(button, b"clicked", action, self.prompt_actions)
        self.g.g_signal_connect_data(self.prompt, b"destroy", self.prompt_closed, None, None, 0)
        self.g.gtk_widget_show_all(self.prompt)

    def submit_switch(self):
        if self.checking:
            return
        self.checking = True
        try:
            try:
                name = self.g.gtk_entry_get_text(self.filename).decode("ascii")
                pin = self.g.gtk_entry_get_text(self.digest).decode("ascii")
                plan = self.switch(name, pin)
            except JournalBusy:
                self.g.gtk_label_set_text(self.feedback, b"This review's journal is busy. Try again.")
                return
            except Exception:
                # ctypes signal callbacks have no Python caller to receive validation or IO errors.
                self.g.gtk_label_set_text(self.feedback, b"Could not verify this saved review. Check the filename, digest and inputs.")
                return
            self.close_children()
            self.retire(self.callbacks)
            self.g.gtk_widget_destroy(self.content)
            self.set_plan(plan)
            self.render()
        finally:
            self.checking = False

    def close_children(self):
        if self.prompt is not None:
            self.g.gtk_widget_destroy(self.prompt)
        if self.notices_window is not None:
            self.g.gtk_widget_destroy(self.notices_window)
        if self.review is not None:
            self.g.gtk_widget_destroy(self.review)
        if self.detail is not None:
            self.g.gtk_widget_destroy(self.detail)

    def close_paper(self, _widget, _data):
        self.close_children()
        self.retire(self.callbacks)
        self.g.gtk_main_quit()

    def run(self):
        self.paper = self.window(b"EGM | Paper Strategies | OFFLINE", 680, 500)
        self.g.g_signal_connect_data(self.paper, b"destroy", self.paper_closed, None, None, 0)
        self.render()
        self.g.gtk_main()

    def render(self):
        box = self.content = self.g.gtk_box_new(1, 8)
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
        if self.switch is not None:
            button = self.g.gtk_button_new_with_label(b"Open another saved review...")
            self.g.gtk_box_pack_start(box, button, 0, 0, 0)
            self.bind(button, b"clicked", self.ask_switch)
        if "unresolvedSessions" in self.plan:
            review = self.g.gtk_button_new_with_label(b"Review unresolved sessions")
            self.g.gtk_box_pack_start(box, review, 0, 0, 0)
            self.bind(review, b"clicked", self.open_review)
        if "queueNotices" in self.plan:
            self.notice_opener = self.g.gtk_button_new_with_label(self.notice_count_label())
            self.g.gtk_box_pack_start(box, self.notice_opener, 0, 0, 0)
            self.bind(self.notice_opener, b"clicked", self.open_notices)
        self.g.gtk_widget_show_all(self.paper)
        self.select(self.selected)
