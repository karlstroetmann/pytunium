"""
pytunium: a simulator for programs written in the assembler language of pytunia.

The simulator shows the program, the stack of the Java virtual machine, and a
working area where the computation of every instruction is displayed.

    python3 -m pytunium Sum.jas
"""

__version__ = "0.5.1"

from .program import parse, Program, Method, Instruction, SourceError
from .machine import Machine, MachineError, Event
from .loader import load_program

__all__ = ["parse", "Program", "Method", "Instruction", "SourceError",
           "Machine", "MachineError", "Event", "load_program", "__version__"]
