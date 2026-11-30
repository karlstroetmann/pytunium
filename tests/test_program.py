"""Tests of the parser."""

import unittest

from pytunium import parse, SourceError, load_program
from pytunium.loader import check_with_pytunia
from pytunium.program import tokenize, method_descriptor, parse_method_ref, java_type

# the loader checks the syntax with pytunia (if it is installed); older
# versions of pytunia do not know .locals (or no pytunia: the check passes)
PYTUNIA_KNOWS_LOCALS = check_with_pytunia(
    ".class X\n.super java/lang/Object\n.method static f()V\n.locals\nreturn\n"
    ".end method\n", "X.j")[1] == []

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


NAMES = """\
.class public Names
.super java.lang.Object

.method public static main(java.lang.String[]) void
    .locals args, from, to
    .limit stack 2
    iconst_1
    istore from
    iinc to 5
    iinc_w from -1
    iload_w to
    istore 1
    return
.end method

.method public static f(int) int
    .limit stack 1
    iload x
    ireturn
    .locals x           ; the names are valid in the whole method
.end method
"""


class TestLocalNames(unittest.TestCase):
    def test_names(self):
        p = parse(NAMES)
        main = p.main
        self.assertEqual(main.local_names, ["args", "from", "to"])
        self.assertEqual(main.max_locals, 3)
        self.assertEqual(main.locals_directive, ".locals args, from, to")
        self.assertEqual([(i.op, i.args) for i in main.code],
                         [("iconst", (1,)), ("istore", (1,)), ("iinc", (2, 5)),
                          ("iinc", (1, -1)), ("iload", (2,)), ("istore", (1,)),
                          ("return", ())])
        self.assertEqual(main.code[1].text, "istore from")
        f = p.find_method("f", "(I)I")
        self.assertEqual(f.code[0].args, (0,))
        self.assertEqual(f.local_name(0), "x")
        self.assertIsNone(f.local_name(1))
        self.assertEqual(p.warnings, [])

    def errors(self, text):
        with self.assertRaises(SourceError) as cm:
            parse(text)
        return cm.exception.errors

    def test_errors(self):
        for old, new, line, message in [
                (".locals args, from, to", ".locals args from", 5, "separated by commas"),
                (".locals args, from, to", ".locals args,,to", 5, "missing name"),
                (".locals args, from, to", ".locals args, args", 5, "declared twice"),
                (".locals args, from, to", ".locals args, x-1", 5, "not a valid name"),
                (".locals args, from, to", ".locals args\n.locals x", 6, "only one"),
                (".locals args, from, to", ".locals args\n.limit locals 3", 6,
                 "cannot have both"),
                (".locals args, from, to", ".limit locals 3\n.locals args", 6,
                 "cannot have both"),
                ("istore from", "istore fromm", 8, "'fromm' is not declared"),
                ("iinc to 5", "iinc to", 9, "expected a local variable and an integer"),
                ("iinc to 5", "iinc to x", 9, "expected an integer")]:
            with self.subTest(new=new):
                errors = self.errors(NAMES.replace(old, new))
                self.assertEqual(errors[0][0], line)
                self.assertIn(message, errors[0][1])

    def test_names_need_locals(self):
        errors = self.errors(PROGRAM.replace("istore_2", "istore x"))
        self.assertIn("'x' is not declared", errors[0][1])

    def test_too_few_names(self):
        p = parse(NAMES.replace(".locals x ", ".locals  ").replace("iload x", "iload 0"))
        self.assertTrue(any("f has 1 parameter, but .locals declares no variables" in w
                            for _, w in p.warnings))
        p = parse(NAMES.replace("istore 1", "istore 3"))
        self.assertTrue(any("but .locals declares only 3 variables" in w
                            for _, w in p.warnings))

    @unittest.skipUnless(PYTUNIA_KNOWS_LOCALS, "the installed pytunia does not know .locals")
    def test_load_with_names(self):
        r = load_program(NAMES, "Names.jas")
        self.assertEqual(r.errors, [])
        self.assertEqual(r.program.main.local_names, ["args", "from", "to"])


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
