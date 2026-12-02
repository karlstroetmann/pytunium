"""Tests of the editor functions that do not need a window (editing.py, keys.py)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pytunium import editing                                    # noqa: E402
from pytunium.editing import complete, newline_indent, toggle_comment   # noqa: E402
from pytunium.keys import key_table                             # noqa: E402
from pytunium.program import ALL_INSTRUCTIONS, SUPPORTED, parse    # noqa: E402

SUM = """\
.class public Sum
.super java.lang.Object

.method public static main(java.lang.String[]) void
    .limit locals 1
    .limit stack  3
    getstatic     java.lang.System.out java.io.PrintStream
    ldc           6
    invokestatic  Sum.sum(int) int
    invokevirtual java.io.PrintStream.println(int) void
    return
.end method

.method public static sum(int) int
    .locals n, s
    .limit stack  2
    ldc    0
    istore s
loop:
    iload  n
    ifeq   finish
    iinc   n -1
    goto   loop
finish:
    iload  s
    ireturn
.end method
"""

LINES = SUM.split("\n")
IN_MAIN = 6         # the row (counted from 0) of getstatic in main
IN_SUM = 16         # the row of "ldc 0" in sum


def at(text, row=IN_SUM):
    """The completion when the line row is replaced by text and the cursor is
    at its end."""
    lines = LINES[:row] + [text] + LINES[row + 1:]
    return complete(lines, row, len(text))


def inserts(comp):
    return [c.insert for c in comp.candidates]


class CompleteInstructions(unittest.TestCase):

    def test_unique_prefix_completes_fully(self):
        comp = at("    invokes")
        self.assertEqual(comp.start, 4)
        self.assertEqual(inserts(comp), ["invokestatic"])
        self.assertEqual(comp.common_prefix(), "invokestatic")

    def test_common_prefix_of_several(self):
        comp = at("    if_ic")
        self.assertEqual(comp.common_prefix(), "if_icmp")
        self.assertEqual(len(comp.candidates), 6)

    def test_only_simulated_instructions_if_one_fits(self):
        # iaload and iastore are not simulated
        self.assertEqual(inserts(at("    ia")), ["iadd", "iand"])

    def test_other_instructions_if_no_simulated_one_fits(self):
        comp = at("    newa")
        self.assertEqual(inserts(comp), ["newarray"])
        self.assertFalse(comp.candidates[0].simulated)

    def test_empty_line_in_a_method_offers_the_simulated_instructions(self):
        comp = at("    ")
        self.assertIn("iadd", inserts(comp))
        self.assertNotIn("newarray", inserts(comp))
        self.assertTrue(all(c.simulated for c in comp.candidates))

    def test_every_hint_belongs_to_a_simulated_instruction(self):
        for name in editing.INSTRUCTIONS:
            self.assertIn(name, ALL_INSTRUCTIONS)
            insn = parse(".class C\n.method public static main(java.lang.String[]) void\n"
                         "    %s\n.end method\n" % _with_operands(name)).methods[0].code[0]
            self.assertIn(insn.op, SUPPORTED, name)

    def test_no_completion_in_a_comment_or_a_string(self):
        self.assertIsNone(at("    iadd   ; ia"))
        self.assertIsNone(at('    ldc "ia'))

    def test_no_completion_after_a_label(self):
        self.assertIsNone(at("loop: ia"))


def _with_operands(name):
    ops = editing.INSTRUCTIONS[name][0]
    return {"": name, "n": name + " 1", "c": name + " 1", "var": name + " 0",
            "var n": name + " 0 1", "label": name + " L\nL:\n    return"}.get(
        ops, {"invokestatic": "invokestatic C.main(java.lang.String[]) void",
              "getstatic": "getstatic java.lang.System.out java.io.PrintStream",
              "invokevirtual": "invokevirtual java.io.PrintStream.println(int) void"}
        .get(name, name))


class CompleteOperands(unittest.TestCase):

    def test_labels_of_the_method(self):
        comp = at("    goto ")
        self.assertEqual(sorted(inserts(comp)), ["finish", "loop"])
        self.assertEqual(inserts(at("    ifeq f")), ["finish"])

    def test_labels_of_another_method_are_not_offered(self):
        self.assertEqual(inserts(at("    goto ", IN_MAIN)), [])

    def test_names_of_local_variables(self):
        self.assertEqual(inserts(at("    iload ")), ["n", "s"])
        self.assertEqual(inserts(at("    istore s")), ["s"])
        self.assertEqual(at("    iload ").candidates[1].hint, "LV+1")

    def test_static_methods(self):
        comp = at("    invokestatic ")
        self.assertEqual(inserts(comp), ["Sum.sum(int) int"])   # main is not offered
        comp = at("    invokestatic Sum.s")
        self.assertEqual(comp.start, len("    invokestatic "))
        self.assertEqual(inserts(comp), ["Sum.sum(int) int"])

    def test_operand_with_blanks(self):
        comp = at("    invokevirtual java.io.PrintStream.println(int) v")
        self.assertEqual(comp.start, len("    invokevirtual "))
        self.assertEqual(inserts(comp), ["java.io.PrintStream.println(int) void"])

    def test_print_methods(self):
        comp = at("    invokevirtual java.io.PrintStream.pr")
        self.assertEqual(comp.common_prefix(), "java.io.PrintStream.print")
        self.assertEqual(len(comp.candidates), 11)

    def test_streams(self):
        comp = at("    getstatic ")
        self.assertEqual(comp.common_prefix(), "java.lang.System.")

    def test_complete_word_continues_with_the_operand(self):
        comp = at("    goto")
        self.assertEqual(comp.start, len("    goto"))
        self.assertEqual(sorted(inserts(comp)), [" finish", " loop"])
        self.assertEqual(at("    getstatic").common_prefix(), " java.lang.System.")

    def test_complete_word_without_operand(self):
        comp = at("    iadd")
        self.assertEqual(inserts(comp), ["iadd"])
        self.assertIn("a + b", comp.candidates[0].hint)


class CompleteDirectives(unittest.TestCase):

    def test_directives(self):
        self.assertEqual(inserts(at(".e")), [".end method"])
        self.assertEqual(at(".li").common_prefix(), ".limit ")
        self.assertEqual(inserts(at(".lim")), [".limit stack", ".limit locals"])
        self.assertEqual(inserts(at(".su", 1)), [".super java.lang.Object"])

    def test_other_directives_if_no_common_one_fits(self):
        self.assertEqual(inserts(at(".thr")), [".throws"])

    def test_operands_of_directives(self):
        self.assertEqual(inserts(at("    .limit ")), ["stack", "locals"])
        self.assertEqual(inserts(at(".end m")), ["method"])
        self.assertEqual(inserts(at(".method public static m", 3)),
                         ["main(java.lang.String[]) void"])

    def test_outside_of_a_method_the_directives_are_offered(self):
        comp = at("", 2)
        self.assertIn(".method public static", inserts(comp))
        self.assertNotIn("iadd", inserts(comp))


class Scanning(unittest.TestCase):

    def test_highlight_spans(self):
        line = '    ldc "a;b"   ; comment'
        tags = {tag: line[s:e] for s, e, tag in editing.highlight_spans(line)}
        self.assertEqual(tags, {"string": '"a;b"', "comment": "; comment", "insn": "ldc"})
        self.assertEqual(editing.highlight_spans("loop:"), [(0, 5, "labeltxt")])
        self.assertEqual(editing.highlight_spans(".end method"), [(0, 4, "directive")])

    def test_semicolon_inside_a_word(self):
        words, comment = editing.scan("invokestatic C.f(Ljava/lang/String;)V")
        self.assertIsNone(comment)
        self.assertEqual(len(words), 2)

    def test_instruction_lines(self):
        self.assertTrue(editing.is_instruction_line("    iadd   ; s + n"))
        self.assertFalse(editing.is_instruction_line("loop:"))
        self.assertFalse(editing.is_instruction_line("    .limit stack 2"))
        self.assertFalse(editing.is_instruction_line("    ; iadd"))


class Indentation(unittest.TestCase):

    def test_newline_indent(self):
        self.assertEqual(newline_indent("    iload 0"), "    ")
        self.assertEqual(newline_indent("loop:"), "    ")
        self.assertEqual(newline_indent("    l6:"), "        ")
        self.assertEqual(newline_indent(".method public static main(java.lang.String[]) void"),
                         "    ")
        self.assertEqual(newline_indent("    .end method"), "")
        self.assertEqual(newline_indent(".limit stack 2"), "    ")
        self.assertEqual(newline_indent("        "), "        ")

    def test_tab_stops(self):
        self.assertEqual(editing.spaces_to_tab_stop(0), 4)
        self.assertEqual(editing.spaces_to_tab_stop(6), 2)
        self.assertEqual(editing.visual_column("\tx"), 9)

    def test_indent_and_unindent(self):
        self.assertEqual(editing.indent_lines(["iadd", "", "  pop"]), ["    iadd", "", "      pop"])
        self.assertEqual(editing.unindent_lines(["      pop", "  x", "\ty", "z"]),
                         ["  pop", "x", "y", "z"])

    def test_toggle_comment(self):
        lines = ["    iload 0", "", "  iadd"]
        commented = toggle_comment(lines)
        self.assertEqual(commented, ["  ; " + "  iload 0", "", "  ; iadd"])
        self.assertEqual(toggle_comment(commented), lines)
        self.assertEqual(toggle_comment(["    ;iadd"]), ["    iadd"])

    def test_words(self):
        self.assertEqual(editing.word_start("    iload  "), 4)
        self.assertEqual(editing.word_start("Sum.sum(int"), 8)
        self.assertEqual(editing.word_end("  iadd ; x"), 6)


class Keys(unittest.TestCase):

    def test_table(self):
        for aqua in (True, False):
            table = key_table(aqua)
            keys = [k for _, rows in table for k, _ in rows]
            self.assertIn("F1", keys)
            self.assertTrue(any("Tab" in k and ("⌃" in k or "Ctrl" in k) for k in keys))
            self.assertTrue(all(rows for _, rows in table))


if __name__ == "__main__":
    unittest.main()
