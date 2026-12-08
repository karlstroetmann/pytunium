"""
The keys of pytunium, as F1 shows them.
"""


def key_table(aqua):
    """The list of pairs (section, rows), where rows is a list of pairs (keys,
    effect).  aqua is True on macOS, where the keys are written with the
    symbols ⌘ ⌥ ⇧ ⌃."""
    if aqua:
        mod, alt, shift, ctrl = "⌘", "⌥", "⇧", "⌃"
        redo = "⌘⇧Z"
    else:
        mod, alt, shift, ctrl = "Ctrl+", "Alt+", "Shift+", "Ctrl+"
        redo = "Ctrl+Y, Ctrl+Shift+Z"
    complete = ctrl + "Tab" if aqua else "Ctrl+Tab, Ctrl+Space"
    if aqua:
        moving = [
            ("← → ↑ ↓", "one character or line"),
            ("⌥← / ⌥→", "one word"),
            ("⌘← / ⌘→", "beginning / end of the line (also Home / End)"),
            ("⌘↑ / ⌘↓", "beginning / end of the program"),
            ("fn↑ / fn↓", "one page (PgUp / PgDn)"),
            ("⇧ + …", "the same, and selects"),
            ("⌥⌫ / ⌘⌫", "deletes the word / the line before the cursor"),
            ("⌃A ⌃E ⌃F ⌃B ⌃N ⌃P", "the Emacs keys of macOS for moving"),
            ("⌃D ⌃H ⌃K ⌃O ⌃T", "the Emacs keys of macOS for deleting, inserting and "
                              "transposing"),
        ]
    else:
        moving = [
            ("← → ↑ ↓", "one character or line"),
            ("Ctrl+← / Ctrl+→", "one word"),
            ("Home / End", "beginning / end of the line"),
            ("Ctrl+Home / Ctrl+End", "beginning / end of the program"),
            ("PgUp / PgDn", "one page"),
            ("Shift + …", "the same, and selects"),
            ("Ctrl+⌫ / Ctrl+Del", "deletes the word before / after the cursor"),
            ("Ctrl+K", "deletes the rest of the line"),
        ]
    return [
        ("Simulation: these keys work everywhere", [
            ("F5", "Play / Stop"),
            ("F6", "Step: executes one instruction"),
            ("F7", "Step Over: executes a method call completely"),
            ("F8", "Step Out: executes the rest of the current method"),
            (mod + "R", "Reset: assembles the program as shown and starts again"),
            ("Esc", "Stop.  In the program: gives the keys back to the simulation"),
        ]),
        ("Simulation: these keys work when the program is not being edited", [
            ("Space, →", "Step"),
            ("←", "Back: undoes the last instruction (as often as wanted)"),
            (shift + "Space, " + shift + "→", "Step Over"),
            (shift + "←", "Back Over: like Back, but a method call is undone completely"),
            ("↑", "Step Out"),
            ("↓", "Back Out: undoes the call of the current method"),
            ("Return", "Play / Stop"),
        ]),
        ("Files", [
            (mod + "N", "new program"),
            (mod + "O", "open a program"),
            (mod + "S", "save the program"),
            (mod + shift + "S", "save the program under a new name"),
            (mod + "Q", "quit"),
        ]),
        ("Editing the program (click into it; the blue frame shows that it is being edited)", [
            (complete, "completes the instruction as far as possible; after an "
                       "instruction, also its operand: labels, local variables, methods.  "
                       "If several completions fit, a list shows them: ↑ ↓ choose, "
                       "Return or Tab inserts, Esc closes the list"),
            ("Tab / " + shift + "Tab", "indents / unindents the line or the selected lines"),
            ("Return", "begins a new line, indented like the one above"),
            (mod + "Z", "undo"),
            (redo, "redo"),
            (mod + "X / " + mod + "C / " + mod + "V", "cut / copy / paste"),
            (mod + "A", "selects everything"),
            (mod + "/", "comments the lines out, or back in (German keyboard: also " + mod + "#)"),
            (mod + "D", "duplicates the line or the selected lines"),
            (mod + shift + "K", "deletes the line or the selected lines"),
            (alt + "↑ / " + alt + "↓", "moves the line or the selected lines up / down"),
            ("F9", "sets or removes a breakpoint in the line of the cursor (Play stops there); so does a click on the line number"),
        ]),
        ("Finding", [
            (mod + "F", "find (Return: next, " + shift + "Return: previous, Esc: close)"),
            (mod + "G / " + mod + shift + "G", "next / previous occurrence"),
            (mod + "L", "go to a line"),
        ]),
        ("Moving the cursor in the program", moving),
        ("View", [
            (mod + "+ / " + mod + "− / " + mod + "0", "larger / smaller / normal font"),
            ("mouse wheel", "scrolls the program or, over the stack, the stack"),
            ("F1", "shows this list of keys"),
        ]),
    ]
