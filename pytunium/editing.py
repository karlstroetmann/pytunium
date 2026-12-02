"""
The parts of the program editor that do not need Tkinter, so that they can be
tested without a window:

  * scanning a line for the syntax highlighting,
  * completing the word before the cursor (Ctrl+Tab),
  * the indentation of a new line, indenting, unindenting and commenting
    lines, and the words for deleting a word.

Completion
----------
Ctrl+Tab completes the word before the cursor as far as possible, i.e. up to
the longest common prefix of the candidates.  The candidates depend on where
the cursor is:

  * at the beginning of a statement: the instructions, or the directives if
    the word begins with '.'.  Only the instructions that the simulator
    executes are offered; the other instructions of pytunia are offered only
    if none of the simulated instructions fits.
  * after goto and the if instructions: the labels of the method,
  * after iload, istore, aload, astore and iinc: the names declared by .locals,
  * after invokestatic: the static methods of the class,
  * after getstatic and invokevirtual: System.out, System.err and the print
    methods that the simulator knows,
  * after .limit, .end, .super, .class and .method: what may follow them.

If the word before the cursor is already complete, e.g. "goto", the
completion continues with the operand: " " and the labels.
"""

import os
from dataclasses import dataclass, replace

from .program import ACCESS, ALL_INSTRUCTIONS, BRANCHES

INDENT_WIDTH = 4
INDENT = " " * INDENT_WIDTH
TAB_SIZE = 8                # the width of a tab character, as Tk shows it

_BLANKS = " \t\r\f\v"


# ---------------------------------------------------------------------------
# scanning
# ---------------------------------------------------------------------------

def scan(line):
    """Splits a line into words as pytunia's scanner does.  Returns the pair
    (words, comment), where words is a list of triples (start, end, word)
    and comment is the column where a comment begins, or None.

    Words are separated by blanks, ':' and '='; ':' and '=' are words of
    their own.  A string in double quotes is one word, including the quotes;
    an unterminated string reaches to the end of the line.  A ';' begins a
    comment only at the start of a word: in Ljava/lang/String; it is an
    ordinary character."""
    words = []
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if c in _BLANKS:
            i += 1
        elif c == ";":
            return words, i
        elif c == '"':
            j = i + 1
            while j < n and line[j] != '"':
                j += 2 if line[j] == "\\" else 1
            j = min(j + 1, n)
            words.append((i, j, line[i:j]))
            i = j
        elif c in ":=":
            words.append((i, i + 1, c))
            i += 1
        else:
            j = i
            while j < n and line[j] not in _BLANKS + ":=":
                j += 1
            words.append((i, j, line[i:j]))
            i = j
    return words, None


def highlight_spans(line):
    """The spans (start, end, tag) for the syntax highlighting of a line; the
    tags are "comment", "string", "directive", "labeltxt" and "insn"."""
    words, comment = scan(line)
    spans = [(s, e, "string") for s, e, w in words if w.startswith('"')]
    if comment is not None:
        spans.append((comment, len(line), "comment"))
    if words:
        s, e, w = words[0]
        if w.startswith("."):
            spans.append((s, e, "directive"))
        elif len(words) > 1 and words[1][2] == ":":
            spans.append((s, words[1][1], "labeltxt"))
        elif w in ALL_INSTRUCTIONS:
            spans.append((s, e, "insn"))
    return spans


def _first_word(line):
    words, _ = scan(line)
    return words[0][2] if words else None


def is_label_line(line):
    words, _ = scan(line)
    return len(words) >= 2 and words[1][2] == ":" and not words[0][2].startswith(".")


def is_instruction_line(line):
    """True if the line contains an instruction (where a breakpoint can be
    set)."""
    words, _ = scan(line)
    return bool(words) and words[0][2] in ALL_INSTRUCTIONS and not is_label_line(line)


# ---------------------------------------------------------------------------
# indentation and comments
# ---------------------------------------------------------------------------

def leading(line):
    """The blanks at the beginning of a line."""
    return line[:len(line) - len(line.lstrip(" \t"))]


def visual_column(text):
    """The column at the end of text, with tabs expanded."""
    return len(text.expandtabs(TAB_SIZE))


def spaces_to_tab_stop(column):
    """The number of blanks that Tab inserts at the given column."""
    return INDENT_WIDTH - column % INDENT_WIDTH


def newline_indent(before):
    """The indentation of the line that Return begins, where before is the
    text before the cursor."""
    ind = leading(before)
    first = _first_word(before)
    if first is None:
        return ind
    if first == ".method":
        return INDENT
    if first in (".end", ".class", ".interface", ".super", ".source", ".field",
                 ".implements"):
        return ""
    if first in (".limit", ".locals") and visual_column(ind) < INDENT_WIDTH:
        return INDENT
    if is_label_line(before):
        return ind + INDENT
    return ind


def indent_lines(lines):
    """Indents the lines (except empty ones) by one level."""
    return [INDENT + line if line.strip() else line for line in lines]


def unindent_line(line):
    """Removes one level of indentation: up to INDENT_WIDTH blanks, or one
    tab."""
    if line.startswith("\t"):
        return line[1:]
    n = 0
    while n < INDENT_WIDTH and n < len(line) and line[n] == " ":
        n += 1
    return line[n:]


def unindent_lines(lines):
    return [unindent_line(line) for line in lines]


def toggle_comment(lines):
    """Comments the lines out with "; ", or removes the comment if all
    non-empty lines are comments.  The ';' is put at the smallest
    indentation of the lines."""
    body = [line for line in lines if line.strip()]
    if not body:
        return list(lines)
    if all(line.lstrip().startswith(";") for line in body):
        result = []
        for line in lines:
            rest = line.lstrip()
            if rest.startswith(";"):
                rest = rest[1:]
                if rest.startswith(" "):
                    rest = rest[1:]
                line = leading(line) + rest
            result.append(line)
        return result
    col = min(len(leading(line)) for line in body)
    return [line[:col] + "; " + line[col:] if line.strip() else line for line in lines]


def _is_word_char(c):
    return c.isalnum() or c in "_$"


def word_start(before):
    """The column where the word before the cursor begins (for deleting a
    word); before is the text of the line before the cursor."""
    i = len(before)
    while i > 0 and before[i - 1] in _BLANKS:
        i -= 1
    if i > 0 and _is_word_char(before[i - 1]):
        while i > 0 and _is_word_char(before[i - 1]):
            i -= 1
    else:
        while i > 0 and not _is_word_char(before[i - 1]) and before[i - 1] not in _BLANKS:
            i -= 1
    return i


def word_end(after):
    """The length of the word after the cursor (for deleting a word); after
    is the text of the line after the cursor."""
    i, n = 0, len(after)
    while i < n and after[i] in _BLANKS:
        i += 1
    if i < n and _is_word_char(after[i]):
        while i < n and _is_word_char(after[i]):
            i += 1
    else:
        while i < n and not _is_word_char(after[i]) and after[i] not in _BLANKS:
            i += 1
    return i


# ---------------------------------------------------------------------------
# completion
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Candidate:
    insert: str             # the text that replaces the text before the cursor
    label: str              # the text shown in the list
    detail: str = ""        # e.g. the operands of an instruction
    hint: str = ""          # a short explanation
    simulated: bool = True  # False for instructions the simulator does not execute


@dataclass
class Completion:
    start: int              # the column where the replaced text begins
    candidates: list        # the Candidates that fit the text before the cursor

    def common_prefix(self):
        """The longest common prefix of the candidates."""
        return os.path.commonprefix([c.insert for c in self.candidates])


# the instructions that the simulator executes: name -> (operands, explanation)
INSTRUCTIONS = {
    "iadd": ("", "pops b and a, pushes a + b"),
    "isub": ("", "pops b and a, pushes a - b"),
    "imul": ("", "pops b and a, pushes a * b"),
    "idiv": ("", "pops b and a, pushes a / b, rounded towards 0"),
    "irem": ("", "pops b and a, pushes the remainder a % b"),
    "ineg": ("", "pops a, pushes -a"),
    "iand": ("", "pops b and a, pushes a & b (bitwise and)"),
    "ior": ("", "pops b and a, pushes a | b (bitwise or)"),
    "ixor": ("", "pops b and a, pushes a ^ b (bitwise xor)"),
    "ishl": ("", "pops b and a, pushes a << b"),
    "ishr": ("", "pops b and a, pushes a >> b (keeps the sign)"),
    "iushr": ("", "pops b and a, pushes a >>> b (fills with 0)"),
    "iinc": ("var n", "adds the constant n to the local variable var"),
    "iconst_m1": ("", "pushes -1"),
    **{"iconst_%d" % k: ("", "pushes %d" % k) for k in range(6)},
    "bipush": ("n", "pushes n, where -128 <= n <= 127"),
    "sipush": ("n", "pushes n, where -32768 <= n <= 32767"),
    "ldc": ("c", "pushes the int or string constant c"),
    "aconst_null": ("", "pushes null"),
    "iload": ("var", "pushes the int in the local variable var"),
    **{"iload_%d" % k: ("", "pushes the int in the local variable %d" % k) for k in range(4)},
    "istore": ("var", "pops an int into the local variable var"),
    **{"istore_%d" % k: ("", "pops an int into the local variable %d" % k) for k in range(4)},
    "aload": ("var", "pushes the reference in the local variable var"),
    **{"aload_%d" % k: ("", "pushes the reference in the local variable %d" % k)
       for k in range(4)},
    "astore": ("var", "pops a reference into the local variable var"),
    **{"astore_%d" % k: ("", "pops a reference into the local variable %d" % k)
       for k in range(4)},
    "dup": ("", "pushes a copy of the top of the stack"),
    "pop": ("", "removes the top of the stack"),
    "swap": ("", "exchanges the two values on top of the stack"),
    "nop": ("", "does nothing"),
    "goto": ("label", "jumps to label"),
    "ifeq": ("label", "pops a, jumps if a == 0"),
    "ifne": ("label", "pops a, jumps if a != 0"),
    "iflt": ("label", "pops a, jumps if a < 0"),
    "ifle": ("label", "pops a, jumps if a <= 0"),
    "ifgt": ("label", "pops a, jumps if a > 0"),
    "ifge": ("label", "pops a, jumps if a >= 0"),
    "if_icmpeq": ("label", "pops b and a, jumps if a == b"),
    "if_icmpne": ("label", "pops b and a, jumps if a != b"),
    "if_icmplt": ("label", "pops b and a, jumps if a < b"),
    "if_icmple": ("label", "pops b and a, jumps if a <= b"),
    "if_icmpgt": ("label", "pops b and a, jumps if a > b"),
    "if_icmpge": ("label", "pops b and a, jumps if a >= b"),
    "if_acmpeq": ("label", "pops two references, jumps if they are equal"),
    "if_acmpne": ("label", "pops two references, jumps if they differ"),
    "ifnull": ("label", "pops a reference, jumps if it is null"),
    "ifnonnull": ("label", "pops a reference, jumps if it is not null"),
    "invokestatic": ("Class.name(types) type", "calls a static method of the class"),
    "ireturn": ("", "returns the int on top of the stack"),
    "areturn": ("", "returns the reference on top of the stack"),
    "return": ("", "returns from a method of type void"),
    "getstatic": ("java.lang.System.out java.io.PrintStream", "pushes System.out"),
    "invokevirtual": ("java.io.PrintStream.println(type) void",
                      "prints the value on top of the stack"),
}

_SIMULATED = [Candidate(name, name, ops, hint)
              for name, (ops, hint) in sorted(INSTRUCTIONS.items())]
_ALL = [Candidate(name, name, *INSTRUCTIONS[name]) if name in INSTRUCTIONS else
        Candidate(name, name, "", "not executed by the simulator", simulated=False)
        for name in sorted(ALL_INSTRUCTIONS)]

# the directives of the programs that the simulator runs, completed with what
# usually follows them
_COMMON_DIRECTIVES = [Candidate(text, text, "", hint) for text, hint in (
    (".class public", "the name of the class follows"),
    (".super java.lang.Object", "the superclass"),
    (".method public static", "begins a method: name(parameter types) result type"),
    (".end method", "ends the method"),
    (".limit stack", "the size of the operand stack follows"),
    (".limit locals", "the number of local variables follows"),
    (".locals", "the names of the local variables follow, e.g. .locals n, s"),
)]
_OTHER_DIRECTIVES = [Candidate(d, d, "", "ignored by the simulator") for d in """
.annotation .attribute .bytecode .catch .debug .deprecated .enclosing .field
.implements .inner .interface .line .set .signature .source .stack .throws .var
""".split()]

_LOCAL_OPS = frozenset("iload istore aload astore iinc iload_w istore_w aload_w "
                       "astore_w iinc_w".split())

_PRINT_TYPES = ("int", "char", "boolean", "java.lang.String", "java.lang.Object")
_PRINT_METHODS = [Candidate("java.io.PrintStream.%s(%s) void" % (name, t),
                            "java.io.PrintStream.%s(%s) void" % (name, t), "",
                            "prints %s%s" % ("a value of type %s" % t,
                                             " and a newline" if name == "println" else ""))
                  for name in ("print", "println") for t in _PRINT_TYPES]
_PRINT_METHODS.append(Candidate("java.io.PrintStream.println() void",
                                "java.io.PrintStream.println() void", "", "prints a newline"))
_STREAMS = [Candidate("java.lang.System.%s java.io.PrintStream" % s,
                      "java.lang.System.%s java.io.PrintStream" % s, "",
                      "the standard %s stream" % ("output" if s == "out" else "error"))
            for s in ("out", "err")]


def _method_range(lines, row):
    """The pair (first, last) of the rows of the method that contains the
    row, or None if the row is outside of a method."""
    first = None
    for r in range(min(row, len(lines) - 1), -1, -1):
        w = _first_word(lines[r])
        if w == ".method":
            first = r
            break
        if w == ".end" and r < row:
            return None
    if first is None:
        return None
    last = len(lines) - 1
    for r in range(max(row, first + 1), len(lines)):
        if _first_word(lines[r]) == ".end":
            last = r
            break
    return first, last


def _labels(lines, rows):
    result = []
    for r in range(rows[0], rows[1] + 1):
        if is_label_line(lines[r]):
            name = scan(lines[r])[0][0][2]
            if name not in (c.insert for c in result):
                result.append(Candidate(name, name, "", "line %d" % (r + 1)))
    return result


def _local_names(lines, rows):
    for r in range(rows[0], rows[1] + 1):
        line = lines[r]
        words, comment = scan(line)
        if words and words[0][2] == ".locals":
            text = line[words[0][1]:comment]
            names = [w for w in text.replace(",", " ").split() if w]
            return [Candidate(name, name, "", "LV+%d" % k) for k, name in enumerate(names)]
    return []


def _class_name(lines):
    for line in lines:
        words, _ = scan(line)
        if words and words[0][2] in (".class", ".interface"):
            names = [w for _, _, w in words[1:] if w not in ACCESS]
            if names:
                return names[-1].replace("/", ".")
    return None


def _static_methods(lines):
    owner = _class_name(lines) or "?"
    result = []
    for r, line in enumerate(lines):
        words, _ = scan(line)
        if not words or words[0][2] != ".method":
            continue
        access, rest = set(), []
        for _, _, w in words[1:]:
            if not rest and w in ACCESS:
                access.add(w)
            else:
                rest.append(w)
        sig = " ".join(rest)
        if "static" not in access or "(" not in sig or sig.startswith(("<", "main(")):
            continue                # main is not called by the program
        text = "%s.%s" % (owner, sig)
        result.append(Candidate(text, text, "", "line %d" % (r + 1)))
    return result


def _first_word_candidates(typed, inside_method):
    if typed.startswith(".") or (not typed and not inside_method):
        pool = [c for c in _COMMON_DIRECTIVES if c.insert.startswith(typed)]
        return pool or [c for c in _OTHER_DIRECTIVES if c.insert.startswith(typed)]
    pool = [c for c in _SIMULATED if c.insert.startswith(typed)]
    return pool or [c for c in _ALL if c.insert.startswith(typed)]


def _operand_candidates(lines, row, previous):
    """The candidates for an operand (all, not only those that fit the typed
    text), and whether the operand reaches to the cursor (it may contain
    blanks, e.g. a method)."""
    first = previous[0][2]
    rows = _method_range(lines, row)
    if first == "invokestatic":
        return _static_methods(lines), True
    if first == "invokevirtual":
        return _PRINT_METHODS, True
    if first == "getstatic":
        return _STREAMS, True
    if first == ".method":
        if all(w in ACCESS for _, _, w in previous[1:]):
            used = {w for _, _, w in previous[1:]}
            words = [Candidate(w, w) for w in ("public", "static") if w not in used]
            main = "main(java.lang.String[]) void"
            return words + [Candidate(main, main, "", "the method where the program starts")], False
        return [], False
    if len(previous) != 1:
        return [], False
    if first in BRANCHES:
        return (_labels(lines, rows) if rows else []), False
    if first in _LOCAL_OPS:
        return (_local_names(lines, rows) if rows else []), False
    simple = {".limit": ("stack", "locals"), ".end": ("method",),
              ".super": ("java.lang.Object",), ".class": ("public",)}
    return [Candidate(w, w) for w in simple.get(first, ())], False


def complete(lines, row, col, chain=True):
    """The completion at column col of the line row (counted from 0) of the
    text, given as a list of lines.  Returns a Completion, whose candidates
    may be empty, or None if nothing can be completed there (in a comment, in
    a string or after a label)."""
    line = lines[row] if 0 <= row < len(lines) else ""
    before = line[:col]
    words, comment = scan(before)
    if comment is not None:
        return None
    if words and words[-1][2].startswith('"') and words[-1][1] == col:
        return None                         # in a string
    if words and words[-1][1] == col and words[-1][2] not in (":", "="):
        previous, start = words[:-1], words[-1][0]
    else:
        previous, start = words, col
    if not previous:
        cands = _first_word_candidates(before[start:], _method_range(lines, row) is not None)
    elif len(previous) >= 2 and previous[1][2] == ":":
        return None                         # after a label
    else:
        cands, whole = _operand_candidates(lines, row, previous)
        if whole and len(previous) > 1:
            start = previous[1][0]
    typed = before[start:]
    result = Completion(start, [c for c in cands if c.insert.startswith(typed)])
    # a complete word: continue with its operand
    if (chain and len(result.candidates) == 1 and result.candidates[0].insert == typed
            and typed and not line[col:].strip()):
        after = complete(lines[:row] + [before + " "] + lines[row + 1:], row, col + 1,
                         chain=False)
        if after is not None and after.candidates and after.start == col + 1:
            return Completion(col, [replace(c, insert=" " + c.insert)
                                    for c in after.candidates])
    return result
