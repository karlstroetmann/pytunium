"""
Reads an assembler program written in the syntax of pytunia and turns it into
a Program: a class with methods, each of which is a list of instructions.

The tokens follow pytunia's scanner (which is a port of Jasmin's scanner):

  * A ';' at the start of a token begins a comment that runs to the end of the
    line.  Inside a word, e.g. in Ljava/lang/String;, it is an ordinary
    character.
  * Words are separated by blanks, ':' and '='.
  * Strings are written in double quotes and may contain escape sequences.

Every statement occupies one line, and a label stands on a line of its own.
Types may be written as descriptors of the JVM ("(I)I") or as in Java
("(int) int"), just as pytunia accepts them.  As in pytunia, a method can
declare the names of its local variables with ".locals n, s, i" instead of
".limit locals 3"; the names stand for the local variables 0, 1, 2 and can
be used instead of the numbers, e.g. "iload s" or "iinc i 1".

This module only checks what the simulator needs.  The authoritative check of
the syntax is done by pytunia itself (see validate.py).
"""

import re
from dataclasses import dataclass, field


class SourceError(Exception):
    """Raised for a program that cannot be simulated.  ``errors`` is a list
    of pairs (line, message); line is None for errors that do not refer to a
    line."""

    def __init__(self, errors):
        super().__init__(errors)
        self.errors = list(errors)

    def __str__(self):
        return "\n".join(("line %d: %s" % (line, msg)) if line else msg
                         for line, msg in self.errors)


# ---------------------------------------------------------------------------
# instructions
# ---------------------------------------------------------------------------

# all instructions known to Jasmin and pytunia
ALL_INSTRUCTIONS = frozenset("""
aaload aastore aconst_null aload aload_w aload_0 aload_1 aload_2 aload_3 anewarray
areturn arraylength astore astore_w astore_0 astore_1 astore_2 astore_3 athrow baload
bastore bipush breakpoint caload castore checkcast d2f d2i d2l dadd daload dastore
dcmpg dcmpl dconst_0 dconst_1 ddiv dload dload_w dload_0 dload_1 dload_2 dload_3 dmul
dneg drem dreturn dstore dstore_w dstore_0 dstore_1 dstore_2 dstore_3 dsub dup dup2
dup2_x1 dup2_x2 dup_x1 dup_x2 f2d f2i f2l fadd faload fastore fcmpg fcmpl fconst_0
fconst_1 fconst_2 fdiv fload fload_w fload_0 fload_1 fload_2 fload_3 fmul fneg frem
freturn fstore fstore_w fstore_0 fstore_1 fstore_2 fstore_3 fsub getfield getstatic
goto goto_w i2d i2f i2l iadd iaload iand iastore iconst_0 iconst_1 iconst_2 iconst_3
iconst_4 iconst_5 iconst_m1 idiv if_acmpeq if_acmpne if_icmpeq if_icmpge if_icmpgt
if_icmple if_icmplt if_icmpne ifeq ifge ifgt ifle iflt ifne ifnonnull ifnull iinc
iinc_w iload iload_w iload_0 iload_1 iload_2 iload_3 imul ineg instanceof int2byte
int2char int2short i2b i2c i2s invokedynamic invokeinterface invokenonvirtual
invokespecial invokestatic invokevirtual ior irem ireturn ishl ishr istore istore_w
istore_0 istore_1 istore_2 istore_3 isub iushr ixor jsr jsr_w l2d l2f l2i ladd laload
land lastore lcmp lconst_0 lconst_1 ldc ldc_w ldc2_w ldiv lload lload_w lload_0
lload_1 lload_2 lload_3 lmul lneg lookupswitch lor lrem lreturn lshl lshr lstore
lstore_w lstore_0 lstore_1 lstore_2 lstore_3 lsub lushr lxor monitorenter monitorexit
multianewarray new newarray nop pop pop2 putfield putstatic ret ret_w return saload
sastore sipush swap tableswitch
""".split())

# the instructions that the simulator executes (after normalization, see
# Instruction.op); invokestatic, invokevirtual, getstatic and ldc are only
# supported for some operands, see _check_support
SUPPORTED = frozenset("""
iadd isub imul idiv irem iand ior ixor ishl ishr iushr ineg iinc
iconst bipush sipush ldc aconst_null
iload istore aload astore
dup pop swap nop
goto ifeq ifne iflt ifle ifgt ifge
if_icmpeq if_icmpne if_icmplt if_icmple if_icmpgt if_icmpge
if_acmpeq if_acmpne ifnull ifnonnull
invokestatic invokevirtual getstatic
ireturn areturn return
""".split())

# instructions whose operand is a branch target
BRANCHES = frozenset("""
goto goto_w jsr jsr_w ifeq ifne iflt ifle ifgt ifge if_icmpeq if_icmpne if_icmplt
if_icmple if_icmpgt if_icmpge if_acmpeq if_acmpne ifnull ifnonnull
""".split())

# instructions whose operand is the index of a local variable
LOCAL_INDEX = frozenset("""
iload istore aload astore lload lstore fload fstore dload dstore ret
iload_w istore_w aload_w astore_w lload_w lstore_w fload_w fstore_w dload_w dstore_w
ret_w
""".split())

INVOKES = frozenset("""
invokestatic invokevirtual invokespecial invokenonvirtual invokeinterface
invokedynamic
""".split())

FIELDS = frozenset("getstatic putstatic getfield putfield".split())

# the access flags that may follow .method
ACCESS = frozenset("""
public private protected static final synchronized volatile transient native
interface abstract annotation enum bridge varargs fpstrict synthetic
""".split())

# directives that open a block that ends with ".end <word>"
BLOCK_DIRECTIVES = {".annotation": "annotation", ".stack": "stack"}


@dataclass
class Instruction:
    line: int               # the line in the source file (counted from 1)
    name: str               # the name as written, e.g. "iload_1"
    op: str                 # the normalized name, e.g. "iload"
    args: tuple             # the operands, e.g. (1,)
    text: str               # the instruction as written, without comment
    supported: bool = True
    reason: str = ""        # why the instruction is not supported

    def __str__(self):
        return self.text


@dataclass
class MethodRef:
    """A method named in an invoke instruction."""
    owner: str              # class name with dots, e.g. "java.io.PrintStream"
    name: str
    params: list            # descriptors of the parameters, e.g. ["I"]
    result: str             # descriptor of the result, e.g. "V"

    @property
    def descriptor(self):
        return "(" + "".join(self.params) + ")" + self.result

    def java(self, short=False):
        params = ", ".join(java_type(p, short) for p in self.params)
        owner = self.owner.rsplit(".", 1)[-1] if short else self.owner
        return "%s.%s(%s) %s" % (owner, self.name, params,
                                 java_type(self.result, short))


@dataclass
class Method:
    name: str
    params: list            # descriptors of the parameters
    result: str             # descriptor of the result
    access: frozenset
    line: int               # the line of .method
    end_line: int = 0       # the line of .end method
    code: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)   # label -> index in code
    label_lines: dict = field(default_factory=dict)
    max_stack: int = 1      # Jasmin's default if .limit stack is missing
    max_locals: int = 1     # Jasmin's default if .limit locals is missing
    stack_given: bool = False
    locals_given: bool = False  # .limit locals or .locals
    names_given: bool = False   # .locals
    local_names: list = field(default_factory=list)    # declared by .locals

    @property
    def descriptor(self):
        return "(" + "".join(self.params) + ")" + self.result

    def local_name(self, k):
        """The name of local variable k, or None if it has no name."""
        return self.local_names[k] if 0 <= k < len(self.local_names) else None

    @property
    def locals_directive(self):
        """The directive that gives the number of local variables, e.g.
        ".limit locals 2" or ".locals n, s"."""
        if self.names_given:
            return ".locals " + ", ".join(self.local_names)
        return ".limit locals %d" % self.max_locals

    @property
    def is_static(self):
        return "static" in self.access

    @property
    def is_initializer(self):
        return self.name in ("<init>", "<clinit>")

    def signature(self, short=False):
        """The signature in Java notation, e.g. "sum(int) int"."""
        params = ", ".join(java_type(p, short) for p in self.params)
        return "%s(%s) %s" % (self.name, params, java_type(self.result, short))

    def line_of(self, index):
        """The source line of the instruction with the given index."""
        if 0 <= index < len(self.code):
            return self.code[index].line
        return self.end_line


@dataclass
class Program:
    class_name: str         # with dots, e.g. "Sum"
    methods: list
    lines: list             # the lines of the source text
    warnings: list = field(default_factory=list)   # pairs (line, message)

    def find_method(self, name, descriptor):
        for m in self.methods:
            if m.name == name and m.descriptor == descriptor:
                return m
        return None

    @property
    def main(self):
        m = self.find_method("main", "([Ljava/lang/String;)V")
        return m if m is not None and m.is_static else None

    def instruction_lines(self):
        """The lines that contain an instruction (where breakpoints can be
        set)."""
        return {insn.line for m in self.methods for insn in m.code}


# ---------------------------------------------------------------------------
# types: descriptors of the JVM and types in Java notation
# ---------------------------------------------------------------------------

_PRIMITIVES = {"boolean": "Z", "byte": "B", "char": "C", "short": "S",
               "int": "I", "long": "J", "float": "F", "double": "D"}
_PRIMITIVE_NAMES = {v: k for k, v in _PRIMITIVES.items()}
_PRIMITIVE_NAMES["V"] = "void"
_BASE_TYPES = "BCDFIJSZ"
_IDENTIFIER = r"(?:[^\W\d]|\$)[\w$]*"
_JAVA_TYPE = re.compile(r"(%s(?:/%s)*)((?:\[\])*)" % (_IDENTIFIER, _IDENTIFIER))

# descriptors of the types that live in one cell and hold an int
INT_TYPES = frozenset("IZBCS")


def _descriptor_end(s, i):
    while i < len(s) and s[i] == "[":
        i += 1
    if i == len(s):
        return -1
    if s[i] in _BASE_TYPES:
        return i + 1
    if s[i] == "L":
        end = s.find(";", i)
        if end > i + 1:
            return end + 1
    return -1


def _is_descriptor(s):
    return _descriptor_end(s, 0) == len(s)


def split_descriptors(s):
    """Splits a sequence of field descriptors, e.g. "I[Ljava/lang/String;"
    into ["I", "[Ljava/lang/String;"].  Returns None if s is no such
    sequence."""
    result = []
    i = 0
    while i < len(s):
        j = _descriptor_end(s, i)
        if j < 0:
            return None
        result.append(s[i:j])
        i = j
    return result


def _java_type(s, void_allowed=False):
    match = _JAVA_TYPE.fullmatch(s)
    if match is None:
        return None
    name, brackets = match.groups()
    dims = len(brackets) // 2
    if name == "void":
        return "V" if void_allowed and dims == 0 else None
    return "[" * dims + _PRIMITIVES.get(name, "L" + name + ";")


def _type(s, void_allowed=False):
    if _is_descriptor(s) or (void_allowed and s == "V"):
        return s
    return _java_type(s, void_allowed)


def field_descriptor(s):
    """The descriptor of a type written as a descriptor or in Java
    notation, e.g. "Ljava/io/PrintStream;" for "java.io.PrintStream"."""
    s = s.replace(".", "/")
    d = _type(s)
    return s if d is None else d


def method_descriptor(s):
    """Parses the parameters and the result of a method, e.g. "(int, int) int"
    or "(II)I", and returns the pair (list of parameter descriptors, result
    descriptor).  Raises ValueError if s is malformed."""
    s = s.replace(".", "/")
    if not s.startswith("("):
        raise ValueError("a method signature must start with '('")
    close = s.find(")")
    if close < 0:
        raise ValueError("missing ')' in method signature")
    inner = s[1:close].strip()
    if "," in inner:
        params = [_type(p.strip()) for p in inner.split(",")]
        if None in params:
            raise ValueError("malformed parameter types")
    elif inner:
        params = split_descriptors(inner)
        if params is None:
            t = _java_type(inner)
            if t is None:
                raise ValueError("malformed parameter type")
            params = [t]
    else:
        params = []
    result = _type(s[close + 1:].strip(), void_allowed=True)
    if result is None:
        raise ValueError("malformed result type")
    return params, result


def java_type(d, short=False):
    """A descriptor in Java notation, e.g. "java.lang.String[]" for
    "[Ljava/lang/String;" (or "String[]" if short is true)."""
    dims = 0
    while d.startswith("["):
        dims += 1
        d = d[1:]
    if d in _PRIMITIVE_NAMES:
        name = _PRIMITIVE_NAMES[d]
    elif d.startswith("L") and d.endswith(";"):
        name = d[1:-1].replace("/", ".")
        if short:
            name = name.rsplit(".", 1)[-1]
    else:
        name = d
    return name + "[]" * dims


def parse_method_ref(s):
    """Parses the operand of an invoke instruction, e.g.
    "java.io.PrintStream.println(int) void" or "Sum/sum(I)I"."""
    paren = s.find("(")
    if paren < 0:
        raise ValueError("missing '(' in method")
    head = s[:paren]
    pos = max(head.rfind("."), head.rfind("/"))
    if pos < 0:
        raise ValueError("the method must be qualified with its class")
    params, result = method_descriptor(s[paren:])
    return MethodRef(head[:pos].replace("/", "."), head[pos + 1:], params, result)


# ---------------------------------------------------------------------------
# the tokenizer
# ---------------------------------------------------------------------------

@dataclass
class Token:
    kind: str               # "word", "str", ":" or "="
    value: str
    column: int


_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "f": "\f", "b": "\b",
            '"': '"', "'": "'", "\\": "\\"}


def tokenize(line):
    """Splits one line into tokens.  Raises ValueError for an unterminated
    string or a bad escape sequence."""
    tokens = []
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if c in " \t\r\f":
            i += 1
        elif c == ";":
            break
        elif c == '"':
            start = i
            i += 1
            chars = []
            while True:
                if i >= n:
                    raise ValueError("unterminated string")
                c = line[i]
                if c == '"':
                    i += 1
                    break
                if c == "\\":
                    i += 1
                    if i >= n:
                        raise ValueError("unterminated string")
                    c = line[i]
                    if c in _ESCAPES:
                        chars.append(_ESCAPES[c])
                        i += 1
                    elif c == "u":
                        digits = line[i + 1:i + 5]
                        if len(digits) != 4 or not all(
                                d in "0123456789abcdefABCDEF" for d in digits):
                            raise ValueError("bad '\\u' escape sequence")
                        chars.append(chr(int(digits, 16)))
                        i += 5
                    elif c in "01234567":
                        j = i
                        while j < n and j < i + 3 and line[j] in "01234567":
                            j += 1
                        if int(line[i:j], 8) >= 0x100:
                            j -= 1
                        chars.append(chr(int(line[i:j], 8)))
                        i = j
                    else:
                        raise ValueError("bad backslash escape sequence")
                else:
                    chars.append(c)
                    i += 1
            tokens.append(Token("str", "".join(chars), start))
        elif c in ":=":
            tokens.append(Token(c, c, i))
            i += 1
        else:
            start = i
            while i < n and line[i] not in " \t\r\f:=":
                i += 1
            tokens.append(Token("word", line[start:i], start))
    return tokens


def parse_int(s):
    """The value of an integer as Jasmin reads it, or None if s is no int
    (e.g. a float or a word)."""
    try:
        if s.startswith("+"):
            v = int(s[1:], 10)
        elif s.startswith("0x"):
            v = int(s[2:], 16)
        elif "." in s or not re.fullmatch(r"-?[0-9]+", s):
            return None
        else:
            v = int(s, 10)
    except ValueError:
        return None
    return v


def is_number(s):
    return bool(re.fullmatch(r"[-+]?(0x[0-9a-fA-F]+|[0-9]*\.?[0-9]+([eE][-+]?[0-9]+)?[dDfF]?)", s))


_LOCAL_NAME = re.compile(_IDENTIFIER)


def is_local_name(s):
    """True if s can be the name of a local variable (an identifier of
    Java)."""
    return bool(_LOCAL_NAME.fullmatch(s))


def split_local_names(words):
    """The names of a .locals directive, given as the words that follow it
    (the commas may be part of the words, e.g. ["n,", "s,", "i"]).  Raises
    ValueError if the names are not separated by commas, if one of them is
    not an identifier, or if a name occurs twice (as pytunia does)."""
    text = " ".join(words)
    if not text:
        return []
    names = []
    for part in text.split(","):
        name = part.strip()
        if not name:
            raise ValueError("missing name in the list of .locals")
        if " " in name:
            raise ValueError("the names after .locals must be separated by "
                             "commas: '%s'" % name)
        if not is_local_name(name):
            raise ValueError("'%s' is not a valid name for a local variable" % name)
        if name in names:
            raise ValueError("the local variable '%s' is declared twice" % name)
        names.append(name)
    return names


# ---------------------------------------------------------------------------
# the parser
# ---------------------------------------------------------------------------

def parse(text):
    """Parses the source text of a program and returns a Program.  Raises
    SourceError if the program cannot be simulated."""
    return _Parser(text).parse()


class _Parser:
    def __init__(self, text):
        self.lines = text.splitlines()
        self.errors = []
        self.warnings = []
        self.class_name = None
        self.methods = []
        self.method = None          # the method being read
        self.skip_until = None      # end of a block that is skipped
        self.pending_labels = []    # labels waiting for their instruction
        # the instructions of the method that name a local variable; the
        # names are looked up at the end of the method, since .locals may
        # follow them
        self.named_locals = []

    def error(self, line, msg):
        self.errors.append((line, msg))

    def warn(self, line, msg):
        self.warnings.append((line, msg))

    def parse(self):
        for lineno, line in enumerate(self.lines, start=1):
            try:
                tokens = tokenize(line)
            except ValueError as e:
                self.error(lineno, str(e))
                continue
            if tokens:
                self.statement(lineno, tokens)
        if self.method is not None:
            self.error(self.method.line, "missing '.end method' for method %s"
                       % self.method.name)
        if self.class_name is None and not self.errors:
            self.error(None, "missing '.class' directive")
        if not self.errors:
            self.check()
        if self.errors:
            raise SourceError(sorted(self.errors, key=lambda e: e[0] or 0))
        return Program(self.class_name, self.methods, self.lines,
                       sorted(self.warnings, key=lambda w: w[0] or 0))

    # -- statements --------------------------------------------------------

    def statement(self, lineno, tokens):
        first = tokens[0]
        words = [t.value for t in tokens]
        if self.skip_until is not None:
            if words[0] == ".end" and len(words) > 1 and words[1] == self.skip_until:
                self.skip_until = None
            elif self.skip_until == "default" and words[0] == "default":
                self.skip_until = None
            return
        if self.method is None:
            self.class_statement(lineno, tokens, words)
            return
        if first.value == ".end":
            if len(words) > 1 and words[1] == "method":
                self.end_method(lineno)
            else:
                self.error(lineno, "unexpected '%s'" % " ".join(words))
            return
        if first.kind == "word" and first.value.startswith(".") \
                and not is_number(first.value):
            self.directive(lineno, words)
            return
        if len(tokens) >= 2 and tokens[1].kind == ":":
            self.label(lineno, tokens)
            return
        self.instruction(lineno, tokens)

    def class_statement(self, lineno, tokens, words):
        d = words[0]
        if d in (".class", ".interface"):
            names = [w for w in words[1:] if w not in ACCESS]
            if len(names) != 1:
                self.error(lineno, "malformed %s directive" % d)
            else:
                self.class_name = names[0].replace("/", ".")
        elif d == ".method":
            self.begin_method(lineno, tokens)
        elif d in BLOCK_DIRECTIVES:
            self.skip_until = BLOCK_DIRECTIVES[d]
        elif d.startswith("."):
            pass                    # .super, .source, .field, ... : not simulated
        else:
            self.error(lineno, "'%s' outside of a method" % d)

    def begin_method(self, lineno, tokens):
        access = set()
        rest = []
        for t in tokens[1:]:
            if not rest and t.value in ACCESS:
                access.add(t.value)
            else:
                rest.append(t.value)
        sig = " ".join(rest)
        paren = sig.find("(")
        if paren <= 0:
            self.error(lineno, "malformed method signature '%s'" % sig)
            params, result, name = [], "V", sig or "?"
        else:
            name = sig[:paren]
            try:
                params, result = method_descriptor(sig[paren:])
            except ValueError as e:
                self.error(lineno, "%s in '%s'" % (e, sig))
                params, result = [], "V"
        self.method = Method(name, params, result, frozenset(access), lineno)
        self.pending_labels = []
        self.named_locals = []

    def end_method(self, lineno):
        m = self.method
        m.end_line = lineno
        for label in self.pending_labels:
            m.labels[label] = len(m.code)
        self.pending_labels = []
        for insn in self.named_locals:
            name = insn.args[0]
            if name in m.local_names:
                insn.args = (m.local_names.index(name),) + insn.args[1:]
            else:
                self.error(insn.line, "%s: '%s' is not declared as a local variable "
                                      "(with .locals)" % (insn.name, name))
        self.named_locals = []
        self.methods.append(m)
        self.method = None

    def directive(self, lineno, words):
        d = words[0]
        m = self.method
        if d == ".limit":
            if len(words) != 3 or parse_int(words[2]) is None:
                self.error(lineno, "malformed .limit directive")
            elif words[1] == "stack":
                m.max_stack = parse_int(words[2])
                m.stack_given = True
            elif words[1] == "locals":
                if m.names_given:
                    self.error(lineno, _BOTH_LOCALS)
                else:
                    m.max_locals = parse_int(words[2])
                m.locals_given = True
        elif d == ".locals":
            if m.names_given:
                self.error(lineno, "a method can have only one .locals directive")
            elif m.locals_given:
                self.error(lineno, _BOTH_LOCALS)
            else:
                try:
                    m.local_names = split_local_names(words[1:])
                except ValueError as e:
                    self.error(lineno, str(e))
                m.max_locals = len(m.local_names)
            m.locals_given = m.names_given = True
        elif d in BLOCK_DIRECTIVES:
            self.skip_until = BLOCK_DIRECTIVES[d]
        elif d in (".method", ".class", ".super", ".field"):
            self.error(lineno, "'%s' inside the method %s (missing '.end method'?)"
                       % (d, m.name))
        elif d == ".catch":
            self.warn(lineno, "exception handlers (.catch) are ignored by the simulator")
        # .line, .var, .throws, .signature, .set, ... do not matter here

    def label(self, lineno, tokens):
        name = tokens[0].value
        if len(tokens) > 2:
            if parse_int(name) is not None:
                # "<offset>: <instruction>", only produced by disassemblers
                self.instruction(lineno, tokens[2:])
                self.method.code[-1].supported = False
                self.method.code[-1].reason = "numeric labels are not supported"
            else:
                self.error(lineno, "a label must stand on a line of its own")
            return
        m = self.method
        if name in m.labels or name in self.pending_labels:
            self.error(lineno, "the label '%s' is defined twice" % name)
        self.pending_labels.append(name)
        m.label_lines[name] = lineno

    def instruction(self, lineno, tokens):
        m = self.method
        name = tokens[0].value
        if tokens[0].kind != "word" or name not in ALL_INSTRUCTIONS:
            self.error(lineno, "unknown instruction '%s'" % name)
            return
        operands = tokens[1:]
        text = name + "".join(
            " " + (str(_quote(t.value)) if t.kind == "str" else t.value)
            for t in operands)
        insn = Instruction(lineno, name, name, (), text)
        try:
            self.operands(insn, operands)
        except ValueError as e:
            self.error(lineno, "%s: %s" % (name, e))
            return
        for label in self.pending_labels:
            m.labels[label] = len(m.code)
        self.pending_labels = []
        m.code.append(insn)
        if name in ("lookupswitch", "tableswitch"):
            self.skip_until = "default"

    def operands(self, insn, ops):
        name = insn.name
        words = [t.value for t in ops]

        def ints(count):
            if len(ops) != count or any(t.kind != "word" for t in ops):
                raise ValueError("expected %d integer operand%s"
                                 % (count, "" if count == 1 else "s"))
            values = [parse_int(w) for w in words]
            if None in values:
                raise ValueError("expected an integer, found '%s'"
                                 % words[values.index(None)])
            return tuple(values)

        m = re.fullmatch(r"([ilfda](?:load|store))_([0-3])", name)
        if m:
            if ops:
                raise ValueError("no operand expected")
            insn.op, insn.args = m.group(1), (int(m.group(2)),)
        elif name.startswith("iconst_"):
            if ops:
                raise ValueError("no operand expected")
            insn.op = "iconst"
            insn.args = (-1 if name == "iconst_m1" else int(name[-1]),)
        elif name in LOCAL_INDEX or name in ("iinc", "iinc_w"):
            insn.op = name.removesuffix("_w")
            count = 2 if insn.op == "iinc" else 1
            if ops and ops[0].kind == "word" and is_local_name(words[0]):
                # the name of a local variable: replaced by its number at
                # the end of the method (end_method)
                if len(ops) != count or any(t.kind != "word" for t in ops):
                    raise ValueError("expected a local variable and an integer"
                                     if count == 2 else "expected one local variable")
                rest = tuple(parse_int(w) for w in words[1:])
                if None in rest:
                    raise ValueError("expected an integer, found '%s'" % words[1])
                insn.args = (words[0],) + rest
                self.named_locals.append(insn)
            else:
                insn.args = ints(count)
                if not 0 <= insn.args[0] <= 65535:
                    raise ValueError("the index of a local variable must be in 0..65535")
        elif name == "bipush":
            insn.args = ints(1)
            if not -128 <= insn.args[0] <= 127:
                raise ValueError("the operand must be in the range of a byte (-128..127)")
        elif name == "sipush":
            insn.args = ints(1)
            if not -32768 <= insn.args[0] <= 32767:
                raise ValueError("the operand must be in the range of a short (-32768..32767)")
        elif name in ("ldc", "ldc_w"):
            insn.op = "ldc"
            if len(ops) != 1:
                raise ValueError("expected one constant")
            t = ops[0]
            if t.kind == "str":
                insn.args = ("str", t.value)
            elif parse_int(t.value) is not None:
                v = parse_int(t.value)
                if not -2**31 <= v < 2**31:
                    raise ValueError("the constant does not fit into an int")
                insn.args = ("int", v)
            elif is_number(t.value):
                insn.args = ("float", t.value)
            else:
                raise ValueError("expected a number or a string")
        elif name in BRANCHES:
            insn.op = name.removesuffix("_w")
            if len(ops) != 1 or ops[0].kind != "word":
                raise ValueError("expected a label")
            insn.args = (words[0],)
            if words[0].startswith("$") or parse_int(words[0]) is not None:
                insn.supported = False
                insn.reason = "branch offsets are not supported; use a label"
        elif name in INVOKES:
            if not ops:
                raise ValueError("expected a method")
            if name in ("invokeinterface", "invokedynamic"):
                insn.args = (" ".join(words),)
            else:
                insn.args = (parse_method_ref(" ".join(words)),)
        elif name in FIELDS:
            if len(ops) != 2:
                raise ValueError("expected a field and its type")
            fname = words[0]
            pos = max(fname.rfind("."), fname.rfind("/"))
            owner = fname[:pos].replace("/", ".") if pos >= 0 else ""
            insn.args = (owner, fname[pos + 1:], field_descriptor(words[1]))
        else:
            insn.args = tuple(words)

    # -- checks after parsing ----------------------------------------------

    def check(self):
        for m in self.methods:
            for insn in m.code:
                if insn.op in BRANCHES and insn.supported \
                        and insn.args[0] not in m.labels:
                    self.error(insn.line, "the label '%s' is not defined in method %s"
                               % (insn.args[0], m.name))
            if m.is_initializer:
                continue            # never executed by the simulator
            if m.max_locals < len(m.params):
                self.warn(m.line, "%s has %d parameter%s, but %s"
                          % (m.name, len(m.params), "" if len(m.params) == 1 else "s",
                             _locals_limit(m)))
            for p in m.params + [m.result]:
                if p in ("J", "D"):
                    self.warn(m.line, "long and double values are not supported")
                    break
            for insn in m.code:
                self.check_support(insn)
                if insn.op in ("iload", "istore", "aload", "astore", "iinc") \
                        and insn.args and insn.args[0] >= max(m.max_locals, len(m.params)):
                    self.warn(insn.line,
                              "'%s' uses local variable %d, but %s "
                              "(the JVM would reject this method)"
                              % (insn.text, insn.args[0], _locals_limit(m)))
                if not insn.supported:
                    self.warn(insn.line, "'%s' is not supported by the simulator: %s"
                              % (insn.text, insn.reason))
        if self.class_name is not None:
            main = None
            for m in self.methods:
                if m.name == "main" and m.descriptor == "([Ljava/lang/String;)V":
                    main = m
            if main is None:
                self.error(None, "there is no method 'public static main(java.lang.String[]) void'")
            elif not main.is_static:
                self.error(main.line, "the method main must be static")

    def check_support(self, insn):
        if not insn.supported:
            return
        op = insn.op
        if op not in SUPPORTED:
            insn.supported = False
            if op in ARRAY_OPS:
                insn.reason = "arrays are not simulated"
            elif _WIDE_TYPES.match(op) or op.startswith(("i2", "int2")):
                insn.reason = "only int values are simulated"
            else:
                insn.reason = "this instruction is not simulated"
            return
        if op == "ldc" and insn.args[0] == "float":
            insn.supported = False
            insn.reason = "only int and string constants are simulated"
        elif op == "getstatic":
            owner, fname, desc = insn.args
            if owner != "java.lang.System" or fname not in ("out", "err"):
                insn.supported = False
                insn.reason = "only java.lang.System.out and java.lang.System.err are simulated"
        elif op == "invokevirtual":
            ref = insn.args[0]
            if ref.owner != "java.io.PrintStream" or ref.name not in ("print", "println") \
                    or ref.result != "V" or len(ref.params) > 1 \
                    or (ref.params and ref.params[0] not in PRINTABLE):
                insn.supported = False
                insn.reason = ("only print and println of java.io.PrintStream "
                               "(with an int, char, boolean, String or Object) are simulated")
        elif op == "invokestatic":
            ref = insn.args[0]
            if ref.owner != self.class_name:
                insn.supported = False
                insn.reason = "only static methods of the class %s are simulated" \
                              % self.class_name
            elif not any(m.name == ref.name and m.descriptor == ref.descriptor
                         for m in self.methods):
                insn.supported = False
                insn.reason = "there is no method %s in this file" % ref.java()


_BOTH_LOCALS = ".locals replaces .limit locals: a method cannot have both"


def _locals_limit(m):
    """The number of local variables of the method m, for warnings, e.g.
    ".limit locals is 2"."""
    if m.names_given:
        n = len(m.local_names)
        return ".locals declares %s" % ("no variables" if n == 0 else
                                        "only 1 variable" if n == 1 else
                                        "only %d variables" % n)
    return ".limit locals is %d" % m.max_locals


PRINTABLE = frozenset(["I", "C", "Z", "B", "S", "Ljava/lang/String;",
                       "Ljava/lang/Object;"])

ARRAY_OPS = frozenset("""
iaload iastore aaload aastore baload bastore caload castore saload sastore laload
lastore faload fastore daload dastore newarray anewarray multianewarray arraylength
""".split())

# instructions for long, float and double values
_WIDE_TYPES = re.compile(r"[lfd](load|store|add|sub|mul|div|rem|neg|const|return|cmp"
                         r"|shl|shr|ushr|and|or|xor|2)|ldc2_w")


def _quote(s):
    s = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return '"' + s + '"'
