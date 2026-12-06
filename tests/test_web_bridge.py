"""Tests of web/bridge.py, the bridge between the web version and pytunium
(no browser needed)."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web"))

import bridge  # noqa: E402

from pytunium import Machine, parse  # noqa: E402


class TestBridge(unittest.TestCase):
    def test_info(self):
        info = json.loads(bridge.info())
        self.assertIn("Sum.jas", info["examples"])
        self.assertEqual(info["gui"]["SPEED_MS"]["10"], 0)
        self.assertEqual(info["gui"]["STALE_SHOWN"], 2)
        self.assertIn("sp_fill", info["gui"]["C"])
        self.assertTrue(info["gui"]["TEMPLATE"].startswith(".class public Program"))
        keys = {k for _, rows in info["keys"]["other"] for k, _ in rows}
        self.assertIn("Ctrl+Space", keys)
        self.assertNotIn("Ctrl+Tab, Ctrl+Space", keys)
        self.assertNotIn("Ctrl+Q", keys)

    def test_steps_agree_with_the_machine(self):
        for name in json.loads(bridge.info())["examples"]:
            text = bridge.example(name)
            answer = json.loads(bridge.assemble(text, name))
            self.assertEqual(answer["errors"], [], name)
            machine = Machine(parse(text))
            output = ""
            while machine.state == "running":
                ev = machine.step()
                step = json.loads(bridge.step())
                self.assertEqual(step["event"]["insn"]["line"], ev.insn.line, name)
                self.assertEqual(step["state"]["steps"], machine.steps, name)
                self.assertEqual([[v[1] if v else None for v in step["state"]["snap"]["memory"]]],
                                 [[None if v is None else str(v) for v in machine.memory]], name)
                output += "".join(text for kind, text in step["event"]["report"] if kind == "out")
            self.assertEqual(step["state"]["state"], machine.state, name)
            self.assertTrue(output, name)

    def test_turbo_stops_at_a_breakpoint(self):
        bridge.assemble(bridge.example("Sum.jas"), "Sum.jas")
        answer = json.loads(bridge.turbo(-1, "[27]", 1000))
        self.assertTrue(answer["stop"])
        self.assertEqual(answer["state"]["line"], 27)
        self.assertEqual(answer["reports"][-1], ["info", "Stopped at the breakpoint in line 27."])
        answer = json.loads(bridge.turbo(-1, "[]", 1000))
        self.assertEqual(answer["state"]["state"], "finished")
        self.assertIn(["out", "666\n"], answer["reports"])

    def test_errors(self):
        answer = json.loads(bridge.assemble(".class public X\n.super java.lang.Object\nfoo\n", "X.jas"))
        self.assertIsNone(answer["state"])
        self.assertEqual(answer["errors"][0][0], 3)

    def test_editing(self):
        self.assertEqual(json.loads(bridge.highlight(json.dumps(["    iload 1 ; x"]))),
                         [[[12, 15, "comment"], [4, 9, "insn"]]])
        completion = json.loads(bridge.complete("    ist", 0, 7))
        self.assertEqual(completion["common"], "istore")
        self.assertEqual(bridge.tab_spaces("  "), 2)
        self.assertEqual(json.loads(bridge.toggle_comment(json.dumps(["    nop"]))), ["    ; nop"])


if __name__ == "__main__":
    unittest.main()
