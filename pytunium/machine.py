"""
The simulated Java virtual machine.

The memory model follows Chapter 12 of the lecture notes: there is one stack,
the register SP points to its top cell and the register LV points to the first
argument of the method that is currently executed.  A stack frame looks like
this (L is the number of local variables given by ".limit locals" or by the
names of ".locals"):

    LV+L+2 ...           the operand stack of the method
    LV+L+1               the value of LV of the calling method (saved LV)
    LV+L                 where the caller continues (return address)
    LV+n ... LV+L-1      the other local variables
    LV+0 ... LV+n-1      the n arguments of the method

When a method is called, its arguments are already on top of the operand stack
of the caller.  They become the first local variables of the new frame, so LV
points to the first argument.  When the method returns, the frame is removed
and its result replaces the arguments.

Each call of Machine.step() executes one instruction and returns an Event that
describes what happened: which cells were taken from the stack, which cells
were written, and a formula that shows the computation.  The user interface
animates these events.

Machine.back() undoes the last step.  The machine is deterministic, so the
complete history needs no copy of every state: every CHECKPOINT_INTERVAL
steps, the state is saved, and back() restores the last checkpoint before the
step and executes the instructions from there again.  This also gives back
the Event of the step before, which the user interface shows.
Machine.back_over() and Machine.back_out() undo a whole method call at once:
every frame knows the number of steps that had been executed before its
method was called.
"""

import operator
from dataclasses import dataclass, field

from .program import INT_TYPES
from .values import (UNINIT, NULL, Ref, StringRef, PrintStreamRef, ArrayRef,
                     ReturnAddress, SavedLV, int32, java_div, java_rem, is_int,
                     type_name, INT_MIN)

VERIFY = " The bytecode verifier of the JVM would reject this program."

# back() executes at most this number of instructions again
CHECKPOINT_INTERVAL = 1000


class MachineError(Exception):
    """An error that stops the simulation.  ``exception`` is the text that
    the JVM would print on the standard error stream, if any."""

    def __init__(self, message, exception=None):
        super().__init__(message)
        self.message = message
        self.exception = exception


@dataclass(frozen=True, eq=False)
class Frame:
    method: object          # the Method that is executed in this frame
    lv: int                 # the address of the first argument
    n_args: int             # number of arguments
    n_locals: int           # number of local variables (including arguments)
    call_step: int = 0      # number of steps executed before the call (back_over, back_out)

    @property
    def link(self):
        """The address of the return address."""
        return self.lv + self.n_locals

    @property
    def base(self):
        """The address of the first cell of the operand stack."""
        return self.lv + self.n_locals + 2


@dataclass(frozen=True)
class Snapshot:
    """The state of the stack at one moment."""
    memory: tuple           # the contents of all cells, also above SP
    sp: int                 # address of the top cell (-1 if empty)
    lv: int
    frames: tuple           # the frames, from main upwards

    def frame_of(self, addr):
        """The frame that contains the cell at addr."""
        for f in reversed(self.frames):
            if addr >= f.lv:
                return f
        return None

    def role(self, addr):
        """What the cell at addr is used for: "arg", "local", "return",
        "savedlv", "operand" or "free" (above SP)."""
        if addr > self.sp:
            return "free"
        f = self.frame_of(addr)
        if f is None:
            return "free"
        k = addr - f.lv
        if k < f.n_args:
            return "arg"
        if k < f.n_locals:
            return "local"
        if k == f.n_locals:
            return "return"
        if k == f.n_locals + 1:
            return "savedlv"
        return "operand"

    def value(self, addr):
        return self.memory[addr] if 0 <= addr < len(self.memory) else None


@dataclass
class Take:
    """A value taken from the stack into the working area."""
    addr: int
    value: object
    pop: bool               # popped (True) or only copied (False)


@dataclass
class Give:
    """A value written from the working area into a cell."""
    addr: int
    value: object
    slot: str               # "$i": the i-th Take; "#j": the j-th new value


@dataclass
class Item:
    """A piece of a formula: plain text or a slot that shows a value."""
    kind: str               # "text" or "slot"
    text: str               # the text, or the name of the slot ("$0", "#0")
    style: str = None       # "op", "label", "true", "false", "dim"


def T(text, style=None):
    return Item("text", text, style)


def S(slot):
    return Item("slot", slot)


@dataclass
class Event:
    insn: object            # the Instruction (None: ran past the end)
    method: object          # the Method that contains it
    before: Snapshot
    mid: Snapshot = None    # after taking the operands, before writing results
    after: Snapshot = None
    description: str = ""
    takes: list = field(default_factory=list)
    gives: list = field(default_factory=list)
    formula: list = field(default_factory=list)     # lines of Items
    notes: list = field(default_factory=list)       # pairs (text, style)
    output: str = None      # text printed by the program
    stream: str = "out"     # "out" or "err"
    warning: str = None
    error: str = None
    finished: bool = False
    jumped: bool = False
    next: object = None     # the instruction that will be executed next
    index: int = 0          # the number of steps executed before this one

    def slot_value(self, slot):
        if slot.startswith("$"):
            return self.takes[int(slot[1:])].value
        for g in self.gives:
            if g.slot == slot:
                return g.value
        return None


_BINOPS = {
    "iadd": ("+", "Pops two ints a and b and pushes their sum a + b."),
    "isub": ("-", "Pops two ints a and b (b is on top) and pushes the difference a - b."),
    "imul": ("*", "Pops two ints a and b and pushes their product a * b."),
    "idiv": ("/", "Pops two ints a and b (b is on top) and pushes the quotient a / b. "
                  "Java rounds the quotient towards 0."),
    "irem": ("%", "Pops two ints a and b (b is on top) and pushes the remainder a % b. "
                  "In Java, the remainder has the sign of a."),
    "iand": ("&", "Pops two ints a and b and pushes their bitwise and."),
    "ior": ("|", "Pops two ints a and b and pushes their bitwise or."),
    "ixor": ("^", "Pops two ints a and b and pushes their bitwise exclusive or."),
    "ishl": ("<<", "Pops two ints a and b (b is on top) and shifts a to the left "
                   "by b[4:0] bits, i.e. by the lowest 5 bits of b."),
    "ishr": (">>", "Pops two ints a and b (b is on top) and shifts a to the right "
                   "by b[4:0] bits.  This is an arithmetic shift: the sign is kept."),
    "iushr": (">>>", "Pops two ints a and b (b is on top) and shifts a to the right "
                     "by b[4:0] bits, filling in zeros (logical shift)."),
}

_IF = {
    "ifeq": ("==", operator.eq, "is equal to 0"),
    "ifne": ("!=", operator.ne, "is not 0"),
    "iflt": ("<", operator.lt, "is less than 0"),
    "ifle": ("<=", operator.le, "is less than or equal to 0"),
    "ifgt": (">", operator.gt, "is greater than 0"),
    "ifge": (">=", operator.ge, "is greater than or equal to 0"),
}

_IF_ICMP = {
    "if_icmpeq": ("==", operator.eq, "a is equal to b"),
    "if_icmpne": ("!=", operator.ne, "a is not equal to b"),
    "if_icmplt": ("<", operator.lt, "a is less than b"),
    "if_icmple": ("<=", operator.le, "a is less than or equal to b"),
    "if_icmpgt": (">", operator.gt, "a is greater than b"),
    "if_icmpge": (">=", operator.ge, "a is greater than or equal to b"),
}


def _plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


class Machine:
    def __init__(self, program):
        self.program = program
        self.reset()

    # -- state ---------------------------------------------------------------

    def reset(self):
        """Starts the program again: the stack contains the frame of main."""
        main = self.program.main
        if main is None:
            raise ValueError("the program has no method main")
        n = len(main.params)
        n_locals = max(main.max_locals, n)
        self.memory = [ArrayRef("String[]")] + [UNINIT] * (n_locals - n)
        self.memory += [ReturnAddress(None, 0, 0), SavedLV(None)]
        self.sp = len(self.memory) - 1
        self.lv = 0
        self.frames = [Frame(main, 0, n, n_locals)]
        self.pc = 0                 # index of the next instruction in its method
        self.steps = 0
        self.state = "running"      # "running", "finished" or "error"
        self.max_operands = {self._key(main): 0}
        self.warned = set()         # methods whose .limit stack was exceeded
        self._ev = None
        self.last_event = None      # the Event of the last step (None: no step)
        # the states after 0, CHECKPOINT_INTERVAL, 2 * CHECKPOINT_INTERVAL, ... steps
        self._checkpoints = [self._save()]

    def _save(self):
        """The complete state of the machine, for back()."""
        return (tuple(self.memory), self.sp, self.lv, tuple(self.frames), self.pc,
                self.steps, self.state, dict(self.max_operands), frozenset(self.warned))

    def _restore(self, saved):
        (memory, self.sp, self.lv, frames, self.pc, self.steps, self.state,
         max_operands, warned) = saved
        self.memory, self.frames = list(memory), list(frames)
        self.max_operands, self.warned = dict(max_operands), set(warned)
        self._ev = None
        self.last_event = None

    @staticmethod
    def _key(method):
        return method.name, method.descriptor

    @property
    def frame(self):
        return self.frames[-1]

    @property
    def method(self):
        return self.frames[-1].method

    def current_instruction(self):
        """The instruction that will be executed next (None if the program
        has stopped or runs past the end of its method)."""
        if self.state != "running":
            return None
        code = self.method.code
        return code[self.pc] if self.pc < len(code) else None

    def current_line(self):
        insn = self.current_instruction()
        if insn is not None:
            return insn.line
        return self.method.end_line if self.state == "running" else None

    def snapshot(self):
        return Snapshot(tuple(self.memory), self.sp, self.lv, tuple(self.frames))

    def operand_count(self):
        return self.sp - self.frame.base + 1

    def usage_report(self):
        """For every method that has been executed, the maximal number of
        values on its operand stack, compared to .limit stack."""
        lines = []
        for m in self.program.methods:
            used = self.max_operands.get(self._key(m))
            if used is None:
                continue
            verdict = "ok" if used <= m.max_stack else "too small!"
            lines.append("%s: at most %s on the operand stack, .limit stack is %d (%s)"
                         % (m.name, _plural(used, "value"), m.max_stack, verdict))
        return lines

    # -- executing instructions ---------------------------------------------

    def step(self):
        """Executes the next instruction and returns an Event."""
        if self.state != "running":
            raise RuntimeError("the program is not running")
        insn = self.current_instruction()
        ev = Event(insn, self.method, self.snapshot(), index=self.steps)
        self._ev = self.last_event = ev
        saved = (list(self.memory), self.sp, self.lv, list(self.frames), self.pc)
        self._next_pc = self.pc + 1
        try:
            if insn is None:
                raise MachineError("Execution has reached the end of the method %s "
                                   "without a return instruction." % self.method.name
                                   + VERIFY)
            if not insn.supported:
                raise MachineError("'%s' is not supported by the simulator: %s."
                                   % (insn.text, insn.reason))
            self._execute(insn)
        except MachineError as e:
            # show the state before the instruction, and the formula as text
            ev.formula = [[self._as_text(ev, item) for item in line]
                          for line in ev.formula]
            ev.takes, ev.gives = [], []
            self.memory, self.sp, self.lv, self.frames, self.pc = saved
            ev.mid = ev.after = ev.before
            ev.error = e.message
            if e.exception:
                ev.output, ev.stream = e.exception + "\n", "err"
            self.state = "error"
            return ev
        if self.state == "running":
            self.pc = self._next_pc
        self.steps += 1
        ev.after = self.snapshot()
        if ev.mid is None:
            ev.mid = ev.after
        self._check_stack(ev)
        ev.next = self.current_instruction()
        if (self.state == "running" and self.steps % CHECKPOINT_INTERVAL == 0
                and self.steps // CHECKPOINT_INTERVAL == len(self._checkpoints)):
            self._checkpoints.append(self._save())
        return ev

    def can_go_back(self):
        """True if there is a step that back() can undo."""
        return self.steps > 0 or self.state == "error"

    def back(self):
        """Undoes the last call of step(): the machine is in the state it was
        in before.  After an error, this is the state before the instruction
        that failed, so the machine is running again.  Returns the Event of
        the step that led to this state, as step() returned it, or None if no
        instruction has been executed.  Can be called until the beginning of
        the program is reached."""
        if not self.can_go_back():
            raise RuntimeError("no instruction has been executed")
        # a step that fails does not count
        return self._back_to(self.steps if self.state == "error" else self.steps - 1)

    def back_over(self):
        """Like back(), but if the last instruction has returned from a
        method, the whole call is undone: the machine is in the state before
        the call, and invokestatic is the next instruction again."""
        ev = self.last_event
        if (self.state != "error" and ev is not None and ev.insn is not None
                and ev.insn.op in ("ireturn", "areturn", "return") and not ev.finished):
            # the frame of the method that has returned
            return self._back_to(ev.before.frames[-1].call_step)
        return self.back()

    def can_back_out(self):
        """True if back_out() can undo the call of the current method, i.e.
        the current method is not main."""
        return len(self.frames) > 1

    def back_out(self):
        """Step Out backwards: undoes the call of the current method and
        everything that has been executed in it.  The machine is in the state
        before the call, and invokestatic is the next instruction again.
        Returns the Event of the step before the call."""
        if not self.can_back_out():
            raise RuntimeError("main has no caller")
        return self._back_to(self.frames[-1].call_step)

    def _back_to(self, target):
        """Goes back to the state after the given number of steps; returns
        the Event of the last of them (None if target is 0)."""
        if target == 0:
            self._restore(self._checkpoints[0])
            return None
        # the checkpoints after the current state stay valid, since the
        # machine executes the same instructions again
        self._restore(self._checkpoints[(target - 1) // CHECKPOINT_INTERVAL])
        while self.steps < target - 1:
            self.step()
        return self.step()

    @staticmethod
    def _as_text(ev, item):
        if item.kind != "slot":
            return item
        if item.text.startswith("$") and int(item.text[1:]) < len(ev.takes):
            return T(str(ev.takes[int(item.text[1:])].value), "op")
        v = ev.slot_value(item.text)
        return T("?" if v is None else str(v), "op")

    def _check_stack(self, ev):
        if self.state != "running":
            return
        f = self.frame
        count = self.sp - f.base + 1
        key = self._key(f.method)
        self.max_operands[key] = max(self.max_operands.get(key, 0), count)
        pushed = any(g.addr >= f.base for g in ev.gives)
        if count > f.method.max_stack and pushed and key not in self.warned:
            # warn once per method; the stack shows the cells beyond the limit
            self.warned.add(key)
            ev.warning = ("The operand stack of %s now holds %s, but .limit stack is %d."
                          % (f.method.name, _plural(count, "value"), f.method.max_stack)
                          + VERIFY)

    def _execute(self, insn):
        op = insn.op
        if op in _BINOPS:
            self._binop(insn)
        elif op in _IF:
            self._if(insn)
        elif op in _IF_ICMP:
            self._if_icmp(insn)
        else:
            getattr(self, "_op_" + op)(insn)

    # -- helpers ---------------------------------------------------------------

    def _describe(self, text):
        self._ev.description = text

    def _formula(self, *lines):
        self._ev.formula = [list(line) for line in lines]

    def _note(self, text, style="note"):
        self._ev.notes.append((text, style))

    def _set(self, addr, value):
        """Writes a cell without showing it as a result."""
        while len(self.memory) <= addr:
            self.memory.append(None)
        self.memory[addr] = value

    def _write(self, addr, value, slot):
        """Writes a value from the working area into the cell at addr."""
        if self._ev.mid is None:
            self._ev.mid = self.snapshot()
        self._set(addr, value)
        self._ev.gives.append(Give(addr, value, slot))

    def _push(self, value, slot):
        self._write(self.sp + 1, value, slot)
        self.sp += 1

    def _new(self, value):
        """Pushes a value that is computed in the working area; returns the
        name of its slot."""
        slot = "#%d" % sum(1 for g in self._ev.gives if g.slot.startswith("#"))
        self._push(value, slot)
        return slot

    def _need(self, n):
        have = self.operand_count()
        if have < n:
            raise MachineError("'%s' needs %s on the operand stack, but there %s."
                               % (self._ev.insn.text, _plural(n, "value"),
                                  "is only 1" if have == 1 else
                                  "are none" if have <= 0 else "are only %d" % have)
                               + VERIFY)

    def _take(self, n):
        """Pops the top n values; returns them from bottom to top."""
        self._need(n)
        values = []
        for addr in range(self.sp - n + 1, self.sp + 1):
            v = self.memory[addr]
            self._ev.takes.append(Take(addr, v, True))
            values.append(v)
        self.sp -= n
        return values

    def _take_ints(self, n):
        values = self._take(n)
        for v in values:
            if not is_int(v):
                raise MachineError("'%s' expects int values on the stack, but found %s."
                                   % (self._ev.insn.text, type_name(v)) + VERIFY)
        return values

    def _copy(self, addr):
        v = self.memory[addr]
        self._ev.takes.append(Take(addr, v, False))
        return v

    def _local(self, k):
        """The address of local variable k."""
        f = self.frame
        if k >= f.n_locals:
            raise MachineError("Local variable %d does not exist: the frame of %s has "
                               "only %s (%s)."
                               % (k, f.method.name, _plural(f.n_locals, "local variable"),
                                  f.method.locals_directive) + VERIFY)
        return f.lv + k

    def _var(self, k):
        """Local variable k of the current method, for descriptions: its
        name if it has one (".locals"), otherwise its number."""
        name = self.method.local_name(k)
        return "local variable %s" % (k if name is None else name)

    def _var_terms(self, k, addr):
        """Local variable k (in the cell addr) in a formula: "LV+1  (cell 5)",
        or "s  (LV+1, cell 5)" if it has the name s."""
        name = self.method.local_name(k)
        if name is None:
            return [T("LV+%d" % k, "label"), T("  (cell %d)" % addr, "dim")]
        return [T(name, "label"), T("  (LV+%d, cell %d)" % (k, addr), "dim")]

    def _jump(self, label):
        self._next_pc = self.method.labels[label]
        self._ev.jumped = True

    def _check_type(self, v, descriptor, what):
        ok = is_int(v) if descriptor in INT_TYPES else isinstance(v, Ref)
        if not ok:
            raise MachineError("%s must be %s, but it is %s."
                               % (what, "an int" if descriptor in INT_TYPES
                                  else "a reference", type_name(v)) + VERIFY)

    # -- arithmetic -------------------------------------------------------------

    def _binop(self, insn):
        sym, desc = _BINOPS[insn.op]
        self._describe(desc)
        a, b = self._take_ints(2)
        if insn.op in ("idiv", "irem") and b == 0:
            self._formula([S("$0"), T(" %s " % sym, "op"), S("$1")])
            raise MachineError("Division by zero: the JVM throws an ArithmeticException, "
                               "which ends the program.",
                               'Exception in thread "main" '
                               'java.lang.ArithmeticException: / by zero')
        op = insn.op
        if op == "iadd":
            exact = a + b
        elif op == "isub":
            exact = a - b
        elif op == "imul":
            exact = a * b
        elif op == "idiv":
            exact = java_div(a, b)
        elif op == "irem":
            exact = java_rem(a, b)
        elif op == "iand":
            exact = a & b
        elif op == "ior":
            exact = a | b
        elif op == "ixor":
            exact = a ^ b
        elif op == "ishl":
            exact = a << (b & 31)
        elif op == "ishr":
            exact = a >> (b & 31)
        else:
            exact = (a % 2**32) >> (b & 31)
        r = int32(exact)
        self._new(r)
        self._formula([S("$0"), T(" %s " % sym, "op"), S("$1"), T(" = ", "op"), S("#0")])
        if op in ("iadd", "isub", "imul") and r != exact:
            self._note("The exact result %d does not fit into 32 bits: only its lowest "
                       "32 bits are kept (overflow)." % exact, "warn")
        elif op == "idiv" and a % b != 0 and (a < 0) != (b < 0):
            self._note("Java rounds towards 0.  In Python, %d // %d would be %d."
                       % (a, b, a // b))
        elif op == "idiv" and a == INT_MIN and b == -1:
            self._note("The exact result %d does not fit into 32 bits (overflow)." % -a,
                       "warn")
        elif op == "irem" and r != a % b:
            self._note("The remainder has the sign of a.  In Python, %d %% %d would be %d."
                       % (a, b, a % b))
        elif op in ("ishl", "ishr", "iushr"):
            if not 0 <= b <= 31:
                self._note("Only the lowest 5 bits of b are used: %d & 31 = %d."
                           % (b, b & 31))
            if op == "ishl" and r != exact:
                self._note("Bits that are shifted out of the 32 bits are lost.", "warn")
        elif op in ("iand", "ior", "ixor") and 0 <= a < 2**16 and 0 <= b < 2**16:
            width = 8 if max(a, b) < 256 else 16
            self._note("In binary:  %s %s %s = %s"
                       % (format(a, "0%db" % width), sym, format(b, "0%db" % width),
                          format(r, "0%db" % width)))

    def _op_ineg(self, insn):
        self._describe("Pops an int a and pushes -a.")
        (a,) = self._take_ints(1)
        r = int32(-a)
        self._new(r)
        self._formula([T("-", "op"), S("$0"), T(" = ", "op"), S("#0")])
        if r != -a:
            self._note("-(%d) does not fit into 32 bits (overflow)." % a, "warn")

    def _op_iinc(self, insn):
        k, c = insn.args
        addr = self._local(k)
        self._describe("Adds the constant %d to %s, i.e. to the cell "
                       "LV+%d = %d.  The stack is not changed." % (c, self._var(k), k, addr))
        v = self._copy(addr)
        self._check_local(v, k, True)
        r = int32(v + c)
        self._write(addr, r, "#0")
        name = self.method.local_name(k)
        self._formula([T("LV+%d" % k if name is None else name, "label"), T(" := "),
                       S("$0"), T(" + %d = " % c if c >= 0 else " - %d = " % -c, "op"),
                       S("#0")])

    # -- constants ----------------------------------------------------------------

    def _push_constant(self, value, desc):
        self._describe(desc)
        self._new(value)
        self._formula([T("constant "), S("#0")])

    def _op_iconst(self, insn):
        self._push_constant(insn.args[0], "Pushes the int constant %d." % insn.args[0])

    def _op_bipush(self, insn):
        self._push_constant(insn.args[0], "Pushes the byte %d onto the stack (as an int)."
                            % insn.args[0])

    def _op_sipush(self, insn):
        self._push_constant(insn.args[0], "Pushes the short %d onto the stack (as an int)."
                            % insn.args[0])

    def _op_ldc(self, insn):
        kind, value = insn.args
        if kind == "int":
            self._push_constant(value, "Pushes the int constant %d, which is stored in "
                                       "the constant pool." % value)
        else:
            ref = StringRef(value)
            self._push_constant(ref, "Pushes a reference to the string %s.  The string "
                                     "itself is stored in the constant pool." % ref)

    def _op_aconst_null(self, insn):
        self._push_constant(NULL, "Pushes the reference null.")

    # -- local variables ------------------------------------------------------------

    def _check_local(self, v, k, want_int):
        var = self._var(k)
        if v is UNINIT:
            raise MachineError("%s is read before a value has been stored in it."
                               % (var[0].upper() + var[1:]) + VERIFY)
        if want_int and not is_int(v):
            raise MachineError("'%s' expects an int in %s, but it "
                               "contains %s (use aload for references)."
                               % (self._ev.insn.text, var, type_name(v)) + VERIFY)
        if not want_int and is_int(v):
            raise MachineError("'%s' expects a reference in %s, but it "
                               "contains %s (use iload for ints)."
                               % (self._ev.insn.text, var, type_name(v)) + VERIFY)

    def _load(self, insn, want_int):
        k = insn.args[0]
        addr = self._local(k)
        self._describe("Pushes a copy of %s, i.e. of the cell "
                       "LV+%d = %d, onto the stack." % (self._var(k), k, addr))
        v = self._copy(addr)
        self._check_local(v, k, want_int)
        self._push(v, "$0")
        self._formula(self._var_terms(k, addr) + [T(" = "), S("$0")])

    def _store(self, insn, want_int):
        k = insn.args[0]
        addr = self._local(k)
        self._describe("Pops the value on top of the stack and stores it in %s, "
                       "i.e. in the cell LV+%d = %d." % (self._var(k), k, addr))
        (v,) = self._take(1)
        if want_int and not is_int(v):
            raise MachineError("'%s' expects an int on top of the stack, but found %s "
                               "(use astore for references)."
                               % (insn.text, type_name(v)) + VERIFY)
        if not want_int and not isinstance(v, Ref):
            raise MachineError("'%s' expects a reference on top of the stack, but found "
                               "%s (use istore for ints)." % (insn.text, type_name(v))
                               + VERIFY)
        self._write(addr, v, "$0")
        self._formula(self._var_terms(k, addr) + [T(" := "), S("$0")])

    def _op_iload(self, insn):
        self._load(insn, True)

    def _op_aload(self, insn):
        self._load(insn, False)

    def _op_istore(self, insn):
        self._store(insn, True)

    def _op_astore(self, insn):
        self._store(insn, False)

    # -- the stack ----------------------------------------------------------------------

    def _op_dup(self, insn):
        self._describe("Duplicates the value on top of the stack.")
        self._need(1)
        v = self._copy(self.sp)
        self._push(v, "$0")
        self._formula([T("duplicate "), S("$0")])

    def _op_pop(self, insn):
        self._describe("Removes the value on top of the stack.")
        self._take(1)
        self._formula([T("discard "), S("$0")])
        self._note("The value is not erased: only SP is decremented.  The value stays in "
                   "the cell above SP until it is overwritten.")

    def _op_swap(self, insn):
        self._describe("Swaps the two values on top of the stack.")
        a, b = self._take(2)
        self._push(b, "$1")
        self._push(a, "$0")
        self._formula([S("$0"), T("  ⇄  ", "op"), S("$1")])

    def _op_nop(self, insn):
        self._describe("Does nothing (no operation).")
        self._formula([T("nothing happens", "dim")])

    # -- jumps ---------------------------------------------------------------------------

    def _decision(self, cond, label):
        if cond:
            self._jump(label)
            return [T("→ jump to "), T(label, "label")]
        return [T("→ continue with the next instruction")]

    def _op_goto(self, insn):
        label = insn.args[0]
        self._describe("Continues the execution at the label %s." % label)
        self._jump(label)
        self._formula([T("jump to "), T(label, "label")])

    def _if(self, insn):
        rel, test, words = _IF[insn.op]
        label = insn.args[0]
        self._describe("Pops an int a and jumps to the label %s if a %s.  Otherwise, "
                       "the execution continues with the next instruction."
                       % (label, words))
        (a,) = self._take_ints(1)
        cond = test(a, 0)
        self._formula([S("$0"), T(" %s 0" % rel, "op"), T("  ?  "),
                       T(str(cond).lower(), str(cond).lower())],
                      self._decision(cond, label))

    def _if_icmp(self, insn):
        rel, test, words = _IF_ICMP[insn.op]
        label = insn.args[0]
        self._describe("Pops two ints a and b (b is on top) and jumps to the label %s "
                       "if %s.  Otherwise, the execution continues with the next "
                       "instruction." % (label, words))
        a, b = self._take_ints(2)
        cond = test(a, b)
        self._formula([S("$0"), T(" %s " % rel, "op"), S("$1"), T("  ?  "),
                       T(str(cond).lower(), str(cond).lower())],
                      self._decision(cond, label))

    def _take_refs(self, n):
        values = self._take(n)
        for v in values:
            if not isinstance(v, Ref):
                raise MachineError("'%s' expects references on the stack, but found %s."
                                   % (self._ev.insn.text, type_name(v)) + VERIFY)
        return values

    def _op_if_acmpeq(self, insn, negate=False):
        label = insn.args[0]
        self._describe("Pops two references and jumps to the label %s if they %s the "
                       "same object." % (label, "do not refer to" if negate else "refer to"))
        a, b = self._take_refs(2)
        same = a is b or (isinstance(a, (StringRef, PrintStreamRef)) and a == b)
        cond = same != negate
        self._formula([S("$0"), T(" != " if negate else " == ", "op"), S("$1"), T("  ?  "),
                       T(str(cond).lower(), str(cond).lower())],
                      self._decision(cond, label))

    def _op_if_acmpne(self, insn):
        self._op_if_acmpeq(insn, negate=True)

    def _op_ifnull(self, insn, negate=False):
        label = insn.args[0]
        self._describe("Pops a reference and jumps to the label %s if it is %snull."
                       % (label, "not " if negate else ""))
        (a,) = self._take_refs(1)
        cond = (a is NULL) != negate
        self._formula([S("$0"), T(" != null" if negate else " == null", "op"), T("  ?  "),
                       T(str(cond).lower(), str(cond).lower())],
                      self._decision(cond, label))

    def _op_ifnonnull(self, insn):
        self._op_ifnull(insn, negate=True)

    # -- methods --------------------------------------------------------------------------

    def _op_invokestatic(self, insn):
        ref = insn.args[0]
        m = self.program.find_method(ref.name, ref.descriptor)
        if m is None or not m.is_static:
            raise MachineError("There is no static method %s." % ref.java(),
                               'Exception in thread "main" java.lang.NoSuchMethodError: '
                               + ref.java())
        n = len(m.params)
        self._need(n)
        caller = self.frame
        lv = self.sp - n + 1
        if n == 0:
            how = ("It has no arguments.  A new stack frame is created on top of the "
                   "stack, and LV points to its first cell.")
        elif n == 1:
            how = ("Its argument on top of the stack becomes the first local variable "
                   "of a new stack frame, and LV points to it.")
        else:
            how = ("Its %d arguments on top of the stack become the first local "
                   "variables of a new stack frame, and LV points to the first of them."
                   % n)
        self._describe("Calls the static method %s.  %s" % (m.signature(short=True), how))
        args = [self._copy(a) for a in range(lv, self.sp + 1)]
        for i, (v, p) in enumerate(zip(args, m.params)):
            self._check_type(v, p, "Argument %d of %s" % (i + 1, m.name))
        n_locals = max(m.max_locals, n)
        for a in range(lv + n, lv + n_locals):
            self._set(a, UNINIT)
        old_lv = self.lv
        self.sp = lv + n_locals - 1
        self.lv = lv
        self.frames.append(Frame(m, lv, n, n_locals, self.steps))
        key = self._key(m)
        self.max_operands.setdefault(key, 0)
        ret = ReturnAddress(caller.method, self.pc + 1, caller.method.line_of(self.pc + 1))
        self._new(ret)
        self._new(SavedLV(old_lv))
        self._next_pc = 0
        self._ev.jumped = True
        call = [T("call "), T(m.name, "label"), T("(")]
        for i in range(n):
            if i:
                call.append(T(", "))
            call.append(S("$%d" % i))
        call.append(T(")"))
        self._formula(call, [T("return address "), S("#0")], [T("saved LV       "), S("#1")])
        self._note("New frame: LV = %d.  %s" % (
            lv, "The arguments are now LV+0 … LV+%d." % (n - 1) if n > 1 else
            "The argument is now LV+0." if n == 1 else ""))
        if n_locals > n:
            self._note("%s reserved for the other local variables (%s)."
                       % ("1 cell is" if n_locals - n == 1 else
                          "%d cells are" % (n_locals - n),
                          ", ".join(m.local_names[n:]) if m.names_given
                          else ".limit locals %d" % m.max_locals))

    def _return(self, insn, kind):
        f = self.frame
        m = f.method
        if kind == "int" and m.result not in INT_TYPES:
            raise MachineError("ireturn returns an int, but %s returns %s."
                               % (m.name, "nothing" if m.result == "V" else "a reference")
                               + VERIFY)
        if kind == "ref" and m.result[0] not in "L[":
            raise MachineError("areturn returns a reference, but %s does not." % m.name
                               + VERIFY)
        if kind == "void" and m.result != "V":
            raise MachineError("return returns nothing, but %s must return a value." % m.name
                               + VERIFY)
        result = None
        if kind != "void":
            (result,) = self._take(1)
            self._check_type(result, m.result, "The result of %s" % m.name)
        if len(self.frames) == 1:
            self._describe("Returns from main.  The program ends.")
            self._formula([T("return from "), T(m.name, "label"), T(": the program ends")])
            self.state = "finished"
            self._ev.finished = True
            return
        first = len(self._ev.takes)
        ret = self._copy(f.link)
        saved = self._copy(f.link + 1)
        self.sp = f.lv - 1
        self.lv = saved.value
        self.frames.pop()
        self._next_pc = ret.index
        self._ev.jumped = True
        if kind == "void":
            self._describe("Returns from %s without a result.  Its frame is removed, "
                           "LV gets back the value of the caller, and the execution "
                           "continues at the return address." % m.name)
            self._formula([T("return from "), T(m.name, "label")],
                          [T("continue at "), S("$%d" % first)],
                          [T("LV := "), S("$%d" % (first + 1))])
        else:
            self._push(result, "$0")
            self._describe("Returns from %s.  The value on top of the stack is the "
                           "result.  The frame is removed, the result replaces the "
                           "arguments of the call, LV gets back the value of the caller, "
                           "and the execution continues at the return address." % m.name)
            self._formula([T("return "), S("$0"), T(" from "), T(m.name, "label")],
                          [T("continue at "), S("$%d" % first)],
                          [T("LV := "), S("$%d" % (first + 1))])
        self._note("The frame of %s is removed: SP = %d, LV = %d." % (m.name, self.sp, self.lv))

    def _op_ireturn(self, insn):
        self._return(insn, "int")

    def _op_areturn(self, insn):
        self._return(insn, "ref")

    def _op_return(self, insn):
        self._return(insn, "void")

    # -- printing -------------------------------------------------------------------------

    def _op_getstatic(self, insn):
        owner, name, desc = insn.args
        ref = PrintStreamRef("System." + name)
        self._describe("Pushes the static field java.lang.System.%s: a reference to the "
                       "PrintStream object that writes to the %s." %
                       (name, "standard output" if name == "out" else "standard error"))
        self._new(ref)
        self._formula([T("java.lang.System.%s" % name, "label"), T(" = "), S("#0")])

    def _op_invokevirtual(self, insn):
        ref = insn.args[0]
        n = len(ref.params)
        what = "the argument" if n else "nothing"
        self._describe("Calls the method %s of the PrintStream object.  The reference to "
                       "the PrintStream and %s are popped from the stack." % (ref.name, what))
        values = self._take(n + 1)
        stream = values[0]
        if not isinstance(stream, PrintStreamRef):
            raise MachineError("'%s' expects a reference to a PrintStream %s, but found %s.  "
                               "Did you forget 'getstatic java.lang.System.out "
                               "java.io.PrintStream'?"
                               % (insn.text, "below its argument" if n else "on top of the stack",
                                  type_name(stream)) + VERIFY)
        text = ""
        if n:
            v, p = values[1], ref.params[0]
            if p in ("I", "B", "S", "C", "Z"):
                self._check_type(v, "I", "The argument of %s" % ref.name)
                text = (chr(v & 0xFFFF) if p == "C" else
                        ("false" if v == 0 else "true") if p == "Z" else str(v))
            else:
                if not isinstance(v, Ref):
                    raise MachineError("The argument of %s must be a reference, but it is "
                                       "%s." % (ref.name, type_name(v)) + VERIFY)
                text = v.text if isinstance(v, StringRef) else str(v)
        newline = ref.name == "println"
        self._ev.output = text + ("\n" if newline else "")
        self._ev.stream = "out" if stream.name == "System.out" else "err"
        call = [S("$0"), T(".%s(" % ref.name)]
        if n:
            call.append(S("$1"))
        call.append(T(")"))
        self._formula(call)
        self._note("prints %s%s" % (_show_text(text), " and a line break" if newline else ""),
                   "output")


def _show_text(text):
    return '"' + text.replace("\n", "\\n") + '"'
