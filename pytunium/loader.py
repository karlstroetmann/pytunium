"""
Loads a program: first pytunia checks the syntax (if it is installed), then the
simulator parses the program (program.py).
"""

from dataclasses import dataclass, field

from .program import parse, SourceError


@dataclass
class LoadResult:
    program: object = None          # the Program, or None if there are errors
    errors: list = field(default_factory=list)      # pairs (line, message)
    warnings: list = field(default_factory=list)    # pairs (line, message)
    checked_by_pytunia: bool = False


def check_with_pytunia(text, filename):
    """Assembles the program with pytunia.  Returns the pair (available,
    errors), where errors is a list of pairs (line, message)."""
    try:
        import pytunia
    except ImportError:
        return False, []
    try:
        pytunia.assemble_string(text, name=filename)
    except pytunia.AssemblyError as e:
        return True, [(d.line, d.message) for d in e.errors]
    except Exception as e:          # an internal error of pytunia
        return True, [(None, "pytunia failed: %s" % e)]
    return True, []


def load_program(text, filename="<string>"):
    result = LoadResult()
    available, errors = check_with_pytunia(text, filename)
    result.checked_by_pytunia = available
    if errors:
        result.errors = errors
        return result
    try:
        result.program = parse(text)
    except SourceError as e:
        result.errors = e.errors
        return result
    result.warnings = result.program.warnings
    return result
