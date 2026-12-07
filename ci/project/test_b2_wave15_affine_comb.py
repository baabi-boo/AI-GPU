# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

FORMAL_DIR = Path(__file__).resolve().parents[2] / "hw/dv/noc_coherence/formal"
sys.path.insert(0, str(FORMAL_DIR))
from affine_comb import normal_form


def cell(kind, **connections):
    return {"type": kind, "connections": {k: [v] for k, v in connections.items()}}


def fixture(gates, assertion):
    return {"modules": {"top": {
        "ports": {"in": {"direction": "input", "bits": [2, 3, 4]}},
        "cells": {
            **gates,
            "property": cell("$assert", A=assertion, EN="1"),
            "reach": cell("$cover", A=2, EN="1"),
            "input_constraint": cell("$assume", A=4, EN="1"),
        },
    }}}


class AffineCombTest(unittest.TestCase):
    def compile_fixture(self, design):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "netlist.json"
            path.write_text(json.dumps(design), encoding="utf-8")
            return normal_form(path)

    def test_mux_common_parity_cancels(self):
        design = fixture({
            "xor": cell("$_XOR_", A=2, B=3, Y=5),
            "mux": cell("$_MUX_", A=2, B=5, S=4, Y=6),
            "delta": cell("$_XOR_", A=6, B=2, Y=7),
            "expect": cell("$_AND_", A=3, B=4, Y=8),
            "check": cell("$_XNOR_", A=7, B=8, Y=9),
        }, 9)
        formula, counts = self.compile_fixture(design)
        self.assertEqual(counts, {"$assert": 1, "$assume": 1, "$cover": 1})
        self.assertIn('(echo "assertions")', formula)
        self.assertIn("(assert (or (and true (not true))))", formula)
        self.assertIn('(echo "cover_0")', formula)

    def test_wrong_xor_remains_a_nonconstant_failure_query(self):
        design = fixture({
            "xor": cell("$_XOR_", A=2, B=3, Y=5),
            "check": cell("$_XNOR_", A=5, B=2, Y=6),
        }, 6)
        formula, _ = self.compile_fixture(design)
        self.assertNotIn("(assert (or (and true (not true))))", formula)
        self.assertRegex(formula, r"\(assert \(or \(and true \(not \(xor true n\d+\)\)\)\)\)")

    def test_sequential_and_uninitialized_cells_fail_closed(self):
        for input_cell in (cell("$_DFF_P_", A=2, Y=5), cell("$_NOT_", A="x", Y=5)):
            with self.subTest(input_cell=input_cell), self.assertRaises(ValueError):
                self.compile_fixture(fixture({"unexpected": input_cell}, 5))

    def test_missing_property_cells_fail_closed(self):
        design = fixture({}, "1")
        del design["modules"]["top"]["cells"]["property"]
        with self.assertRaisesRegex(ValueError, "Missing formal checks"):
            self.compile_fixture(design)


if __name__ == "__main__":
    unittest.main()
