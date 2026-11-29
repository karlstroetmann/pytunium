"""
The values that the simulated JVM keeps in the cells of its stack, and the
integer arithmetic of Java.

Integers are Python ints in the range of a Java int (32 bits, two's
complement).  References and the bookkeeping cells of a stack frame are
represented by the small classes below.
"""

INT_MIN = -2**31
INT_MAX = 2**31 - 1


def int32(x):
    """The lowest 32 bits of x as a signed Java int."""
    return (x + 2**31) % 2**32 - 2**31


def java_div(a, b):
    """Integer division as in Java: the quotient is rounded towards 0.
    b must not be 0."""
    q = abs(a) // abs(b)
    return int32(q if (a < 0) == (b < 0) else -q)


def java_rem(a, b):
    """The remainder as in Java: it has the sign of a.  b must not be 0."""
    r = abs(a) % abs(b)
    return r if a >= 0 else -r


def is_int(v):
    return type(v) is int


class Uninitialized:
    """The contents of a local variable that has not been assigned yet."""
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __str__(self):
        return "?"

    __repr__ = __str__


UNINIT = Uninitialized()


class Ref:
    """A reference to an object on the heap."""


class StringRef(Ref):
    """A reference to a string, e.g. pushed by ldc "Hello"."""
    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text

    def __eq__(self, other):
        return isinstance(other, StringRef) and other.text == self.text

    def __hash__(self):
        return hash(self.text)

    def __str__(self):
        s = self.text.replace("\\", "\\\\").replace("\n", "\\n")
        return '"' + s.replace('"', '\\"') + '"'

    __repr__ = __str__


class PrintStreamRef(Ref):
    """A reference to java.lang.System.out or java.lang.System.err."""
    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name                # "System.out" or "System.err"

    def __eq__(self, other):
        return isinstance(other, PrintStreamRef) and other.name == self.name

    def __hash__(self):
        return hash(self.name)

    def __str__(self):
        return self.name

    __repr__ = __str__


class ArrayRef(Ref):
    """A reference to an array; only used for the argument of main."""
    __slots__ = ("type_name", "length")

    def __init__(self, type_name, length=0):
        self.type_name = type_name      # e.g. "String[]"
        self.length = length

    def __str__(self):
        return self.type_name

    __repr__ = __str__


class NullRef(Ref):
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __str__(self):
        return "null"

    __repr__ = __str__


NULL = NullRef()


class ReturnAddress:
    """The first bookkeeping cell of a stack frame: where the caller
    continues when the method returns.  ``method`` is None for main."""
    __slots__ = ("method", "index", "line")

    def __init__(self, method, index, line):
        self.method = method            # the calling Method
        self.index = index              # index of the instruction in its code
        self.line = line                # source line of that instruction

    def __str__(self):
        if self.method is None:
            return "exit"
        return "line %d" % self.line

    __repr__ = __str__


class SavedLV:
    """The second bookkeeping cell of a stack frame: the value of the
    register LV of the caller.  ``value`` is None for main."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def __str__(self):
        return "—" if self.value is None else str(self.value)

    __repr__ = __str__


def show(v, limit=None):
    """The text that represents the value v in a cell or in the working area.
    Long texts are cut to ``limit`` characters."""
    s = str(v)
    if limit is not None and len(s) > limit:
        s = s[:max(1, limit - 1)] + "…"
    return s


def type_name(v):
    """A short description of the kind of the value v for error messages."""
    if is_int(v):
        return "the int %d" % v
    if v is UNINIT:
        return "an uninitialized cell"
    if isinstance(v, StringRef):
        return "a reference to the string %s" % v
    if isinstance(v, Ref):
        return "a reference (%s)" % v
    if isinstance(v, ReturnAddress):
        return "a return address"
    if isinstance(v, SavedLV):
        return "a saved LV"
    return repr(v)
