"""Tests of the simulated machine (no user interface needed)."""

import os
import unittest

import pytunium
from pytunium import parse, Machine
from pytunium.values import UNINIT, ReturnAddress, SavedLV, StringRef, java_div, java_rem

# the examples of the package (in the repository or in the installed package)
EXAMPLES = os.path.join(os.path.dirname(pytunium.__file__), "examples")

HEADER = """\
.class public Test
.super java.lang.Object

.method public <init>() void
    aload 0
    invokenonvirtual java.lang.Object.<init>() void
    return
.end method
"""


def program(main_body, *methods, locals_=1, stack=4):
    text = HEADER + """
.method public static main(java.lang.String[]) void
    .limit locals %d
    .limit stack  %d
%s
.end method
""" % (locals_, stack, main_body)
    for m in methods:
        text += "\n" + m + "\n"
    return parse(text)


def run(prog, max_steps=100000):
    m = Machine(prog)
    out, events = [], []
    while m.state == "running" and m.steps < max_steps:
        ev = m.step()
        events.append(ev)
        if ev.output:
            out.append(ev.output)
    return m, "".join(out), events


def println(expr_lines):
    return ("    getstatic java.lang.System.out java.io.PrintStream\n%s\n"
            "    invokevirtual java.io.PrintStream.println(int) void" % expr_lines)


class TestArithmetic(unittest.TestCase):
    def test_java_division(self):
        self.assertEqual(java_div(-5, 2), -2)
        self.assertEqual(java_rem(-5, 3), -2)
        self.assertEqual(java_rem(5, -3), 2)
        self.assertEqual(java_div(-2**31, -1), -2**31)

    def results(self, *exprs):
        body = "\n".join(println(e) for e in exprs) + "\n    return"
        m, out, _ = run(program(body))
        self.assertEqual(m.state, "finished")
        return [int(x) for x in out.split()]

    def test_operations(self):
        self.assertEqual(self.results(
            "    bipush -5\n    iconst_2\n    idiv",
            "    bipush -5\n    iconst_3\n    irem",
            "    ldc 2147483647\n    iconst_1\n    iadd",
            "    iconst_1\n    bipush 33\n    ishl",
            "    bipush -16\n    iconst_2\n    ishr",
            "    bipush -16\n    bipush 28\n    iushr",
            "    bipush 12\n    bipush 10\n    iand",
            "    bipush 12\n    bipush 10\n    ixor",
            "    ldc 65536\n    ldc 65536\n    imul",
            "    sipush 1000\n    ineg",
        ), [-2, -2, -2**31, 2, -4, 15, 8, 6, 0, -1000])

    def test_notes(self):
        _, _, events = run(program(println("    bipush -5\n    iconst_2\n    idiv")
                                   + "\n    return"))
        idiv = [e for e in events if e.insn and e.insn.op == "idiv"][0]
        self.assertTrue(any("Python" in text for text, _ in idiv.notes))
        self.assertEqual([t.value for t in idiv.takes], [-5, 2])
        self.assertEqual([(g.value, g.slot) for g in idiv.gives], [(-2, "#0")])

    def test_division_by_zero(self):
        m, out, events = run(program(println("    bipush 7\n    iconst_0\n    idiv")
                                     + "\n    return"))
        self.assertEqual(m.state, "error")
        self.assertIn("ArithmeticException", events[-1].output)
        self.assertEqual(events[-1].stream, "err")
        # the state before the failing instruction is kept
        self.assertEqual(m.sp, events[-1].before.sp)


class TestExamples(unittest.TestCase):
    def run_example(self, name):
        with open(os.path.join(EXAMPLES, name)) as f:
            return run(parse(f.read()))

    def test_sum(self):
        m, out, _ = self.run_example("Sum.jas")
        self.assertEqual((m.state, out), ("finished", "666\n"))

    def test_hello(self):
        m, out, _ = self.run_example("Hello.jas")
        self.assertEqual(out, "Hello World!\n")

    def test_primes(self):
        m, out, _ = self.run_example("Primes.jas")
        primes = [n for n in range(2, 101) if all(n % d for d in range(2, n))]
        self.assertEqual([int(x) for x in out.split()], primes)


GCD = """
.method public static gcd(int, int) int
    .limit locals 2
    .limit stack  3
    iload 1
    ifne recurse
    iload 0
    ireturn
recurse:
    iload 1
    iload 0
    iload 1
    irem
    invokestatic Test.gcd(int, int) int
    ireturn
.end method
"""


class TestFrames(unittest.TestCase):
    def test_initial_frame(self):
        m = Machine(program("    return", locals_=3))
        snap = m.snapshot()
        self.assertEqual(m.sp, 4)
        self.assertEqual([snap.role(a) for a in range(5)],
                         ["arg", "local", "local", "return", "savedlv"])
        self.assertIs(snap.memory[1], UNINIT)

    def test_call_and_return(self):
        prog = program(println("    sipush 1071\n    sipush 462\n"
                               "    invokestatic Test.gcd(II)I") + "\n    return", GCD)
        m = Machine(prog)
        for _ in range(3):
            m.step()                # getstatic, sipush, sipush
        ev = m.step()               # invokestatic
        self.assertEqual(m.lv, 4)
        self.assertEqual(m.frame.n_args, 2)
        self.assertEqual(m.sp, 7)   # 2 arguments + 2 bookkeeping cells
        ret, saved = m.memory[6], m.memory[7]
        self.assertIsInstance(ret, ReturnAddress)
        self.assertIsInstance(saved, SavedLV)
        self.assertEqual(saved.value, 0)
        self.assertEqual([t.addr for t in ev.takes], [4, 5])
        self.assertFalse(any(t.pop for t in ev.takes))
        self.assertEqual([g.addr for g in ev.gives], [6, 7])
        self.assertEqual(ev.mid.lv, 4)
        m2, out, events = run(prog)
        self.assertEqual(out, "21\n")
        depth = max(len(e.after.frames) for e in events)
        self.assertGreater(depth, 3)

    def test_return_replaces_arguments(self):
        prog = program(println("    sipush 12\n    sipush 0\n"
                               "    invokestatic Test.gcd(int, int) int") + "\n    return",
                       GCD)
        m = Machine(prog)
        while True:
            ev = m.step()
            if ev.insn.op == "ireturn":
                break
        self.assertEqual(m.lv, 0)
        self.assertEqual(m.sp, 4)
        self.assertEqual(m.memory[4], 12)
        self.assertEqual(ev.gives[0].slot, "$0")
        self.assertIn("SP = 4, LV = 0", ev.notes[-1][0])


SUM_NAMES = """
.method public static sum(int) int
    .locals n, s
    .limit stack 2
    iconst_0
    istore s
loop:
    iload n
    ifeq finish
    iload s
    iload n
    iadd
    istore s
    iinc n -1
    goto loop
finish:
    iload s
    ireturn
.end method
"""


def texts(formula):
    """The text of the first line of a formula (the slots as $0, #0, ...)."""
    return "".join(item.text for item in formula[0])


class TestLocalNames(unittest.TestCase):
    def prog(self):
        return program(println("    bipush 10\n    invokestatic Test.sum(int) int")
                       + "\n    return", SUM_NAMES)

    def test_sum(self):
        _, out, _ = run(self.prog())
        self.assertEqual(out, "55\n")

    def test_working_area_shows_names(self):
        _, _, events = run(self.prog())
        by_text = {}
        for ev in events:
            by_text.setdefault(ev.insn.text, ev)
        ev = by_text["istore s"]
        self.assertIn("local variable s, i.e. in the cell LV+1", ev.description)
        self.assertEqual(texts(ev.formula), "s  (LV+1, cell 5) := $0")
        ev = by_text["iload n"]
        self.assertIn("local variable n, i.e. of the cell LV+0", ev.description)
        self.assertEqual(texts(ev.formula), "n  (LV+0, cell 4) = $0")
        ev = by_text["iinc n -1"]
        self.assertEqual(texts(ev.formula), "n := $0 - 1 = #0")
        call = next(ev for ev in events if ev.insn.op == "invokestatic")
        self.assertIn("other local variables (s)", call.notes[-1][0])

    def test_numbers_get_names_too(self):
        # "iload 1" in a method with .locals: the variable is shown with its name
        prog = program(println("    bipush 3\n    invokestatic Test.sum(int) int")
                       + "\n    return", SUM_NAMES.replace("iload s\n    ireturn",
                                                          "iload 1\n    ireturn"))
        _, out, events = run(prog)
        self.assertEqual(out, "6\n")
        ev = next(ev for ev in events if ev.insn.text == "iload 1")
        self.assertEqual(texts(ev.formula), "s  (LV+1, cell 5) = $0")

    def test_uninitialized_named_local(self):
        prog = program(println("    bipush 3\n    invokestatic Test.sum(int) int")
                       + "\n    return", SUM_NAMES.replace("    istore s\n", "    pop\n"))
        m, _, events = run(prog)
        self.assertEqual(m.state, "error")
        self.assertIn("Local variable s is read before", events[-1].error)


class TestErrors(unittest.TestCase):
    def test_stack_limit(self):
        m, _, events = run(program(println("    iconst_1") + "\n    return", stack=1))
        warnings = [e for e in events if e.warning]
        self.assertTrue(warnings)
        self.assertIn(".limit stack is 1", warnings[0].warning)
        self.assertEqual(m.usage_report()[0].split(": ")[0], "main")

    def test_uninitialized_local(self):
        m, _, events = run(program("    iload 1\n    pop\n    return", locals_=2))
        self.assertEqual(m.state, "error")
        self.assertIn("before a value has been stored", events[-1].error)

    def test_local_out_of_range(self):
        prog = program("    iconst_1\n    istore 3\n    return", locals_=2)
        self.assertTrue(any("limit locals" in w for _, w in prog.warnings))
        m, _, events = run(prog)
        self.assertEqual(m.state, "error")

    def test_empty_stack(self):
        m, _, events = run(program("    iadd\n    return"))
        self.assertEqual(m.state, "error")
        self.assertIn("needs 2 values", events[-1].error)

    def test_type_error(self):
        m, _, events = run(program('    ldc "x"\n    iconst_1\n    iadd\n    return'))
        self.assertIn("expects int values", events[-1].error)

    def test_missing_return(self):
        m, _, events = run(program("    nop"))
        self.assertEqual(m.state, "error")
        self.assertIn("without a return", events[-1].error)

    def test_unsupported(self):
        prog = program("    iconst_2\n    newarray int\n    pop\n    return")
        self.assertTrue(any("not supported" in w for _, w in prog.warnings))
        m, _, events = run(prog)
        self.assertEqual(m.state, "error")
        self.assertIn("arrays", events[-1].error)


class TestPrinting(unittest.TestCase):
    def test_print_variants(self):
        body = """\
    getstatic java.lang.System.out java.io.PrintStream
    bipush 65
    invokevirtual java.io.PrintStream.print(char) void
    getstatic java.lang.System.out java.io.PrintStream
    iconst_0
    invokevirtual java.io.PrintStream.println(boolean) void
    getstatic java.lang.System.out java.io.PrintStream
    ldc "a;b"     ; a comment
    invokevirtual java/io/PrintStream/println(Ljava/lang/String;)V
    getstatic java.lang.System.out java.io.PrintStream
    invokevirtual java.io.PrintStream.println() void
    return"""
        m, out, events = run(program(body))
        self.assertEqual(out, "Afalse\na;b\n\n")
        self.assertEqual(events[8].insn.op, "invokevirtual")
        self.assertIsInstance(events[8].takes[1].value, StringRef)

    def test_missing_stream(self):
        m, _, events = run(program("    iconst_1\n"
                                   "    invokevirtual java.io.PrintStream.println(int) void\n"
                                   "    return"))
        self.assertEqual(m.state, "error")


if __name__ == "__main__":
    unittest.main()
