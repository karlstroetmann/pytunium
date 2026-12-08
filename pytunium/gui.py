"""
The user interface of pytunium, written with Tkinter.

    +----------------------------------------------------------------------+
    | Play  Back …  Step …  Stop  Reset  |  Speed ---o---  |  Keys F1        |
    +----------------------+-----------------------------------------------+
    | Program  Open… Save  |  stack                |  working area         |
    | (editor)             |                       |                       |
    |                      |                       |                       |
    +----------------------+-----------------------------------------------+
    | Output                                                        status |
    | output                                                               |
    +----------------------------------------------------------------------+

The program can be edited (editor.py).  As soon as its text differs from the
text that was assembled, the simulation pauses until Reset assembles the
program again.

Back undoes the last instruction, as often as wanted (Machine.back()); Back
Over undoes a whole method call when it reaches its return, and Back Out
undoes the call of the current method.  The output that the undone
instructions have written disappears, too.

The stack and the working area are drawn on one canvas, so that values can move
between them.  Every step of the machine is animated in three phases:

    take     the operands move from the stack into the working area
    compute  the result appears in the working area
    give     the results move from the working area into the stack
"""

import os
import sys
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter import font as tkfont
from types import SimpleNamespace

from . import __version__
from .editor import Editor
from .keys import key_table
from .loader import load_program
from .machine import Machine
from .values import UNINIT, Ref, ReturnAddress, SavedLV, show

# milliseconds per instruction for the speeds 1 .. 10 (10: no animation)
SPEED_MS = {1: 2600, 2: 1900, 3: 1400, 4: 1000, 5: 750, 6: 520, 7: 350,
            8: 220, 9: 120, 10: 0}

STALE_SHOWN = 2             # number of cells above SP that are drawn
RETURNS = ("ireturn", "areturn", "return")
EXAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples")

# the program that New (Ctrl+N) begins with; the cursor is put into line 7
TEMPLATE = """\
.class public Program
.super java.lang.Object

.method public static main(java.lang.String[]) void
    .limit locals 1
    .limit stack  2
    
    return
.end method
"""

C = dict(
    bg="#ffffff", src_bg="#fbfaf6", text="#1d1d1f", dim="#8a8a8e",
    faint="#c9c9cd", grid="#8e8e93", sep="#e3e3e6",
    arg="#e4f2e4", local="#ffffff", link="#ededed", link_text="#7c7c80",
    operand="#fff6db",
    sp="#e06c00", sp_fill="#ffdcb8", lv="#1f6fd1", lv_fill="#d3e4fb",
    ref="#7b3fa0", uninit="#a5a5aa",
    token="#fff0b3", token_line="#c08f00", result="#d5efda", result_line="#2e8b57",
    label="#1f6fd1", true="#1a7f37", false="#cf222e", warn="#b35900",
    error="#cf222e", output="#5b2a86",
    insn="#1f4fa3", directive="#2e7d32", comment="#8a8a8e", string="#a31515",
    labeltxt="#b35900", current="#ffe98a", previous="#e2ebfa", errline="#ffd6d6",
    bp="#d62828", found="#fcd9a8",
)

ROLE_FILL = {"arg": C["arg"], "local": C["local"], "return": C["link"],
             "savedlv": C["link"], "operand": C["operand"]}


def _call(func, result=None):
    """Calls func and returns result (for key bindings)."""
    func()
    return result


def _ease(t):
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _local_label(method, k):
    """The label of the cell of local variable k: "LV+1", or "LV+1 s" if the
    method names it s (.locals)."""
    name = method.local_name(k)
    return "LV+%d" % k if name is None else "LV+%d %s" % (k, name)


class Animation:
    """Animates one Event in the phases take, compute and give."""

    def __init__(self, app, ev, duration, on_done):
        self.app, self.ev, self.on_done = app, ev, on_done
        weights = []
        if ev.takes:
            weights.append(("take", 0.40))
        weights.append(("compute", 0.25 if (ev.takes or ev.gives) else 0.45))
        if ev.gives:
            weights.append(("give", 0.40))
        self.phases = [(name, duration * w) for name, w in weights]
        self.index = -1
        self.flights = []
        self.job = None
        self.done = False

    def start(self):
        self._enter(0)

    def _enter(self, i):
        if i >= len(self.phases):
            self.finish()
            return
        self.index = i
        name, self.ms = self.phases[i]
        self.app.render(self.ev, name)
        self.flights = self.app.make_flights(self.ev, name)
        self.t0 = time.perf_counter()
        self._tick()

    def _tick(self):
        self.job = None
        t = (time.perf_counter() - self.t0) * 1000 / self.ms if self.ms > 0 else 1
        if t >= 1:
            self._move(1)
            self._enter(self.index + 1)
            return
        self._move(_ease(t))
        self.job = self.app.root.after(15, self._tick)

    def _move(self, e):
        c = self.app.canvas
        for f in self.flights:
            x = f.x0 + (f.x1 - f.x0) * e
            y = f.y0 + (f.y1 - f.y0) * e
            c.move(f.tag, x - f.x, y - f.y)
            f.x, f.y = x, y

    def cancel(self):
        if self.job is not None:
            self.app.root.after_cancel(self.job)
            self.job = None
        self.done = True

    def finish(self):
        """Ends the animation (also used to skip the rest of it)."""
        if self.done:
            return
        self.cancel()
        self.app.render(self.ev, "done")
        self.on_done(self.ev)


class App:
    def __init__(self, root, font_size=14, speed=5):
        self.root = root
        self.base_font_size = font_size
        self.font_size = font_size
        self.path = None
        self.program = None
        self.machine = None
        self.event = None           # the last Event
        self.anim = None            # the running Animation
        self.playing = False
        # mode is "play", or "call" while Step Over or Step Out runs until the
        # frame above call_depth frames returns
        self.mode = None
        self.call_depth = None      # number of frames after that return
        self.call_start = None      # number of steps when the button was pressed
        self.call_button = None     # "Step Over" or "Step Out"
        self.call_status = None     # what the status line shows meanwhile
        self.play_job = None
        self.view_base = 0          # the lowest address that is visible
        self.load_errors = []
        # the output area: the step that is reported (-1: none), and pairs
        # (step, index of the text widget where the output of the step begins)
        self._out_step = -1
        self._out_marks = []
        self.geom = None
        self.slots = {}
        self._token_count = 0
        self.saved_text = None      # the text of the file when it was read or saved
        self.assembled_text = None  # the text that the program was assembled from
        self.stale = False          # the text has been edited since it was assembled
        self.help_window = None
        self._message_job = None
        self.aqua = root.tk.call("tk", "windowingsystem") == "aqua"

        root.title("pytunium")
        root.geometry("1440x880")
        root.minsize(980, 600)
        if sys.platform == "darwin":
            # the colors of the stack and the program are light, so the
            # window stays light in dark mode, too (this also suits projectors)
            try:
                root.tk.call("::tk::unsupported::MacWindowStyle", "appearance", root, "aqua")
            except tk.TclError:
                pass
        self._make_fonts()
        self._build(speed)
        self._bind_keys()

    # -- construction ---------------------------------------------------------

    def _make_fonts(self):
        families = set(tkfont.families())
        mono = tkfont.nametofont("TkFixedFont").actual("family")
        for fam in ("Menlo", "SF Mono", "Consolas", "DejaVu Sans Mono", "Liberation Mono"):
            if fam in families:
                mono = fam
                break
        ui = tkfont.nametofont("TkDefaultFont").actual("family")
        self.f_code = tkfont.Font(family=mono)
        self.f_code_b = tkfont.Font(family=mono, weight="bold")
        self.f_small = tkfont.Font(family=mono)
        self.f_title = tkfont.Font(family=mono, weight="bold")
        self.f_ui = tkfont.Font(family=ui)
        self.f_ui_b = tkfont.Font(family=ui, weight="bold")
        self.f_ui_small = tkfont.Font(family=ui)
        self._size_fonts()

    def _size_fonts(self):
        s = self.font_size
        self.f_code.configure(size=s)
        self.f_code_b.configure(size=s)
        self.f_small.configure(size=max(8, s - 3))
        self.f_title.configure(size=s + 5)
        self.f_ui.configure(size=s)
        self.f_ui_b.configure(size=s + 1)
        self.f_ui_small.configure(size=max(8, s - 2))

    def _build(self, speed):
        root = self.root
        style = ttk.Style(root)
        style.configure("Status.TLabel", foreground=C["dim"])
        style.configure("Head.TLabel", font=self.f_ui_b)

        bar = ttk.Frame(root, padding=(10, 8, 10, 6))
        bar.pack(side="top", fill="x")
        self.b_play = ttk.Button(bar, text="▶  Play", command=self.play, takefocus=0)
        self.b_back_out = ttk.Button(bar, text="↓  Back Out", command=self.back_out,
                                     takefocus=0)
        self.b_back_over = ttk.Button(bar, text="↶  Back Over", command=self.back_over,
                                      takefocus=0)
        self.b_back = ttk.Button(bar, text="←  Back", command=self.back, takefocus=0)
        self.b_step = ttk.Button(bar, text="→  Step", command=self.step, takefocus=0)
        self.b_over = ttk.Button(bar, text="↷  Step Over", command=self.step_over,
                                 takefocus=0)
        self.b_out = ttk.Button(bar, text="↑  Step Out", command=self.step_out,
                                takefocus=0)
        self.b_stop = ttk.Button(bar, text="■  Stop", command=self.stop, takefocus=0)
        self.b_reset = ttk.Button(bar, text="↺  Reset", command=self.reset, takefocus=0)
        for b in (self.b_play, self.b_back_out, self.b_back_over, self.b_back, self.b_step,
                  self.b_over, self.b_out, self.b_stop, self.b_reset):
            b.pack(side="left", padx=(0, 6))
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Label(bar, text="Speed").pack(side="left")
        self.speed = tk.IntVar(value=speed)
        self.s_speed = ttk.Scale(bar, from_=1, to=10, orient="horizontal", length=160,
                                 takefocus=0)
        self.s_speed.set(speed)
        self.s_speed.configure(command=self._speed_moved)
        self.s_speed.pack(side="left", padx=6)
        self.l_speed = ttk.Label(bar, width=16, style="Status.TLabel")
        self.l_speed.pack(side="left")
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Button(bar, text="Keys  F1", command=self.show_keys,
                   takefocus=0).pack(side="left")
        self._speed_moved()

        vpane = ttk.PanedWindow(root, orient="vertical")
        vpane.pack(side="top", fill="both", expand=True)
        hpane = ttk.PanedWindow(vpane, orient="horizontal")

        src = ttk.Frame(hpane)
        head = ttk.Frame(src)
        head.pack(side="top", fill="x")
        self.l_program = ttk.Label(head, text="Program", style="Head.TLabel",
                                   padding=(8, 6, 0, 4))
        self.l_program.pack(side="left")
        # the buttons for the file are next to its name, so that the status
        # line in the toolbar keeps its room
        ttk.Button(head, text="Save", command=self.save,
                   takefocus=0).pack(side="right", padx=(0, 6), pady=(4, 2))
        ttk.Button(head, text="Open…", command=self.open_dialog,
                   takefocus=0).pack(side="right", padx=(0, 6), pady=(4, 2))
        self.l_edit = ttk.Label(head, style="Status.TLabel", padding=(8, 6, 8, 4),
                                anchor="e")
        self.l_edit.pack(side="right", fill="x", expand=True)
        self.editor = Editor(src, font=self.f_code, colors=C, on_change=self._on_edit,
                             on_escape=self._leave_editor, on_focus=self._editor_focus,
                             on_message=self._editor_message)
        self.editor.pack(side="top", fill="both", expand=True)
        self.text = self.editor.text

        self.canvas = tk.Canvas(hpane, bg=C["bg"], highlightthickness=0)
        self.canvas.bind("<Configure>", lambda e: self._on_resize())
        # a click on the stack gives the keys back to the simulation
        self.canvas.bind("<Button-1>", lambda e: self.canvas.focus_set())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda e: self._scroll(1))
        self.canvas.bind("<Button-5>", lambda e: self._scroll(-1))
        hpane.add(src, weight=2)
        hpane.add(self.canvas, weight=5)

        out = ttk.Frame(vpane)
        # the header of the output area also shows the status line, since
        # the buttons of the toolbar leave no room for it
        ohead = ttk.Frame(out)
        ohead.pack(side="top", fill="x")
        ttk.Label(ohead, text="Output", style="Head.TLabel",
                  padding=(8, 4, 0, 2)).pack(side="left")
        self.l_status = ttk.Label(ohead, anchor="e", style="Status.TLabel",
                                  padding=(8, 4, 10, 2))
        self.l_status.pack(side="right", fill="x", expand=True)
        oframe = ttk.Frame(out)
        oframe.pack(side="top", fill="both", expand=True)
        self.out = tk.Text(oframe, height=7, wrap="word", font=self.f_code,
                           bg=C["src_bg"], fg=C["text"], borderwidth=0,
                           highlightthickness=0, padx=8, pady=4, insertwidth=0)
        oys = ttk.Scrollbar(oframe, orient="vertical", command=self.out.yview)
        self.out.configure(yscrollcommand=oys.set)
        self.out.pack(side="left", fill="both", expand=True)
        oys.pack(side="right", fill="y")
        self.out.tag_configure("err", foreground=C["error"])
        self.out.tag_configure("info", foreground=C["dim"], font=self.f_ui_small)
        self.out.tag_configure("warn", foreground=C["warn"], font=self.f_ui_small)
        self.out.tag_configure("error", foreground=C["error"], font=self.f_ui_small)
        self.out.configure(state="disabled")

        vpane.add(hpane, weight=6)
        vpane.add(out, weight=1)
        self._update_controls()

    def _bind_keys(self):
        r = self.root
        mod = "Command" if self.aqua else "Control"
        # these keys also edit text, so they control the simulation only if
        # no text field has the focus
        for seq, func in (("<space>", self.step), ("<Right>", self.step), ("<Left>", self.back),
                          ("<Shift-space>", self.step_over), ("<Shift-Right>", self.step_over),
                          ("<Shift-Left>", self.back_over),
                          ("<Up>", self.step_out), ("<Down>", self.back_out),
                          ("<Return>", self.play_or_stop)):
            r.bind(seq, lambda e, f=func: None if self._typing() else f())
        r.bind("<Escape>", lambda e: self.stop())
        # these keys work everywhere; they are bound to the editor, too, so
        # that they win over the Emacs keys of Tk's text widget (Ctrl+O)
        keys = [("<F5>", self.play_or_stop), ("<F6>", self.step), ("<F7>", self.step_over),
                ("<F8>", self.step_out), ("<F1>", self.show_keys),
                ("<%s-r>" % mod, self.reset), ("<%s-o>" % mod, self.open_dialog),
                ("<%s-s>" % mod, self.save), ("<%s-S>" % mod, self.save_as),
                ("<%s-n>" % mod, self.new_file),
                ("<%s-plus>" % mod, lambda: self.zoom(1)),
                ("<%s-equal>" % mod, lambda: self.zoom(1)),
                ("<%s-minus>" % mod, lambda: self.zoom(-1)),
                ("<%s-0>" % mod, lambda: self.zoom(0))]
        if not self.aqua:
            keys.append(("<Control-q>", self.quit))      # macOS: ⌘Q, see run()
        for seq, func in keys:
            r.bind(seq, lambda e, f=func: _call(f))
            self.text.bind(seq, lambda e, f=func: _call(f, "break"))

    def _typing(self):
        """True if the keys go to the editor or to a text field."""
        try:
            w = self.root.focus_get()
        except (KeyError, tk.TclError):
            return False
        return w is not None and (w is self.text or w.winfo_class() in ("Entry", "TEntry"))

    def play_or_stop(self):
        if self.playing:
            self.stop()
        else:
            self.play()

    def show_keys(self):
        """F1: shows the list of all keys in a window of its own; F1 or Esc
        closes it again."""
        w = self.help_window
        if w is not None and w.winfo_exists():
            self._close_keys()
            return
        try:
            self._focus_before = self.root.focus_get()
        except (KeyError, tk.TclError):
            self._focus_before = None
        self.help_window = w = tk.Toplevel(self.root)
        w.title("pytunium — Keys")
        w.transient(self.root)
        if self.aqua:
            try:
                w.tk.call("::tk::unsupported::MacWindowStyle", "appearance", w, "aqua")
            except tk.TclError:
                pass
        table = key_table(self.aqua)
        key_w = max(self.f_ui_b.measure(k) for _, rows in table for k, _ in rows)
        tab = key_w + 3 * self.f_ui.measure("0")
        width_px = tab + 62 * self.f_ui.measure("0")
        text = tk.Text(w, wrap="word", font=self.f_ui, bg=C["src_bg"], fg=C["text"],
                       borderwidth=0, highlightthickness=0, padx=18, pady=12,
                       tabs=(tab,), spacing1=2, spacing3=2, cursor="arrow",
                       width=width_px // self.f_ui.measure("0") + 4, height=36)
        ys = ttk.Scrollbar(w, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.tag_configure("intro", foreground=C["dim"], lmargin1=0, lmargin2=0)
        text.tag_configure("head", font=self.f_ui_b, foreground=C["insn"], spacing1=14)
        text.tag_configure("row", lmargin1=0, lmargin2=tab)
        text.tag_configure("key", font=self.f_ui_b)
        text.insert("end", "The program in the left column can be edited: click into it.  "
                           "While it is being edited (blue frame), the keys edit the "
                           "program; Esc or a click on the stack gives the keys back to "
                           "the simulation.  After a change, Reset assembles the program "
                           "and starts the simulation again.\n", "intro")
        for section, rows in table:
            text.insert("end", section + "\n", "head")
            for keys, effect in rows:
                text.insert("end", keys, ("row", "key"), "\t" + effect + "\n", "row")
        text.configure(state="disabled")
        for seq in ("<Escape>", "<F1>", "<Return>"):
            w.bind(seq, lambda e: self._close_keys())
        w.protocol("WM_DELETE_WINDOW", self._close_keys)
        w.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - w.winfo_reqwidth()) // 2)
        y = self.root.winfo_rooty() + 40
        w.geometry("+%d+%d" % (x, y))
        w.focus_set()

    def _close_keys(self):
        if self.help_window is not None:
            self.help_window.destroy()
            self.help_window = None
        w = getattr(self, "_focus_before", None)
        (w if w is not None and w.winfo_exists() else self.root).focus_set()

    # -- the editor -----------------------------------------------------------------

    def _on_edit(self):
        """Called by the editor after every change of the text."""
        stale = self.editor.get_text() != self.assembled_text
        if stale != self.stale:
            if stale:
                # the simulation pauses until Reset assembles the new text
                if self.anim is not None and not self.anim.done:
                    self.anim.finish()
                self.stop()
            self.stale = stale
            self._highlight_lines()
            self.render(self.event, "done")
        self._update_title()
        self._update_controls()

    def _leave_editor(self):
        """Esc in the editor: the keys control the simulation again."""
        self.canvas.focus_set()

    def _editor_focus(self, focused):
        if self._message_job is None:
            self.l_edit.configure(text="editing  ·  Esc: keys for the simulation"
                                  if focused else "")

    def _editor_message(self, text):
        """Shows a message of the editor (e.g. what a completed instruction
        does) above the program for a few seconds."""
        if self._message_job is not None:
            self.root.after_cancel(self._message_job)
        self.l_edit.configure(text=text)
        self._message_job = self.root.after(6000, self._end_message)

    def _end_message(self):
        self._message_job = None
        self._editor_focus(self._typing())

    def _name(self):
        return os.path.basename(self.path) if self.path else "untitled"

    def _update_title(self):
        modified = self.editor.get_text() != self.saved_text
        self.root.title("pytunium — %s%s" % (self._name(), " (modified)" if modified else ""))
        self.l_program.configure(text="Program   %s%s" % (self._name(),
                                                          "  •" if modified else ""))
        if self.aqua:
            try:
                self.root.wm_attributes("-modified", modified)
            except tk.TclError:
                pass

    # -- files ----------------------------------------------------------------------

    def _may_discard(self):
        """Asks whether the changes should be saved.  False if the user
        cancels."""
        if self.editor.get_text() == self.saved_text:
            return True
        answer = messagebox.askyesnocancel(
            "pytunium", "Do you want to save the changes to %s?" % self._name(),
            parent=self.root)
        if answer is None:
            return False
        return self.save() if answer else True

    def open_dialog(self):
        if not self._may_discard():
            return
        initial = os.path.dirname(self.path) if self.path else os.getcwd()
        path = filedialog.askopenfilename(
            parent=self.root, initialdir=initial, title="Open an assembler program",
            filetypes=[("Assembler programs", "*.jas *.j"), ("All files", "*")])
        if path:
            self.load(path)

    def new_file(self):
        if not self._may_discard():
            return
        self._halt()
        self.path = None
        self.saved_text = TEMPLATE
        self.editor.set_text(TEMPLATE)
        self._assemble()
        self.editor.text.mark_set("insert", "7.end")
        self.editor.focus_text()

    def _is_example(self, path):
        folder = os.path.normcase(os.path.dirname(os.path.abspath(path)))
        return folder == os.path.normcase(EXAMPLES)

    def save(self):
        """Saves the program.  An example of the package is not overwritten:
        it is saved under a new name."""
        if self.path is None or self._is_example(self.path):
            return self.save_as()
        return self._write(self.path)

    def save_as(self):
        if self.path is None or self._is_example(self.path):
            folder = os.getcwd()
        else:
            folder = os.path.dirname(os.path.abspath(self.path))
        path = filedialog.asksaveasfilename(
            parent=self.root, initialdir=folder,
            initialfile=os.path.basename(self.path) if self.path else "Program.jas",
            defaultextension=".jas", title="Save the program",
            filetypes=[("Assembler programs", "*.jas *.j"), ("All files", "*")])
        return self._write(path) if path else False

    def _write(self, path):
        text = self.editor.get_text()
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            messagebox.showerror("pytunium", "Cannot save %s:\n%s" % (path, e),
                                 parent=self.root)
            return False
        self.path = path
        self.saved_text = text
        self._update_title()
        self._editor_message("saved as %s" % path)
        return True

    def quit(self):
        if self._may_discard():
            self._halt()
            self.root.destroy()

    # -- loading ------------------------------------------------------------------

    def load(self, path):
        self._halt()
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as e:
            messagebox.showerror("pytunium", "Cannot read %s:\n%s" % (path, e),
                                 parent=self.root)
            return
        self.path = path
        self.saved_text = text
        self.editor.set_text(text)
        self._assemble()
        self.canvas.focus_set()

    def _assemble(self):
        """Assembles the program in the editor and starts the simulation
        again.  Returns False if the program contains errors."""
        self._halt()
        text = self.editor.get_text()
        result = load_program(text, os.path.basename(self.path) if self.path
                              else "untitled.jas")
        self.program = result.program
        self.load_errors = result.errors
        self.assembled_text = text
        self.stale = False
        if self.program is not None:
            self.editor.retain_breakpoints(self.program.instruction_lines())
        self.editor.mark_error_lines({line for line, _ in result.errors if line})
        self._clear_output()
        self.event = None
        if result.errors:
            self.machine = None
            self.message("The program contains errors%s:" %
                         (" (found by pytunia)" if result.checked_by_pytunia else ""), "error")
            for line, msg in result.errors:
                self.message(("line %d: %s" % (line, msg)) if line else msg, "error")
        else:
            self.machine = Machine(self.program)
            for line, msg in result.warnings:
                self.message(("line %d: %s" % (line, msg)) if line else msg, "warn")
            if not result.checked_by_pytunia:
                self.message("pytunia is not installed, so the syntax has not been checked "
                             "by the assembler (pip install pytunia).", "info")
            self.message("Space = Step, ← = Back, Shift+Space = Step Over, "
                         "Shift+← = Back Over, ↑ = Step Out, ↓ = Back Out, "
                         "Return = Play/Stop.  Click a line number to set a breakpoint.",
                         "info")
            self.message("Click into the program to edit it; Esc gives the keys back to the "
                         "simulation, and Reset assembles the edited program.  "
                         "F1 lists all keys.", "info")
        self.view_base = 0
        self._auto_view(None)
        self._highlight_lines()
        self.render(None, "done")
        self._update_title()
        self._update_controls()
        return not result.errors

    def reset(self):
        """Assembles the program as shown and starts the simulation again.  If
        the program has not been edited, the file is read again first, so
        that the changes made with another editor are simulated."""
        text = self.editor.get_text()
        if self.path and text == self.saved_text:
            try:
                with open(self.path, encoding="utf-8", errors="replace") as f:
                    disk = f.read()
            except OSError:
                disk = text
            if disk != text:
                self.editor.replace_text(disk)
                self.saved_text = disk
        if self._assemble():
            self.canvas.focus_set()     # Space steps again
        else:
            errors = sorted(line for line, _ in self.load_errors if line)
            if errors:
                self.editor.goto_line(errors[0])

    @property
    def breakpoints(self):
        return self.editor.bp_lines

    def _highlight_lines(self, executing=None):
        """Marks the next instruction (or the one being executed) and the one
        executed before."""
        t = self.text
        t.tag_remove("current", "1.0", "end")
        t.tag_remove("previous", "1.0", "end")
        self.editor.draw_gutter()
        m = self.machine
        if m is None or self.stale:
            return
        if executing is not None:
            current = executing
            previous = None
        else:
            current = m.current_line()
            previous = self.event.insn.line if self.event and self.event.insn else None
        if previous and previous != current:
            t.tag_add("previous", "%d.0" % previous, "%d.0+1l" % previous)
        if current:
            t.tag_add("current", "%d.0" % current, "%d.0+1l" % current)
            self._show_line(current)

    def _show_line(self, line):
        """Scrolls the program so that the line is visible with a few lines
        of context around it."""
        t = self.text
        total = int(t.index("end-1c").split(".")[0])
        first, last = t.yview()
        top, bottom = first * total, last * total
        visible = bottom - top
        if line - 1 < top + 2 or line > bottom - 3:
            t.yview_moveto(max(0.0, (line - 1 - visible / 3) / total))

    # -- output ---------------------------------------------------------------------

    def _clear_output(self):
        self.out.configure(state="normal")
        self.out.delete("1.0", "end")
        self.out.configure(state="disabled")
        self._out_at_line_start = True
        self._out_step = -1
        self._out_marks = []

    def _write_output(self, text, tag=()):
        if text and (not self._out_marks or self._out_marks[-1][0] != self._out_step):
            self._out_marks.append((self._out_step, self.out.index("end-1c")))
        self.out.configure(state="normal")
        self.out.insert("end", text, tag)
        self.out.configure(state="disabled")
        self.out.see("end")
        if text:
            self._out_at_line_start = text.endswith("\n")

    def message(self, text, kind="info"):
        """Writes a message of the simulator (not of the program)."""
        if not getattr(self, "_out_at_line_start", True):
            self._write_output("\n")
        self._write_output(text + "\n", (kind,))

    def _undo_output(self, steps):
        """Removes what the steps from the given number on have written, i.e.
        everything since the machine had executed that number of steps."""
        marks = self._out_marks
        k = len(marks)
        while k > 0 and marks[k - 1][0] >= steps:
            k -= 1
        if k < len(marks):
            self.out.configure(state="normal")
            # not up to "end": Tk would delete the line break before, too
            self.out.delete(marks[k][1], "end-1c")
            self.out.configure(state="disabled")
            del marks[k:]
            self.out.see("end")
            self._out_at_line_start = self.out.get("end-2c", "end-1c") in ("", "\n")
        self._out_step = steps - 1

    def _report(self, ev):
        """Writes the output, warnings and errors of an event."""
        self._out_step = ev.index     # Back removes them again
        if ev.output and ev.stream == "out":
            self._write_output(ev.output)
        elif ev.output:
            self._write_output(ev.output, ("err",))
        where = ("line %d: " % ev.insn.line) if ev.insn else ""
        if ev.error:
            self.message(where + ev.error, "error")
        if ev.warning:
            self.message(where + ev.warning, "warn")
        if ev.finished:
            self.message("The program has finished after %d steps." % self.machine.steps,
                         "info")
            for line in self.machine.usage_report():
                self.message("  " + line, "info")

    # -- controls --------------------------------------------------------------------

    def _speed_moved(self, value=None):
        v = int(round(float(self.s_speed.get())))
        self.speed.set(v)
        self.l_speed.configure(text="%d  (no animation)" % v if v == 10 else
                               "%d  (%s)" % (v, "slow" if v <= 3 else "fast" if v >= 8
                                             else "medium"))

    def _duration(self):
        return SPEED_MS[self.speed.get()]

    def _update_controls(self):
        m = self.machine
        running = m is not None and m.state == "running" and not self.stale
        self.b_play.state(["!disabled"] if running and not self.playing else ["disabled"])
        back = m is not None and not self.stale and m.can_go_back()
        self.b_back.state(["!disabled"] if back else ["disabled"])
        self.b_back_over.state(["!disabled"] if back else ["disabled"])
        # main has no caller
        self.b_back_out.state(["!disabled"] if back and m.can_back_out() else ["disabled"])
        self.b_step.state(["!disabled"] if running else ["disabled"])
        self.b_over.state(["!disabled"] if running else ["disabled"])
        # main has no caller to return to
        self.b_out.state(["!disabled"] if running and len(m.frames) > 1 else ["disabled"])
        self.b_stop.state(["!disabled"] if self.playing else ["disabled"])
        if self.stale:
            status = "edited  ·  Reset (%s) assembles it" % ("⌘R" if self.aqua else "Ctrl+R")
        elif m is None:
            status = "the program contains errors" if self.load_errors else ""
        else:
            line = m.current_line()
            where = ("%s · line %d" % (m.method.name, line)) if line else ""
            playing = self.call_status if self.mode == "call" else "playing"
            state = {"running": playing if self.playing else "ready",
                     "finished": "finished", "error": "stopped by an error"}[m.state]
            status = "   ".join(s for s in (where, "step %d" % m.steps, state) if s)
        self.l_status.configure(text=status)

    def _halt(self):
        """Stops playing and throws away a running animation."""
        self.playing = False
        self.mode = None
        if self.play_job is not None:
            self.root.after_cancel(self.play_job)
            self.play_job = None
        if self.anim is not None:
            self.anim.cancel()
            self.anim = None

    def stop(self):
        self.playing = False
        self.mode = None
        if self.play_job is not None:
            self.root.after_cancel(self.play_job)
            self.play_job = None
        self._update_controls()

    def step(self):
        if self.playing:
            self.stop()
        self._step(None)

    def back(self):
        """Undoes the last instruction: the stack, the working area and the
        output are shown as they were one step before.  Stops playing."""
        self._go_back("back")

    def back_over(self):
        """Like Back, but if the last instruction has returned from a method,
        the whole call is undone: the simulation goes back to the call."""
        self._go_back("back_over")

    def back_out(self):
        """Undoes the call of the current method and everything executed in
        it: the simulation goes back to the call (Step Out backwards)."""
        m = self.machine
        if m is not None and m.can_back_out():
            self._go_back("back_out")

    def _go_back(self, name):
        """Calls the method back, back_over or back_out of the machine and
        shows the state of the step before."""
        m = self.machine
        if m is None or self.stale or not m.can_go_back():
            return
        self._halt()
        steps = m.steps
        # the method whose call Back Over or Back Out may undo
        method = m.method if name == "back_out" else m.last_event.method
        ev = getattr(m, name)()
        if ev is not None and steps - m.steps > 1:
            ev.notes.append(("%s has undone the call of %s: %d instructions."
                             % ("Back Out" if name == "back_out" else "Back Over",
                                method.name, steps - m.steps), "note"))
        self._undo_output(m.steps)
        self.event = ev
        self._auto_view(ev)
        self.render(ev, "done")
        self._highlight_lines()
        self._update_controls()

    def step_over(self):
        """Executes the next instruction.  If it calls a method, the whole
        call is executed: the call and the return are animated, the body of
        the method runs without animation, and the simulation stops after
        the call (or earlier at a breakpoint, a warning or an error)."""
        if self.playing:
            self.stop()
        if self.anim is not None and not self.anim.done:
            self.anim.finish()
        m = self.machine
        if m is None or m.state != "running":
            return
        insn = m.current_instruction()
        if insn is None or insn.op != "invokestatic" or not insn.supported:
            self._step(None)
            return
        self._start_call("Step Over", len(m.frames),
                         "executing the call of %s" % insn.args[0].name)
        self._step(self._after_play_step)       # the call, animated

    def step_out(self):
        """Executes the rest of the current method: the simulation stops in
        the calling method, after the call (or earlier at a breakpoint, a
        warning or an error).  The return is animated."""
        if self.playing:
            self.stop()
        if self.anim is not None and not self.anim.done:
            self.anim.finish()
        m = self.machine
        if m is None or m.state != "running" or len(m.frames) < 2:
            return                              # main has no caller
        self._start_call("Step Out", len(m.frames) - 1, "finishing %s" % m.method.name)
        self._play_tick()

    def _start_call(self, button, depth, status):
        m = self.machine
        self.mode = "call"
        self.call_button = button
        self.call_depth = depth
        self.call_start = m.steps
        self.call_status = status
        self.playing = True
        self._update_controls()

    def _at_end_of_call(self):
        """True if the next instruction returns from the call that Step Over
        or Step Out executes."""
        m = self.machine
        insn = m.current_instruction()
        return (len(m.frames) == self.call_depth + 1 and insn is not None
                and insn.op in RETURNS)

    def _end_call(self, ev):
        self.stop()

    def play(self):
        m = self.machine
        if m is None or m.state != "running" or self.playing:
            return
        self.mode = "play"
        self.playing = True
        self._update_controls()
        self._play_tick()

    def zoom(self, delta):
        self.font_size = self.base_font_size if delta == 0 else \
            max(9, min(32, self.font_size + delta))
        self._size_fonts()
        self.editor.font_changed()
        if self.anim is not None:
            self.anim.finish()
        self.render(self.event, "done")

    # -- executing ----------------------------------------------------------------------

    def _step(self, on_done):
        if self.anim is not None and not self.anim.done:
            self.anim.finish()
        m = self.machine
        if m is None or m.state != "running":
            return
        ev = m.step()
        if (self.mode == "call" and ev.insn is not None and ev.insn.op in RETURNS
                and not ev.error and len(m.frames) == self.call_depth):
            what = ("the call completely" if self.call_button == "Step Over" else
                    "the rest of %s" % ev.method.name)
            ev.notes.append(("%s has executed %s: %d instructions."
                             % (self.call_button, what, m.steps - self.call_start), "note"))
        self.event = ev
        self._auto_view(ev)
        duration = self._duration()
        if duration == 0 or ev.error:
            self.render(ev, "done")
            self._step_done(ev, on_done)
            return
        if ev.insn is not None:
            self._highlight_lines(executing=ev.insn.line)
        self.anim = Animation(self, ev, duration,
                              lambda e: self._step_done(e, on_done))
        self.anim.start()

    def _step_done(self, ev, on_done):
        self._report(ev)
        self._highlight_lines()
        self._update_controls()
        if on_done is not None:
            on_done(ev)

    def _play_tick(self):
        self.play_job = None
        if not self.playing:
            return
        if self.machine is None or self.machine.state != "running":
            self.stop()
            return
        if self.mode == "call":
            if self._at_end_of_call():
                self._step(self._end_call)      # the return, animated
            else:
                self._turbo()                   # the body of the method
        elif self._duration() == 0:
            self._turbo()
        else:
            self._step(self._after_play_step)

    def _stops_play(self, ev):
        if ev.error or ev.warning or ev.finished or self.machine.state != "running":
            return True
        if ev.next is not None and ev.next.line in self.breakpoints:
            self.message("Stopped at the breakpoint in line %d." % ev.next.line, "info")
            return True
        return False

    def _after_play_step(self, ev):
        if not self.playing:
            return
        if self._stops_play(ev):
            self.stop()
            return
        self.play_job = self.root.after(int(self._duration() * 0.3) + 30, self._play_tick)

    def _turbo(self):
        """Plays without animation: executes steps for about 30 ms, then shows
        the state."""
        m = self.machine
        end = time.perf_counter() + 0.03
        stop = False
        ev = None
        while m.state == "running":
            if self.mode == "call" and self._at_end_of_call():
                break                           # _play_tick animates the return
            ev = m.step()
            self._report(ev)
            if self._stops_play(ev):
                stop = True
                break
            if time.perf_counter() > end:
                break
        if ev is not None:
            self.event = ev
            self._auto_view(ev)
            self.render(ev, "done")
        self._highlight_lines()
        if stop or m.state != "running":
            self.stop()
        else:
            self._update_controls()
            self.play_job = self.root.after(1, self._play_tick)

    # -- geometry ---------------------------------------------------------------------

    def _geometry(self):
        c = self.canvas
        W = max(c.winfo_width(), 600)
        H = max(c.winfo_height(), 400)
        cw = self.f_code.measure("0")
        lh = self.f_code.metrics("linespace")
        g = SimpleNamespace(W=W, H=H, cw=cw, lh=lh)
        g.row = int(lh * 1.6)
        g.pad = int(cw * 1.5)
        g.head = int(lh * 3.6)              # height of the column headers
        g.bottom = H - int(lh * 2.4)        # bottom of the lowest cell
        g.x_ptr = g.pad
        g.x_addr = g.x_ptr + 8 * cw         # right edge of the addresses
        g.x_cell = g.x_addr + cw
        g.cell_w = 15 * cw
        g.x_role = g.x_cell + g.cell_w + cw
        g.x_bracket = g.x_role + self._role_width() * cw
        g.stack_right = g.x_bracket + 11 * cw
        g.work_x = g.stack_right + 3 * cw
        g.work_w = max(W - g.work_x - g.pad, 24 * cw)
        g.rows = max(3, (g.bottom - g.head) // g.row)
        return g

    @staticmethod
    def _other_locals_text(frame):
        """The sentence about the local variables of main besides args."""
        n = frame.n_locals
        if n == 1:
            return ""
        names = frame.method.local_names[1:n]
        return "  %s reserved for its other local variable%s%s." % (
            "The cell LV+1 is" if n == 2 else "The cells LV+1 … LV+%d are" % (n - 1),
            "" if n == 2 else "s", " (%s)" % ", ".join(names) if names else "")

    def _role_width(self):
        """The width of the labels next to the cells ("LV+1 s", "return addr")
        in characters, so that the names of the local variables fit."""
        width = 11
        if self.program is not None:
            for m in self.program.methods:
                for k in range(len(m.local_names)):
                    width = max(width, len(_local_label(m, k)) + 1)
        return width

    def _auto_view(self, ev):
        """Chooses the visible part of the stack, so that SP and the cells
        that the event uses are visible."""
        if self.machine is None:
            self.view_base = 0
            return
        g = self.geom or self._geometry()
        if ev is None:
            snaps = [self.machine.snapshot()]
            addrs = []
        else:
            snaps = [ev.before, ev.mid, ev.after]
            addrs = [t.addr for t in ev.takes] + [x.addr for x in ev.gives]
        top = max([s.sp for s in snaps] + addrs) + STALE_SHOWN
        low = min([s.lv for s in snaps] + addrs)
        base = max(0, top - g.rows + 1)
        if low < base:                      # show LV if there is room
            base = max(0, min(base, low))
            if top > base + g.rows - 1:
                base = max(0, top - g.rows + 1)
        self.view_base = base

    def _row_box(self, addr):
        g = self.geom
        r = addr - self.view_base
        y1 = g.bottom - r * g.row
        return g.x_cell, y1 - g.row, g.x_cell + g.cell_w, y1

    def _visible(self, addr):
        return 0 <= addr - self.view_base < self.geom.rows

    def _cell_center(self, addr):
        g = self.geom
        r = min(max(addr - self.view_base, -0.6), g.rows - 0.4)
        return g.x_cell + g.cell_w / 2, g.bottom - r * g.row - g.row / 2

    # -- drawing ------------------------------------------------------------------------

    def _on_resize(self):
        if self.anim is not None and not self.anim.done:
            self.anim.finish()
        self.geom = self._geometry()
        self._auto_view(self.event)
        self.render(self.event, "done")

    def _on_wheel(self, e):
        d = e.delta / 120 if sys.platform == "win32" else e.delta
        self._scroll(1 if d > 0 else -1)

    def _scroll(self, n):
        if self.machine is None or (self.anim is not None and not self.anim.done):
            return
        top = max(len(self.machine.memory), self.machine.sp + 1 + STALE_SHOWN)
        self.view_base = max(0, min(self.view_base + n, top - 1))
        self.render(self.event, "done")

    def _fmt(self, v, limit):
        """The text and the color of a value."""
        if v is None:
            return "", C["text"]
        if v is UNINIT:
            return "?", C["uninit"]
        if isinstance(v, (ReturnAddress, SavedLV)):
            return show(v, limit), C["link_text"]
        if isinstance(v, Ref):
            return show(v, limit), C["ref"]
        return show(v, limit), C["text"]

    def render(self, ev, phase):
        """Draws the stack and the working area.  phase is "take", "compute",
        "give" or "done"."""
        c = self.canvas
        c.delete("all")
        self.geom = g = self._geometry()
        self.slots = {}
        self._draw_headers()
        if self.machine is None:
            if self.stale:
                msg, color = ("The program has been edited.  Press Reset to assemble it.",
                              C["warn"])
            elif self.load_errors:
                msg, color = ("The program contains errors.  They are listed in the output "
                              "area below and marked red in the program.", C["error"])
            else:
                msg, color = "Open an assembler program.", C["dim"]
            c.create_text(g.work_x, g.head, text=msg, anchor="nw", width=g.work_w,
                          font=self.f_ui, fill=color)
            return
        if ev is None:
            snap, hide = self.machine.snapshot(), set()
        elif phase == "take":
            snap, hide = ev.before, {t.addr for t in ev.takes if t.pop}
        elif phase in ("compute", "give"):
            snap, hide = ev.mid, {x.addr for x in ev.gives}
        else:
            snap, hide = ev.after, set()
        self._draw_stack(snap, hide)
        self._draw_work(ev, phase)

    def _draw_headers(self):
        c, g = self.canvas, self.geom
        y = g.lh * 1.0
        c.create_text(g.pad, y, text="Stack", anchor="w", font=self.f_ui_b, fill=C["text"])
        c.create_text(g.work_x, y, text="Working area", anchor="w", font=self.f_ui_b,
                      fill=C["text"])
        x = g.stack_right + 1.5 * g.cw
        c.create_line(x, g.lh * 0.4, x, g.H - g.lh * 0.4, fill=C["sep"], width=2)

    def _draw_stack(self, snap, hide):
        c, g = self.canvas, self.geom
        cw, lh = g.cw, g.lh
        y = g.lh * 2.4
        c.create_text(g.pad, y, text="SP = %d" % snap.sp, anchor="w", font=self.f_code_b,
                      fill=C["sp"])
        c.create_text(g.pad + 11 * cw, y, text="LV = %d" % snap.lv, anchor="w",
                      font=self.f_code_b, fill=C["lv"])
        current = snap.frames[-1] if snap.frames else None
        limit = int(g.cell_w / cw) - 1
        top_addr = snap.sp + STALE_SHOWN
        for r in range(g.rows):
            addr = self.view_base + r
            if addr > top_addr:
                break
            x0, y0, x1, y1 = self._row_box(addr)
            ym = (y0 + y1) / 2
            if addr > snap.sp:              # free cell (maybe with an old value)
                c.create_rectangle(x0, y0, x1, y1, outline=C["faint"], dash=(3, 3))
                if addr not in hide:
                    text, _ = self._fmt(snap.value(addr), limit)
                    c.create_text((x0 + x1) / 2, ym, text=text, font=self.f_code,
                                  fill=C["faint"])
                c.create_text(g.x_addr, ym, text=str(addr), anchor="e", font=self.f_small,
                              fill=C["faint"])
                continue
            role = snap.role(addr)
            f = snap.frame_of(addr)
            fill = ROLE_FILL.get(role, C["bg"])
            over = role == "operand" and addr - f.base >= f.method.max_stack
            if over:                        # beyond .limit stack
                fill = C["errline"]
            if addr == snap.sp:
                fill = C["sp_fill"]
            elif current is not None and addr == snap.lv:
                fill = C["lv_fill"]
            c.create_rectangle(x0, y0, x1, y1, fill=fill, outline=C["grid"])
            if over:
                c.create_rectangle(x0 + 3, y0 + 3, x1 - 3, y1 - 3, outline=C["error"],
                                   dash=(4, 2))
                c.create_text(g.x_role, ym, text="> .limit stack", anchor="w",
                              font=self.f_small, fill=C["error"])
            if addr not in hide:
                text, color = self._fmt(snap.value(addr), limit)
                c.create_text((x0 + x1) / 2, ym, text=text, font=self.f_code, fill=color)
            c.create_text(g.x_addr, ym, text=str(addr), anchor="e", font=self.f_small,
                          fill=C["dim"])
            if role in ("arg", "local"):
                label = _local_label(f.method, addr - f.lv)
            else:
                label = {"return": "return addr", "savedlv": "saved LV"}.get(role, "")
            if label:
                own = f is current
                c.create_text(g.x_role, ym, text=label, anchor="w",
                              font=self.f_small if not own or role in ("return", "savedlv")
                              else self.f_code,
                              fill=C["text"] if own and role in ("arg", "local") else C["dim"])
        # the frames
        for i, f in enumerate(snap.frames):
            lo = f.lv
            hi = snap.frames[i + 1].lv - 1 if i + 1 < len(snap.frames) else snap.sp
            lo_v, hi_v = max(lo, self.view_base), min(hi, self.view_base + g.rows - 1)
            if lo_v > hi_v:
                continue
            yt = self._row_box(hi_v)[1]
            yb = self._row_box(lo_v)[3]
            own = f is current
            color = C["lv"] if own else C["dim"]
            xb = g.x_bracket
            c.create_line(xb + cw * 0.7, yt + 3, xb + cw * 0.7, yb - 3, fill=color, width=2)
            if hi_v == hi:
                c.create_line(xb, yt + 3, xb + cw * 0.7, yt + 3, fill=color, width=2)
            if lo_v == lo:
                c.create_line(xb, yb - 3, xb + cw * 0.7, yb - 3, fill=color, width=2)
            c.create_text(xb + cw * 1.6, (yt + yb) / 2, text=f.method.name, anchor="w",
                          font=self.f_code_b if own else self.f_code, fill=color)
            if i > 0 and lo_v == lo:
                c.create_line(g.x_addr - 3 * cw, yb, g.x_cell + g.cell_w + cw, yb,
                              fill=C["grid"], width=2, dash=(6, 3))
        # SP and LV
        for addr, color, name in ((snap.lv, C["lv"], "LV"), (snap.sp, C["sp"], "SP")):
            if addr < 0 or not self._visible(addr) or (name == "LV" and current is None):
                continue
            x0, y0, x1, y1 = self._row_box(addr)
            c.create_rectangle(x0, y0, x1, y1, outline=color, width=3)
            c.create_text(g.x_ptr, (y0 + y1) / 2, text=name + " ➜", anchor="w",
                          font=self.f_code_b, fill=color)
        # hints for cells that are not visible
        if self.view_base > 0:
            c.create_text(g.x_cell + g.cell_w / 2, g.bottom + lh * 0.55,
                          text="⋮  %d more cell%s below" % (self.view_base,
                                                            "" if self.view_base == 1 else "s"),
                          font=self.f_small, fill=C["dim"])
        if top_addr > self.view_base + g.rows - 1:
            c.create_text(g.x_cell + g.cell_w / 2, g.head - lh * 0.45,
                          text="⋮  more cells above", font=self.f_small, fill=C["dim"])
        # legend
        x = g.pad
        y = g.H - lh * 0.9
        sw = self.f_small.metrics("linespace") * 0.8
        for fill, text in ((C["arg"], "argument"), (C["local"], "local"),
                           (C["link"], "bookkeeping"), (C["operand"], "operand")):
            c.create_rectangle(x, y - sw / 2, x + sw, y + sw / 2, fill=fill, outline=C["grid"])
            x += sw + cw * 0.5
            c.create_text(x, y, text=text, anchor="w", font=self.f_small, fill=C["dim"])
            x += self.f_small.measure(text) + cw * 1.5

    def _token(self, cx, cy, value, kind, tag):
        """Draws a value in a box; returns the width of the box."""
        c, g = self.canvas, self.geom
        text, color = self._fmt(value, 26)
        w = max(self.f_code.measure(text) + 1.4 * g.cw, 3 * g.cw)
        h = g.row - 4
        fill, line = ((C["result"], C["result_line"]) if kind == "new" else
                      (C["token"], C["token_line"]))
        c.create_rectangle(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, fill=fill,
                           outline=line, width=2, tags=tag)
        c.create_text(cx, cy, text=text, font=self.f_code_b, fill=color, tags=tag)
        return w

    def _token_width(self, value):
        text, _ = self._fmt(value, 26)
        return max(self.f_code.measure(text) + 1.4 * self.geom.cw, 3 * self.geom.cw)

    def _draw_work(self, ev, phase):
        c, g = self.canvas, self.geom
        cw, lh = g.cw, g.lh
        x0 = g.work_x
        y = g.head
        width = g.work_w
        m = self.machine
        if ev is None:
            c.create_text(x0, y, text="Ready", anchor="nw", font=self.f_title,
                          fill=C["insn"])
            y += self.f_title.metrics("linespace") + lh * 0.5
            main = m.frames[0]
            text = ("The stack contains the frame of main.  Its argument, a reference to "
                    "the String array args, is in LV+0.%s  The two grey cells are the "
                    "bookkeeping cells of the frame: the return address and the saved "
                    "value of LV.  The operand stack of main starts above them.\n\n"
                    "Press Step to execute the first instruction, or Play to run the "
                    "program." % self._other_locals_text(main))
            c.create_text(x0, y, text=text, anchor="nw", width=width,
                          font=self.f_ui, fill=C["text"])
            self._draw_next(m.current_instruction())
            return
        insn = ev.insn
        title = insn.text if insn else "(end of method)"
        t = c.create_text(x0, y, text=title, anchor="nw", width=width, font=self.f_title,
                          fill=C["insn"])
        bx = c.bbox(t)
        y = bx[3] + lh * 0.4
        if insn is not None:
            caption = "line %d · in %s" % (insn.line, ev.method.name)
            if bx[2] + cw * 1.5 + self.f_ui_small.measure(caption) <= x0 + width:
                c.create_text(bx[2] + cw * 1.5, (bx[1] + bx[3]) / 2, text=caption,
                              anchor="w", font=self.f_ui_small, fill=C["dim"])
            else:                           # no room beside a long instruction
                t = c.create_text(x0, bx[3], text=caption, anchor="nw",
                                  font=self.f_ui_small, fill=C["dim"])
                y = c.bbox(t)[3] + lh * 0.4
        if ev.description:
            t = c.create_text(x0, y, text=ev.description, anchor="nw", width=width,
                              font=self.f_ui, fill=C["text"])
            y = c.bbox(t)[3] + lh * 1.0
        visible = phase in ("compute", "give", "done")
        styles = {"op": (self.f_code_b, C["text"]), "label": (self.f_code_b, C["label"]),
                  "true": (self.f_code_b, C["true"]), "false": (self.f_code_b, C["false"]),
                  "dim": (self.f_code, C["dim"]), None: (self.f_code, C["text"])}
        h = g.row - 4
        for line in ev.formula:
            x = x0 + cw * 2
            cy = y + g.row / 2
            for item in line:
                if item.kind == "text":
                    font, color = styles.get(item.style, styles[None])
                    c.create_text(x, cy, text=item.text, anchor="w", font=font, fill=color)
                    x += font.measure(item.text)
                else:
                    value = ev.slot_value(item.text)
                    w = self._token_width(value)
                    self.slots[item.text] = (x + w / 2, cy)
                    c.create_rectangle(x, cy - h / 2, x + w, cy + h / 2, outline=C["faint"],
                                       dash=(3, 3))
                    if visible:
                        self._token(x + w / 2, cy, value,
                                    "new" if item.text.startswith("#") else "take", "slot")
                    x += w
            y += g.row + lh * 0.45
        y += lh * 0.5
        if visible:
            note_colors = {"note": C["dim"], "warn": C["warn"], "output": C["output"]}
            for text, style in ev.notes:
                t = c.create_text(x0 + cw * 2, y, text=text, anchor="nw", width=width - 2 * cw,
                                  font=self.f_ui_small, fill=note_colors.get(style, C["dim"]))
                y = c.bbox(t)[3] + lh * 0.3
        if phase == "done" or ev.error:
            y += lh * 0.5
            for text, color, head in ((ev.error, C["error"], "Error"),
                                      (ev.warning, C["warn"], "Warning")):
                if text:
                    t = c.create_text(x0, y, text="%s: %s" % (head, text), anchor="nw",
                                      width=width, font=self.f_ui, fill=color)
                    y = c.bbox(t)[3] + lh * 0.5
        if phase == "done":
            self._draw_next(None if m.state != "running" else m.current_instruction())

    def _draw_next(self, insn):
        c, g = self.canvas, self.geom
        m = self.machine
        y = g.bottom + g.lh * 0.9
        if self.stale:
            text, color = ("The program has been edited.  Reset assembles it and starts "
                           "the simulation again.", C["warn"])
        elif m.state == "finished":
            text, color = ("The program has finished.  Back undoes the last instruction, "
                           "Reset runs the program again.", C["true"])
        elif m.state == "error":
            text, color = ("The simulation has stopped.  Back undoes the instruction, "
                           "Reset starts again.", C["error"])
        elif insn is None:
            text, color = "Next: the end of the method is reached", C["warn"]
        else:
            text, color = "Next (line %d):  %s" % (insn.line, insn.text), C["dim"]
        c.create_text(g.work_x, y, text=text, anchor="sw", width=g.work_w, font=self.f_ui,
                      fill=color)

    def make_flights(self, ev, phase):
        """Creates the boxes that move in the given phase."""
        flights = []
        if phase == "take":
            moves = [(t.value, self._cell_center(t.addr), self.slots.get("$%d" % i), "take")
                     for i, t in enumerate(ev.takes)]
        elif phase == "give":
            moves = [(x.value, self.slots.get(x.slot), self._cell_center(x.addr),
                      "new" if x.slot.startswith("#") else "take") for x in ev.gives]
        else:
            return flights
        for value, start, end, kind in moves:
            if start is None or end is None:
                continue
            self._token_count += 1
            tag = "flight%d" % self._token_count
            self._token(start[0], start[1], value, kind, tag)
            flights.append(SimpleNamespace(tag=tag, x0=start[0], y0=start[1], x1=end[0],
                                           y1=end[1], x=start[0], y=start[1]))
        return flights


def run(path, font_size=14, speed=5, note=None):
    root = tk.Tk()
    app = App(root, font_size=font_size, speed=speed)
    root.protocol("WM_DELETE_WINDOW", app.quit)
    if app.aqua:
        root.createcommand("::tk::mac::Quit", app.quit)     # ⌘Q and the menu
    root.update_idletasks()
    app.load(path)
    if note:
        app.message(note, "info")
    root.lift()
    root.attributes("-topmost", True)
    root.after(300, lambda: root.attributes("-topmost", False))
    root.focus_force()
    root.mainloop()
