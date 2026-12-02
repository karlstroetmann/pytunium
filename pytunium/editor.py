"""
The editor of the program column: a Text widget with line numbers and
breakpoints in a gutter, syntax highlighting, completion (Ctrl+Tab), a bar for
finding text and going to a line, and the usual keys of an editor (see
keys.py for the list that F1 shows).

The editor knows nothing about the simulation: it reports every change of the
text to the application (on_change), which decides whether the program must
be assembled again.  The parts that do not need Tkinter are in editing.py.

Breakpoints are marks in the text, so that they move with their lines when
lines are inserted or deleted above them.
"""

import tkinter as tk
from contextlib import contextmanager
from tkinter import ttk

from . import editing

SYNTAX_TAGS = ("directive", "comment", "string", "insn", "labeltxt")


def _line(index):
    return int(str(index).split(".")[0])


def _col(index):
    return int(str(index).split(".")[1])


class Editor(ttk.Frame):
    def __init__(self, master, font, colors, on_change=None, on_escape=None,
                 on_focus=None, on_message=None):
        super().__init__(master)
        self.font = font
        self.C = colors
        self.on_change = on_change or (lambda: None)
        self.on_escape = on_escape or (lambda: None)
        self.on_focus = on_focus or (lambda focused: None)
        self.on_message = on_message or (lambda text: None)
        ws = self.tk.call("tk", "windowingsystem")
        self.aqua, self.x11, self.win32 = ws == "aqua", ws == "x11", ws == "win32"
        self.bp_lines = set()       # the lines with a breakpoint
        self._bp_marks = set()      # the names of the marks of the breakpoints
        self._bp_count = 0
        self._change_job = None
        self._gutter_job = None
        self._found = []            # the beginnings of the occurrences found
        self.find_mode = None       # "find" or "line" while the bar is shown
        self.find_origin = "1.0"
        self._build()
        self.popup = _Popup(self)
        self._bind_keys()

    # -- construction ---------------------------------------------------------

    def _build(self):
        C = self.C
        self.gutter = tk.Canvas(self, bg=C["src_bg"], highlightthickness=0, borderwidth=0,
                                width=40, takefocus=0)
        self.text = t = tk.Text(
            self, wrap="none", font=self.font, bg=C["src_bg"], fg=C["text"],
            insertbackground=C["text"], insertwidth=2, cursor="xterm", borderwidth=0,
            highlightthickness=2, highlightcolor=C["lv"], highlightbackground=C["src_bg"],
            padx=6, pady=6, width=44, spacing1=1, spacing3=1,
            undo=True, autoseparators=True, maxundo=-1,
            selectbackground="#cfe0f7", inactiveselectbackground="#cfe0f7")
        self.ys = ttk.Scrollbar(self, orient="vertical", command=t.yview)
        xs = ttk.Scrollbar(self, orient="horizontal", command=t.xview)
        t.configure(yscrollcommand=self._yscroll, xscrollcommand=xs.set)
        self.gutter.grid(row=0, column=0, sticky="ns")
        t.grid(row=0, column=1, sticky="nsew")
        self.ys.grid(row=0, column=2, sticky="ns")
        xs.grid(row=1, column=1, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)
        for tag in SYNTAX_TAGS:
            t.tag_configure(tag, foreground=C[tag])
        t.tag_configure("errline", background=C["errline"])
        t.tag_configure("previous", background=C["previous"])
        t.tag_configure("current", background=C["current"])
        t.tag_configure("found", background=C["found"])
        t.tag_raise("sel")
        self._build_findbar()

    def _build_findbar(self):
        bar = self.findbar = ttk.Frame(self, padding=(6, 4, 4, 4))
        self.find_label = ttk.Label(bar, text="Find")
        self.find_label.pack(side="left", padx=(0, 6))
        self.find_var = tk.StringVar()
        self.find_entry = e = ttk.Entry(bar, textvariable=self.find_var, font=self.font,
                                        width=14)
        e.pack(side="left", fill="x", expand=True)
        self.find_info = ttk.Label(bar, style="Status.TLabel")
        self.find_info.pack(side="left", padx=6)
        ttk.Button(bar, text="✕", width=2, command=self.close_find,
                   takefocus=0).pack(side="right")
        self.b_next = ttk.Button(bar, text="↓", width=2, takefocus=0,
                                 command=lambda: self.find_next(1))
        self.b_next.pack(side="right")
        self.b_prev = ttk.Button(bar, text="↑", width=2, takefocus=0,
                                 command=lambda: self.find_next(-1))
        self.b_prev.pack(side="right")
        mod = "Command" if self.aqua else "Control"
        e.bind("<Return>", lambda ev: self._find_return(1))
        e.bind("<KP_Enter>", lambda ev: self._find_return(1))
        e.bind("<Shift-Return>", lambda ev: self._find_return(-1))
        e.bind("<Escape>", lambda ev: self.close_find() or "break")
        e.bind("<%s-g>" % mod, lambda ev: self.find_next(1))
        e.bind("<%s-G>" % mod, lambda ev: self.find_next(-1))
        e.bind("<%s-f>" % mod, lambda ev: self.open_find())
        e.bind("<%s-l>" % mod, lambda ev: self.open_goto())
        self.find_var.trace_add("write", lambda *args: self._find_changed())

    def _bind_keys(self):
        t = self.text
        t.bind("<<Modified>>", self._on_modified)
        t.bind("<Configure>", lambda e: self.draw_gutter())
        t.bind("<FocusIn>", lambda e: self.on_focus(True))
        t.bind("<FocusOut>", self._focus_out)
        t.bind("<Button-1>", lambda e: self.popup.close(), add="+")
        t.bind("<KeyRelease>", lambda e: self.popup.refilter())
        self.gutter.bind("<Button-1>", self._gutter_click)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.gutter.bind(seq, self._gutter_wheel)

        mod = "Command" if self.aqua else "Control"
        alt = "Option" if self.aqua else "Alt"
        keys = {
            "<Tab>": self._tab,
            "<Shift-Tab>": self._shift_tab,
            "<Control-Tab>": self._complete,
            "<Return>": self._return,
            "<KP_Enter>": self._return,
            "<BackSpace>": self._backspace,
            "<Escape>": self._escape,
            "<Up>": lambda e: self._popup_key(-1),
            "<Down>": lambda e: self._popup_key(1),
            "<Prior>": lambda e: self._popup_key(-(_Popup.MAX_ROWS - 1)),
            "<Next>": lambda e: self._popup_key(_Popup.MAX_ROWS - 1),
            "<F9>": self._toggle_breakpoint_here,
            "<%s-slash>" % mod: self._toggle_comment,
            "<%s-numbersign>" % mod: self._toggle_comment,     # German keyboards
            "<%s-d>" % mod: self._duplicate,
            "<%s-K>" % mod: self._delete_lines,
            "<%s-Up>" % alt: lambda e: self._move_lines(-1),
            "<%s-Down>" % alt: lambda e: self._move_lines(1),
            "<%s-f>" % mod: lambda e: self.open_find(),
            "<%s-g>" % mod: lambda e: self.find_next(1),
            "<%s-G>" % mod: lambda e: self.find_next(-1),
            "<%s-l>" % mod: lambda e: self.open_goto(),
        }
        if self.aqua:
            keys.update({
                "<Command-Up>": lambda e: self._move_cursor("1.0"),
                "<Command-Down>": lambda e: self._move_cursor("end-1c"),
                "<Shift-Command-Up>": lambda e: self._select_to("1.0"),
                "<Shift-Command-Down>": lambda e: self._select_to("end-1c"),
                "<Command-BackSpace>": self._delete_line_before,
                "<Option-BackSpace>": self._delete_word_before,
                "<Option-Delete>": self._delete_word_after,
            })
        else:
            keys.update({
                "<Control-space>": self._complete,
                "<Control-a>": self._select_all,
                "<Control-y>": self._redo,
                "<Control-Z>": self._redo,
                "<Control-BackSpace>": self._delete_word_before,
                "<Control-Delete>": self._delete_word_after,
            })
        for seq, func in keys.items():
            t.bind(seq, func)
        if self.x11:
            try:
                t.bind("<ISO_Left_Tab>", self._shift_tab)
            except tk.TclError:
                pass

    # -- the text -----------------------------------------------------------------

    def get_text(self):
        return self.text.get("1.0", "end-1c")

    def line_text(self, line):
        return self.text.get("%d.0" % line, "%d.end" % line)

    def line_count(self):
        return _line(self.text.index("end-1c"))

    def set_text(self, text):
        """Shows a new text: forgets the undo history and the breakpoints."""
        t = self.text
        self.popup.close()
        t.delete("1.0", "end")
        t.insert("1.0", text)
        t.edit_reset()
        t.edit_modified(False)
        t.mark_set("insert", "1.0")
        t.yview_moveto(0)
        self.set_breakpoints(())
        self.highlight_syntax()

    def replace_text(self, text):
        """Shows a new version of the text (e.g. changed by another editor) and
        keeps the position of the cursor, the visible part and the
        breakpoints."""
        t = self.text
        insert, top, bps = t.index("insert"), t.yview()[0], set(self.bp_lines)
        self.set_text(text)
        t.mark_set("insert", insert)
        t.yview_moveto(top)
        self.set_breakpoints(b for b in bps if b <= self.line_count())

    def focus_text(self):
        self.text.focus_set()

    def goto_line(self, line, focus=True):
        """Puts the cursor at the beginning of the text of the line."""
        t = self.text
        line = max(1, min(line, self.line_count()))
        t.tag_remove("sel", "1.0", "end")
        t.mark_set("insert", "%d.%d" % (line, len(editing.leading(self.line_text(line)))))
        t.see("insert")
        if focus:
            t.focus_set()

    def _on_modified(self, event=None):
        if not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        if self._change_job is None:
            self._change_job = self.after_idle(self._changed)

    def _changed(self):
        self._change_job = None
        self.highlight_syntax()
        self._update_breakpoints()
        self.draw_gutter()
        self.on_change()

    def highlight_syntax(self):
        t = self.text
        ranges = {tag: [] for tag in SYNTAX_TAGS}
        for i, line in enumerate(self.get_text().split("\n"), start=1):
            for s, e, tag in editing.highlight_spans(line):
                ranges[tag] += ["%d.%d" % (i, s), "%d.%d" % (i, e)]
        for tag, indices in ranges.items():
            t.tag_remove(tag, "1.0", "end")
            if indices:
                t.tag_add(tag, *indices)

    def mark_error_lines(self, lines):
        t = self.text
        t.tag_remove("errline", "1.0", "end")
        for line in lines:
            t.tag_add("errline", "%d.0" % line, "%d.0+1l" % line)
        self.draw_gutter()

    def font_changed(self):
        self.popup.close()
        self.draw_gutter()

    @contextmanager
    def _undo_group(self):
        """Makes the changes inside the with statement one step of Undo."""
        t = self.text
        t.configure(autoseparators=False)
        t.edit_separator()
        try:
            yield
        finally:
            t.edit_separator()
            t.configure(autoseparators=True)

    # -- gutter and breakpoints -----------------------------------------------------

    def _yscroll(self, first, last):
        self.ys.set(first, last)
        self.draw_gutter()
        if self.popup.visible:
            self.after_idle(self.popup.reposition)

    def draw_gutter(self):
        if self._gutter_job is None:
            self._gutter_job = self.after_idle(self._draw_gutter)

    def _draw_gutter(self):
        self._gutter_job = None
        g, t, C = self.gutter, self.text, self.C
        last = self.line_count()
        width = self.font.measure("● %s " % ("0" * max(3, len(str(last))))) + 6
        if int(g.cget("width")) != width:
            g.configure(width=width)
        g.delete("all")
        line = _line(t.index("@0,0"))
        while line <= last:
            info = t.dlineinfo("%d.0" % line)
            if info is None:
                break
            y, h = info[1], info[3]
            names = t.tag_names("%d.0" % line)
            for tag in ("current", "previous", "errline"):
                if tag in names:
                    g.create_rectangle(0, y, width, y + h, fill=C[tag], width=0)
                    break
            ym = y + h / 2
            if line in self.bp_lines:
                g.create_text(4, ym, text="●", anchor="w", font=self.font, fill=C["bp"])
            g.create_text(width - 4, ym, text=str(line), anchor="e", font=self.font,
                          fill=C["dim"] if "current" in names else C["faint"])
            line += 1

    def _gutter_click(self, event):
        t = self.text
        line = _line(t.index("@0,%d" % event.y))
        info = t.dlineinfo("%d.0" % line)
        if info is not None and info[1] <= event.y < info[1] + info[3]:
            self.toggle_breakpoint(line)

    def _gutter_wheel(self, event):
        if event.num in (4, 5):
            units = -3 if event.num == 4 else 3
        elif self.win32:
            units = -4 * event.delta // 120
        else:
            units = -event.delta
        self.text.yview_scroll(units or (-1 if event.delta > 0 else 1), "units")
        return "break"

    def toggle_breakpoint(self, line):
        if line in self.bp_lines:
            self.set_breakpoints(self.bp_lines - {line})
        elif editing.is_instruction_line(self.line_text(line)):
            self.set_breakpoints(self.bp_lines | {line})
        else:
            self.bell()
            self.on_message("Breakpoints can only be set on lines with an instruction.")

    def set_breakpoints(self, lines):
        t = self.text
        for m in self._bp_marks:
            t.mark_unset(m)
        self._bp_marks = set()
        for line in lines:
            self._bp_count += 1
            name = "bp%d" % self._bp_count
            t.mark_set(name, "%d.0" % line)
            t.mark_gravity(name, "right")
            self._bp_marks.add(name)
        self._update_breakpoints()
        self.draw_gutter()

    def retain_breakpoints(self, valid):
        """Removes the breakpoints that are not on one of the valid lines."""
        self.set_breakpoints(self.bp_lines & set(valid))

    def _update_breakpoints(self):
        """Computes the lines of the breakpoints from their marks; two
        breakpoints that have come into one line become one."""
        lines = set()
        for m in sorted(self._bp_marks):
            line = _line(self.text.index(m))
            if line in lines:
                self.text.mark_unset(m)
                self._bp_marks.discard(m)
            lines.add(line)
        self.bp_lines = lines

    def _toggle_breakpoint_here(self, event=None):
        self.toggle_breakpoint(_line(self.text.index("insert")))
        return "break"

    # -- focus and messages -----------------------------------------------------------

    def _focus_out(self, event=None):
        self.popup.close()
        self.on_focus(False)

    def show_hint(self, c):
        if c.detail or c.hint:
            self.on_message("%s%s%s" % (c.label, "  " + c.detail if c.detail else "",
                                        ":  " + c.hint if c.hint else ""))

    # -- keys -----------------------------------------------------------------------

    def _popup_key(self, delta):
        if self.popup.visible:
            self.popup.move(delta)
            return "break"
        return None

    def _escape(self, event=None):
        if self.popup.visible:
            self.popup.close()
            return "break"
        if self.find_mode:
            self.close_find()
            return "break"
        self.on_escape()
        return None

    def _complete(self, event=None):
        """Ctrl+Tab: completes the word before the cursor as far as possible
        and shows a list if several completions fit."""
        if self.popup.visible:
            self.popup.accept()
            return "break"
        t = self.text
        t.tag_remove("sel", "1.0", "end")
        row, col = _line(t.index("insert")), _col(t.index("insert"))
        lines = self.get_text().split("\n")
        comp = editing.complete(lines, row - 1, col)
        if comp is None or not comp.candidates:
            self.bell()
            self.on_message("Nothing can be completed here." if comp is None else
                            "No completion fits the text before the cursor.")
            return "break"
        typed = lines[row - 1][comp.start:col]
        common = comp.common_prefix()
        if len(common) > len(typed):
            with self._undo_group():
                t.insert("insert", common[len(typed):])
            t.see("insert")
        if len(comp.candidates) == 1:
            self.show_hint(comp.candidates[0])
        else:
            self.popup.open("%d.%d" % (row, comp.start), comp.candidates)
        return "break"

    def _tab(self, event=None):
        if self.popup.visible:
            self.popup.accept()
            return "break"
        t = self.text
        sel = t.tag_ranges("sel")
        if sel and _line(t.index(sel[0])) != _line(t.index(sel[1])):
            self._indent(1)
            return "break"
        with self._undo_group():
            if sel:
                t.delete("sel.first", "sel.last")
            before = t.get("insert linestart", "insert")
            t.insert("insert", " " * editing.spaces_to_tab_stop(editing.visual_column(before)))
        t.see("insert")
        return "break"

    def _shift_tab(self, event=None):
        self.popup.close()
        self._indent(-1)
        return "break"

    def _indent(self, direction):
        t = self.text
        sel = t.tag_ranges("sel")
        first, last = self._selected_lines()
        whole = sel and _col(t.index(sel[1])) == 0
        old = [self.line_text(n) for n in range(first, last + 1)]
        new = editing.indent_lines(old) if direction > 0 else editing.unindent_lines(old)
        self._apply_line_edits(first, old, new)
        if sel:
            t.tag_remove("sel", "1.0", "end")
            t.tag_add("sel", "%d.0" % first, "%d.0" % (last + 1) if whole else "%d.end" % last)

    def _return(self, event=None):
        if self.popup.visible:
            self.popup.accept()
            return "break"
        t = self.text
        with self._undo_group():
            if t.tag_ranges("sel") and t.compare("sel.first", "<=", "insert") \
                    and t.compare("insert", "<=", "sel.last"):
                t.delete("sel.first", "sel.last")
            before = t.get("insert linestart", "insert")
            indent = editing.newline_indent(before)
            trailing = len(before) - len(before.rstrip(" \t"))
            if trailing:
                t.delete("insert-%dc" % trailing, "insert")
            after = t.get("insert", "insert lineend")
            blanks = len(editing.leading(after))
            if blanks:
                t.delete("insert", "insert+%dc" % blanks)
            t.insert("insert", "\n" + indent)
        t.see("insert")
        return "break"

    def _backspace(self, event=None):
        """In the indentation, Backspace deletes back to the previous tab
        stop."""
        t = self.text
        if t.tag_ranges("sel"):
            return None
        before = t.get("insert linestart", "insert")
        if before and not before.strip(" "):
            n = (len(before) - 1) % editing.INDENT_WIDTH + 1
            t.delete("insert-%dc" % n, "insert")
            t.see("insert")
            return "break"
        return None

    def _selected_lines(self):
        """The first and the last line of the selection, or the line of the
        cursor."""
        t = self.text
        sel = t.tag_ranges("sel")
        if sel:
            first, end = t.index(sel[0]), t.index(sel[1])
            last = _line(end)
            if _col(end) == 0 and last > _line(first):
                last -= 1
            return _line(first), last
        line = _line(t.index("insert"))
        return line, line

    def _apply_line_edits(self, first, old, new):
        """Changes the lines first, first+1, ... from old to new by replacing
        only the part of each line that differs, so that the breakpoints and
        the cursor stay where they are."""
        t = self.text
        with self._undo_group():
            for i, (a, b) in enumerate(zip(old, new)):
                if a == b:
                    continue
                p = 0
                while p < min(len(a), len(b)) and a[p] == b[p]:
                    p += 1
                s = 0
                while s < min(len(a), len(b)) - p and a[-1 - s] == b[-1 - s]:
                    s += 1
                line = first + i
                t.delete("%d.%d" % (line, p), "%d.%d" % (line, len(a) - s))
                t.insert("%d.%d" % (line, p), b[p:len(b) - s])

    def _toggle_comment(self, event=None):
        first, last = self._selected_lines()
        old = [self.line_text(n) for n in range(first, last + 1)]
        self._apply_line_edits(first, old, editing.toggle_comment(old))
        return "break"

    def _shift_selection(self, insert, sel, delta):
        t = self.text

        def shift(index):
            return "%d.%d" % (_line(index) + delta, _col(index))
        t.tag_remove("sel", "1.0", "end")
        if sel:
            t.tag_add("sel", shift(sel[0]), shift(sel[1]))
        t.mark_set("insert", shift(insert))
        t.see("insert")

    def _duplicate(self, event=None):
        self.popup.close()
        t = self.text
        first, last = self._selected_lines()
        insert, sel = t.index("insert"), [t.index(i) for i in t.tag_ranges("sel")]
        with self._undo_group():
            t.insert("%d.end" % last, "\n" + t.get("%d.0" % first, "%d.end" % last))
        self._shift_selection(insert, sel, last - first + 1)
        return "break"

    def _delete_lines(self, event=None):
        self.popup.close()
        t = self.text
        first, last = self._selected_lines()
        self.set_breakpoints({b for b in self.bp_lines if not first <= b <= last})
        with self._undo_group():
            if last < self.line_count():
                t.delete("%d.0" % first, "%d.0" % (last + 1))
            elif first > 1:
                t.delete("%d.end" % (first - 1), "%d.end" % last)
            else:
                t.delete("1.0", "end-1c")
        self.goto_line(min(first, self.line_count()))
        return "break"

    def _move_lines(self, delta):
        """Alt+↑ and Alt+↓: moves the line of the cursor or the selected lines
        up or down."""
        self.popup.close()
        t = self.text
        first, last = self._selected_lines()
        if (delta < 0 and first == 1) or (delta > 0 and last >= self.line_count()):
            return "break"
        insert, sel = t.index("insert"), [t.index(i) for i in t.tag_ranges("sel")]
        bps, size = set(self.bp_lines), last - first + 1
        with self._undo_group():
            if delta < 0:
                other = first - 1
                moved = self.line_text(other)
                t.delete("%d.0" % other, "%d.0" % first)
                t.insert("%d.end" % (last - 1), "\n" + moved)
            else:
                other = last + 1
                moved = self.line_text(other)
                t.delete("%d.end" % last, "%d.end" % other)
                t.insert("%d.0" % first, moved + "\n")
        self._shift_selection(insert, sel, delta)
        self.set_breakpoints({b + delta if first <= b <= last else
                              b - delta * size if b == other else b for b in bps})
        return "break"

    def _move_cursor(self, index):
        t = self.text
        try:
            t.tk.call("tk::TextSetCursor", t._w, index)
        except tk.TclError:
            t.tag_remove("sel", "1.0", "end")
            t.mark_set("insert", index)
            t.see("insert")
        return "break"

    def _select_to(self, index):
        t = self.text
        try:
            t.tk.call("tk::TextKeySelect", t._w, index)
        except tk.TclError:
            t.tag_remove("sel", "1.0", "end")
            t.tag_add("sel", *sorted((t.index("insert"), t.index(index)),
                                     key=lambda i: (_line(i), _col(i))))
            t.mark_set("insert", index)
            t.see("insert")
        return "break"

    def _select_all(self, event=None):
        self.text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _redo(self, event=None):
        try:
            self.text.edit_redo()
        except tk.TclError:
            pass                # nothing to redo
        return "break"

    def _delete_word_before(self, event=None):
        t = self.text
        if t.tag_ranges("sel"):
            t.delete("sel.first", "sel.last")
            return "break"
        before = t.get("insert linestart", "insert")
        if not before:
            if t.compare("insert", ">", "1.0"):
                t.delete("insert-1c")
        else:
            t.delete("insert-%dc" % (len(before) - editing.word_start(before)), "insert")
        t.see("insert")
        return "break"

    def _delete_word_after(self, event=None):
        t = self.text
        if t.tag_ranges("sel"):
            t.delete("sel.first", "sel.last")
            return "break"
        after = t.get("insert", "insert lineend")
        if not after:
            if t.compare("insert+1c", "<", "end"):
                t.delete("insert")
        else:
            t.delete("insert", "insert+%dc" % editing.word_end(after))
        t.see("insert")
        return "break"

    def _delete_line_before(self, event=None):
        t = self.text
        if t.tag_ranges("sel"):
            t.delete("sel.first", "sel.last")
        elif t.compare("insert", "==", "insert linestart"):
            if t.compare("insert", ">", "1.0"):
                t.delete("insert-1c")
        else:
            t.delete("insert linestart", "insert")
        t.see("insert")
        return "break"

    # -- finding --------------------------------------------------------------------

    def _show_findbar(self, mode, label):
        self.popup.close()
        self.find_mode = mode
        self.find_label.configure(text=label)
        for b in (self.b_prev, self.b_next):
            b.state(["!disabled"] if mode == "find" else ["disabled"])
        self.findbar.grid(row=2, column=0, columnspan=3, sticky="ew")
        self.find_entry.focus_set()

    def open_find(self):
        t = self.text
        sel = t.tag_ranges("sel")
        self.find_origin = t.index(sel[0]) if sel else t.index("insert")
        selected = t.get(sel[0], sel[1]) if sel else ""
        self._show_findbar("find", "Find")
        if selected and "\n" not in selected and len(selected) < 80:
            self.find_var.set(selected)
        else:
            self._find_changed()
        self.find_entry.select_range(0, "end")
        self.find_entry.icursor("end")
        return "break"

    def open_goto(self):
        self.text.tag_remove("found", "1.0", "end")
        self._show_findbar("line", "Go to line")
        self.find_var.set("")
        self.find_info.configure(text="1 … %d" % self.line_count())
        return "break"

    def close_find(self):
        if self.find_mode is None:
            return
        self.find_mode = None
        self.text.tag_remove("found", "1.0", "end")
        self.findbar.grid_remove()
        self.text.focus_set()

    def _find_changed(self):
        if self.find_mode == "find":
            self._highlight_found()
            self._search(self.find_origin, 1)

    def _find_return(self, direction):
        if self.find_mode == "line":
            try:
                line = int(self.find_var.get().strip())
            except ValueError:
                self.bell()
                return "break"
            self.close_find()
            self.goto_line(line)
        else:
            self.find_next(direction)
        return "break"

    def _nocase(self, pattern):
        return pattern == pattern.lower()     # case-sensitive if it has capitals

    def _highlight_found(self):
        t = self.text
        t.tag_remove("found", "1.0", "end")
        self._found = []
        pattern = self.find_var.get()
        if not pattern:
            return
        count = tk.IntVar(self)
        index = "1.0"
        while len(self._found) < 10000:
            pos = t.search(pattern, index, stopindex="end", nocase=self._nocase(pattern),
                           count=count)
            if not pos or count.get() == 0:
                break
            index = "%s+%dc" % (pos, count.get())
            t.tag_add("found", pos, index)
            self._found.append(t.index(pos))

    def _search(self, start, direction):
        """Selects the next occurrence from start in the direction (1 or -1);
        the search wraps around at the end."""
        t = self.text
        pattern = self.find_var.get()
        t.tag_remove("sel", "1.0", "end")
        if not pattern:
            self.find_info.configure(text="")
            return
        count = tk.IntVar(self)
        pos = t.search(pattern, start, forwards=direction > 0 or None,
                       backwards=direction < 0 or None, nocase=self._nocase(pattern),
                       count=count)
        if not pos:
            self.find_info.configure(text="not found")
            return
        end = "%s+%dc" % (pos, count.get())
        t.tag_add("sel", pos, end)
        t.mark_set("insert", end)
        t.see(pos)
        pos = t.index(pos)
        n = len(self._found)
        k = self._found.index(pos) + 1 if pos in self._found else 0
        self.find_info.configure(text="%d of %d" % (k, n) if k else "")

    def find_next(self, direction):
        """Ctrl+G and Ctrl+Shift+G: the next or the previous occurrence."""
        if not self.find_var.get() or self.find_mode == "line":
            return self.open_find()
        t = self.text
        sel = t.tag_ranges("sel")
        if direction > 0:
            start = "%s+1c" % sel[0] if sel else "insert"
        else:
            start = t.index(sel[0]) if sel else "insert"
        self._highlight_found()
        self._search(start, direction)
        return "break"


class _Popup:
    """The list of the completions below the cursor.  The focus stays in the
    text: the editor passes ↑, ↓, Return, Tab and Esc to the list while it is
    shown, and the list follows the text typed after the completion."""

    MAX_ROWS = 10

    def __init__(self, editor):
        self.ed = editor
        C = editor.C
        # a child of the window, so that the list may extend beyond the editor
        self.lb = tk.Listbox(editor.winfo_toplevel(), font=editor.font, activestyle="none",
                             exportselection=False, takefocus=0, borderwidth=1,
                             relief="solid", highlightthickness=0, bg="#ffffff",
                             fg=C["text"], selectbackground=C["lv_fill"],
                             selectforeground=C["text"], selectborderwidth=0)
        self.lb.bind("<Button-1>", self._click)
        self.visible = False
        self.candidates = []
        self.shown = []

    def open(self, start, candidates):
        t = self.ed.text
        t.mark_set("completion", start)
        t.mark_gravity("completion", "left")
        self.candidates = list(candidates)
        self.visible = True
        self._fill(self.candidates)
        self.reposition()

    def _fill(self, shown):
        self.shown = shown
        lb = self.lb
        lw = max(len(c.label) for c in shown)
        dw = max(len(c.detail) for c in shown)
        if dw > 24:
            dw = 0                  # too long for a column of its own
        rows = []
        for c in shown:
            row = c.label.ljust(lw)
            if c.detail or dw:
                row += "  " + c.detail.ljust(dw)
            if c.hint:
                row += "  " + c.hint
            rows.append(row.rstrip())
        lb.delete(0, "end")
        lb.insert("end", *rows)
        for i, c in enumerate(shown):
            if not c.simulated:
                lb.itemconfigure(i, foreground=self.ed.C["dim"])
        lb.configure(height=min(self.MAX_ROWS, len(rows)),
                     width=min(max(len(r) for r in rows) + 1, 90))
        self.select(0)

    def select(self, i):
        lb = self.lb
        i = max(0, min(i, len(self.shown) - 1))
        lb.selection_clear(0, "end")
        lb.selection_set(i)
        lb.activate(i)
        lb.see(i)

    def move(self, delta):
        current = self.lb.curselection()
        self.select((current[0] if current else 0) + delta)

    def reposition(self):
        """Puts the list below the beginning of the completed word (above it
        if there is no room below)."""
        if not self.visible:
            return
        t = self.ed.text
        bbox = t.bbox("completion")
        if bbox is None:
            self.close()
            return
        x, y, _, h = bbox
        top = self.lb.master
        self.lb.update_idletasks()
        w, lh = self.lb.winfo_reqwidth(), self.lb.winfo_reqheight()
        ox, oy = t.winfo_rootx() - top.winfo_rootx(), t.winfo_rooty() - top.winfo_rooty()
        x = max(-ox, min(x - 4, top.winfo_width() - ox - w - 4))
        y_below = y + h + 2
        if oy + y_below + lh > top.winfo_height() and oy + y - lh - 2 >= 0:
            y_below = y - lh - 2
        self.lb.place(in_=t, x=x, y=y_below)
        self.lb.lift()

    def refilter(self):
        """Shows only the completions that fit the text typed meanwhile."""
        if not self.visible:
            return
        t = self.ed.text
        start, insert = t.index("completion"), t.index("insert")
        if _line(start) != _line(insert) or t.compare(insert, "<", start):
            self.close()
            return
        typed = t.get(start, insert)
        shown = [c for c in self.candidates if c.insert.startswith(typed)]
        if not shown:
            self.close()
        elif shown != self.shown:
            self._fill(shown)
            self.reposition()

    def accept(self):
        if not self.visible:
            return
        current = self.lb.curselection()
        c = self.shown[current[0] if current else 0]
        t = self.ed.text
        typed = t.get("completion", "insert")
        self.close()
        if c.insert.startswith(typed):
            with self.ed._undo_group():
                t.insert("insert", c.insert[len(typed):])
            t.see("insert")
        self.ed.show_hint(c)

    def _click(self, event):
        i = self.lb.nearest(event.y)
        if 0 <= i < len(self.shown):
            self.select(i)
            self.accept()
        return "break"

    def close(self):
        if self.visible:
            self.visible = False
            self.lb.place_forget()
