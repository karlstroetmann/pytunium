"""
The command line:  python3 -m pytunium [file.jas] [--font-size N] [--speed N]
"""

import argparse
import os
import sys

EXAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="pytunium",
        description="A simulator for programs written in the assembler language "
                    "of pytunia.")
    parser.add_argument("file", nargs="?",
                        help="the assembler program (default: the example Sum.jas)")
    parser.add_argument("--font-size", type=int, default=14, metavar="N",
                        help="the size of the fonts (default: 14)")
    parser.add_argument("--speed", type=int, default=5, choices=range(1, 11),
                        metavar="N", help="the speed of Play, 1 (slow) to 10 "
                                          "(no animation); default: 5")
    args = parser.parse_args(argv)
    path = args.file
    note = None
    if path is None:
        path = os.path.join(EXAMPLES, "Sum.jas")
        note = ("No file was given, so the example Sum.jas is shown.  "
                "Use Open… to load another program.")
    elif not os.path.isfile(path):
        parser.error("cannot find the file %s" % path)
    try:
        from .gui import run
    except ImportError as e:
        sys.exit("pytunium needs Tkinter, which is not available: %s\n"
                 "On macOS with Homebrew: brew install python-tk; "
                 "on Debian/Ubuntu: sudo apt install python3-tk" % e)
    run(path, font_size=args.font_size, speed=args.speed, note=note)


if __name__ == "__main__":
    main()
