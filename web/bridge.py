"""
The bridge between the web version of pytunium and the package pytunium.

The web version runs in the browser: Pyodide, which is Python compiled to
WebAssembly, executes the packages pytunium, pytunia and larkita, and the
page (index.html, app.js, editor.js) replaces the Tkinter window of gui.py
and editor.py.  The page imports this module and calls its functions; they
take strings and numbers and return JSON texts, so that no Python objects
have to be kept in JavaScript.

The functions do what the methods of gui.App and editor.Editor do with the
package: assembling a program (load_program), executing instructions
(Machine.step), and the parts of the editor that editing.py provides.  The
drawing, the animation and the keys are done by the page.
"""

import ast
import json
import os
import time

import pytunium
from pytunium import editing
from pytunium.keys import key_table
from pytunium.loader import load_program
from pytunium.machine import Machine
from pytunium.values import UNINIT, Ref, ReturnAddress, SavedLV

RETURNS = ("ireturn", "areturn", "return")
EXAMPLES = os.path.join(os.path.dirname(os.path.abspath(pytunium.__file__)), "examples")
GUI = os.path.join(os.path.dirname(os.path.abspath(pytunium.__file__)), "gui.py")

# the constants of gui.py that the page uses; gui.py imports Tkinter, which
# Pyodide does not have, so they are read from its source text
GUI_CONSTANTS = ("SPEED_MS", "STALE_SHOWN", "RETURNS", "TEMPLATE", "C")


class Session:
    """The program that has been assembled and the machine that executes it."""

    def __init__(self):
        self.program = None
        self.machine = None
        self.method_index = {}      # id(Method) -> its index in program.methods


SESSION = Session()


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def gui_constants():
    """The values of the constants GUI_CONSTANTS of gui.py."""
    with open(GUI, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    values = {}
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in GUI_CONSTANTS):
            continue
        value = node.value
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                and value.func.id == "dict" and not value.args):
            values[node.targets[0].id] = {k.arg: ast.literal_eval(k.value)
                                          for k in value.keywords}
        else:
            values[node.targets[0].id] = ast.literal_eval(value)
    missing = [name for name in GUI_CONSTANTS if name not in values]
    if missing:
        raise RuntimeError("gui.py does not define %s" % ", ".join(missing))
    return values


def web_key_table(aqua):
    """The key table of keys.py for the browser.  A browser does not pass
    Ctrl+Tab to the page and keeps the keys for a new window and for
    quitting, so completion uses Ctrl+Space, and the button New begins a new
    program."""
    if aqua:
        mod, ctrl_tab, complete = "⌘", "⌃Tab", "⌃Space, ⌥Space"
    else:
        mod, ctrl_tab, complete = "Ctrl+", "Ctrl+Tab, Ctrl+Space", "Ctrl+Space"
    table = []
    for section, rows in key_table(aqua):
        new_rows = []
        for keys, effect in rows:
            if keys in (mod + "Q", mod + "N"):
                continue
            if keys == ctrl_tab:
                keys = complete
            new_rows.append((keys, effect))
        table.append((section, new_rows))
    return table


def info():
    """What the page needs before a program is assembled: the version, the
    examples, the constants of gui.py, the key tables and the editing
    constants."""
    examples = sorted(name for name in os.listdir(EXAMPLES) if name.endswith(".jas"))
    return _dumps({
        "version": pytunium.__version__,
        "examples": examples,
        "gui": gui_constants(),
        "keys": {"aqua": web_key_table(True), "other": web_key_table(False)},
        "indent_width": editing.INDENT_WIDTH,
        "tab_size": editing.TAB_SIZE,
    })


def example(name):
    """The text of an example."""
    if name != os.path.basename(name) or not name.endswith(".jas"):
        raise ValueError("unknown example %r" % name)
    with open(os.path.join(EXAMPLES, name), encoding="utf-8", errors="replace") as f:
        return f.read()


# -- converting the objects of the machine into JSON ---------------------------

def _value(v):
    """A value of a cell: None, or the pair (kind, text), where kind gives the
    color (see App._fmt in gui.py)."""
    if v is None:
        return None
    if v is UNINIT:
        kind = "uninit"
    elif isinstance(v, (ReturnAddress, SavedLV)):
        kind = "link"
    elif isinstance(v, Ref):
        kind = "ref"
    else:
        kind = "plain"
    return [kind, str(v)]


def _insn(insn):
    if insn is None:
        return None
    callee = insn.args[0].name if insn.op == "invokestatic" and insn.args else None
    return {"line": insn.line, "text": insn.text, "op": insn.op,
            "supported": insn.supported, "callee": callee}


def _frame(f):
    return [SESSION.method_index[id(f.method)], f.lv, f.n_args, f.n_locals]


def _snapshot(s):
    return {"memory": [_value(v) for v in s.memory], "sp": s.sp, "lv": s.lv,
            "frames": [_frame(f) for f in s.frames]}


def _report(ev):
    """The messages that App._report writes into the output area for the
    event: triples (kind, text, index), where kind is "out" or "err" for the
    output of the program, and "error", "warn" or "info" for a message, and
    index is the index of the event (Back removes the messages again)."""
    m = SESSION.machine
    result = []
    if ev.output and ev.stream == "out":
        result.append(["out", ev.output])
    elif ev.output:
        result.append(["err", ev.output])
    where = ("line %d: " % ev.insn.line) if ev.insn else ""
    if ev.error:
        result.append(["error", where + ev.error])
    if ev.warning:
        result.append(["warn", where + ev.warning])
    if ev.finished:
        result.append(["info", "The program has finished after %d steps." % m.steps])
        for line in m.usage_report():
            result.append(["info", "  " + line])
    return [r + [ev.index] for r in result]


def _event(ev):
    snaps, index = [], {}
    for s in (ev.before, ev.mid, ev.after):
        if id(s) not in index:
            index[id(s)] = len(snaps)
            snaps.append(_snapshot(s))
    return {
        "insn": _insn(ev.insn),
        "method": SESSION.method_index[id(ev.method)],
        "snaps": snaps,
        "before": index[id(ev.before)], "mid": index[id(ev.mid)],
        "after": index[id(ev.after)],
        "description": ev.description,
        "takes": [{"addr": t.addr, "value": _value(t.value), "pop": t.pop} for t in ev.takes],
        "gives": [{"addr": g.addr, "value": _value(g.value), "slot": g.slot} for g in ev.gives],
        "formula": [[[item.kind, item.text, item.style] for item in line]
                    for line in ev.formula],
        "notes": [list(note) for note in ev.notes],
        "warning": ev.warning, "error": ev.error, "finished": ev.finished,
        "next": _insn(ev.next), "index": ev.index,
        "report": _report(ev),
    }


def _state():
    """The state of the machine that the controls, the status line and the
    stack need."""
    m = SESSION.machine
    if m is None:
        return None
    return {"state": m.state, "steps": m.steps, "can_back": m.can_go_back(),
            "depth": len(m.frames), "method": m.method.name, "line": m.current_line(),
            "next": _insn(m.current_instruction()), "memlen": len(m.memory),
            "snap": _snapshot(m.snapshot())}


# -- assembling and executing --------------------------------------------------

def assemble(text, filename):
    """Assembles the program (App._assemble) and starts the simulation."""
    result = load_program(text, filename)
    SESSION.program = program = result.program
    SESSION.machine = None
    answer = {"errors": [list(e) for e in result.errors],
              "warnings": [list(w) for w in result.warnings],
              "checked": result.checked_by_pytunia, "program": None, "state": None}
    if program is not None:
        SESSION.method_index = {id(m): i for i, m in enumerate(program.methods)}
        answer["program"] = {
            "methods": [{"name": m.name, "max_stack": m.max_stack,
                         "local_names": list(m.local_names)} for m in program.methods],
            "instruction_lines": sorted(program.instruction_lines()),
        }
    if not result.errors:
        SESSION.machine = Machine(program)
        answer["state"] = _state()
    return _dumps(answer)


def step():
    """Executes the next instruction."""
    ev = SESSION.machine.step()
    return _dumps({"event": _event(ev), "state": _state()})


def back():
    """App.back: undoes the last instruction.  The event is the one of the
    step before (None at the beginning)."""
    ev = SESSION.machine.back()
    return _dumps({"event": None if ev is None else _event(ev), "state": _state()})


def back_over():
    """App.back_over: like back, but if the last instruction has returned
    from a method, the whole call is undone."""
    ev = SESSION.machine.back_over()
    return _dumps({"event": None if ev is None else _event(ev), "state": _state()})


def back_out():
    """App.back_out: undoes the call of the current method."""
    ev = SESSION.machine.back_out()
    return _dumps({"event": None if ev is None else _event(ev), "state": _state()})


def _at_end_of_call(depth):
    """App._at_end_of_call: True if the next instruction returns from the
    call that Step Over or Step Out executes."""
    m = SESSION.machine
    insn = m.current_instruction()
    return len(m.frames) == depth + 1 and insn is not None and insn.op in RETURNS


def _stops_play(ev, breakpoints, reports):
    """App._stops_play."""
    if ev.error or ev.warning or ev.finished or SESSION.machine.state != "running":
        return True
    if ev.next is not None and ev.next.line in breakpoints:
        reports.append(["info", "Stopped at the breakpoint in line %d." % ev.next.line,
                        ev.index])
        return True
    return False


def turbo(call_depth, breakpoints, budget_ms):
    """App._turbo: executes instructions without animation for budget_ms
    milliseconds.  call_depth is the depth of Step Over or Step Out (-1 while
    playing); breakpoints is a JSON list of lines.  The answer contains the
    last event, the messages of all events, and whether playing stops."""
    m = SESSION.machine
    lines = set(json.loads(breakpoints))
    end = time.perf_counter() + budget_ms / 1000
    stop = False
    ev = None
    reports = []
    while m.state == "running":
        if call_depth >= 0 and _at_end_of_call(call_depth):
            break
        ev = m.step()
        reports += _report(ev)
        if _stops_play(ev, lines, reports):
            stop = True
            break
        if time.perf_counter() > end:
            break
    return _dumps({"event": None if ev is None else _event(ev), "reports": reports,
                   "stop": stop, "state": _state()})


# -- the editor ----------------------------------------------------------------

def highlight(lines):
    """editing.highlight_spans for every line of the JSON list lines."""
    return _dumps([editing.highlight_spans(line) for line in json.loads(lines)])


def complete(text, row, col):
    """editing.complete at column col of line row (counted from 0)."""
    comp = editing.complete(text.split("\n"), row, col)
    if comp is None:
        return "null"
    return _dumps({"start": comp.start, "common": comp.common_prefix(),
                   "candidates": [[c.insert, c.label, c.detail, c.hint, c.simulated]
                                  for c in comp.candidates]})


def newline_indent(before):
    return editing.newline_indent(before)


def tab_spaces(before):
    """The number of blanks that Tab inserts after the text before."""
    return editing.spaces_to_tab_stop(editing.visual_column(before))


def indent_lines(lines, direction):
    old = json.loads(lines)
    return _dumps(editing.indent_lines(old) if direction > 0 else editing.unindent_lines(old))


def toggle_comment(lines):
    return _dumps(editing.toggle_comment(json.loads(lines)))


def word_start(before):
    return editing.word_start(before)


def word_end(after):
    return editing.word_end(after)


def is_instruction_line(line):
    return editing.is_instruction_line(line)
