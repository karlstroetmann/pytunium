"""Tests of the parser."""

import unittest

from pytunium import parse, SourceError, load_program
from pytunium.program import tokenize, method_descriptor, parse_method_ref, java_type

PROGRAM = """\
.class public Demo
.super java/lang/Object

.method public static main([Ljava/lang/String;)V
    .limit locals 3
    .limit stack 2
    iconst_m1
    istore_2            ; comment
start:
    iload_2
    ifeq   done
    goto start
done:
    return
.end method

.method public static max(int, int) int
    .limit locals 2
    iload 0
    ireturn
.end method
"""


class TestTokenizer(unittest.TestCase):
    def test_comment_and_descriptor(self):
        toks = tokenize("    invokevirtual a/B/f(Ljava/lang/String;)V ; call f")
        self.assertEqual([t.value for t in toks],
                         ["invokevirtual", "a/B/f(Ljava/lang/String;)V"])

    def test_string(self):
        toks = tokenize(r'ldc "a \"b\" ; c\n"   ; comment')
        self.assertEqual(toks[1].kind, "str")
        self.assertEqual(toks[1].value, 'a "b" ; c\n')

    def test_label(self):
        self.assertEqual([t.kind for t in tokenize("loop:")], ["word", ":"])

    def test_unterminated(self):
        with self.assertRaises(ValueError):
            tokenize('ldc "abc')


class TestTypes(unittest.TestCase):
    def test_descriptors(self):
        self.assertEqual(method_descriptor("(int, int) int"), (["I", "I"], "I"))
        self.assertEqual(method_descriptor("(II)I"), (["I", "I"], "I"))
        self.assertEqual(method_descriptor("(java.lang.String[]) void"),
                         (["[Ljava/lang/String;"], "V"))
        self.assertEqual(method_descriptor("()V"), ([], "V"))
        self.assertEqual(java_type("[Ljava/lang/String;"), "java.lang.String[]")

    def test_method_ref(self):
        ref = parse_method_ref("java.io.PrintStream.println(int) void")
        self.assertEqual((ref.owner, ref.name, ref.descriptor),
                         ("java.io.PrintStream", "println", "(I)V"))
        ref = parse_method_ref("Sum/sum(I)I")
        self.assertEqual((ref.owner, ref.name), ("Sum", "sum"))


class TestParser(unittest.TestCase):
    def test_program(self):
        p = parse(PROGRAM)
        self.assertEqual(p.class_name, "Demo")
        main = p.main
        self.assertEqual((main.max_locals, main.max_stack), (3, 2))
        self.assertEqual([i.op for i in main.code],
                         ["iconst", "istore", "iload", "ifeq", "goto", "return"])
        self.assertEqual(main.code[0].args, (-1,))
        self.assertEqual(main.code[1].args, (2,))
        self.assertEqual(main.labels, {"start": 2, "done": 5})
        mx = p.find_method("max", "(II)I")
        self.assertEqual((mx.max_locals, mx.max_stack), (2, 1))
        self.assertEqual(mx.signature(), "max(int, int) int")
        self.assertEqual(p.warnings, [])

    def errors(self, text):
        with self.assertRaises(SourceError) as cm:
            parse(text)
        return cm.exception.errors

    def test_undefined_label(self):
        errors = self.errors(PROGRAM.replace("goto start", "goto nowhere"))
        self.assertIn("nowhere", errors[0][1])
        self.assertEqual(errors[0][0], 12)

    def test_unknown_instruction(self):
        errors = self.errors(PROGRAM.replace("iload_2", "iloadd 2"))
        self.assertIn("unknown instruction", errors[0][1])

    def test_label_with_instruction(self):
        errors = self.errors(PROGRAM.replace("start:", "start: nop"))
        self.assertIn("line of its own", errors[0][1])

    def test_no_main(self):
        errors = self.errors(PROGRAM.replace("main(", "mein("))
        self.assertIn("main", errors[0][1])

    def test_bipush_range(self):
        errors = self.errors(PROGRAM.replace("iconst_m1", "bipush 200"))
        self.assertIn("byte", errors[0][1])

    def test_invokestatic_unknown_method(self):
        p = parse(PROGRAM.replace("iconst_m1", "invokestatic Demo.min(int) int"))
        self.assertTrue(any("no method" in w for _, w in p.warnings))


class TestLoader(unittest.TestCase):
    def test_load(self):
        r = load_program(PROGRAM, "Demo.jas")
        self.assertEqual(r.errors, [])
        self.assertIsNotNone(r.program)

    def test_errors_from_pytunia(self):
        r = load_program(PROGRAM.replace(".end method\n\n.method public static max",
                                         "\n\n.method public static max"), "Demo.jas")
        self.assertIsNone(r.program)
        self.assertTrue(r.errors)


if __name__ == "__main__":
    unittest.main()
