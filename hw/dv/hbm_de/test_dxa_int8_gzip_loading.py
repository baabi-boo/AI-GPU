#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Host-only regressions for the standalone matrix gzip leaf checker."""

import os
from pathlib import Path
import py_compile
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
LOADER = "test_dxa_int8_gzip.py"
TABLE = HERE.parents[2] / "sw/common/dxa_cold_product.py"


class LeafImports(unittest.TestCase):
    def test_loader(self):
        with tempfile.TemporaryDirectory() as work:
            dv = Path(work) / "hw/dv/hbm_de"
            dv.mkdir(parents=True)
            shutil.copyfile(HERE / LOADER, dv / LOADER)
            for name, live, prior in (
                ("dxa_int8_cases.py", b'"columns", 4, 16, 8, 246', b'"columns", 4, 16, 8, 245'),
                ("run_de_gzip.py", b'"verilator/bin/verilator_bin"', b'"verilator/bin/verilator_old"'),
            ):
                src = (HERE / name).read_bytes()
                self.assertIn(live, src)
                self.assertEqual(len(live), len(prior))
                path = dv / name
                path.write_bytes(src.replace(live, prior, 1))
                when = path.stat().st_mtime_ns
                py_compile.compile(str(path), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
                path.write_bytes(src)
                os.utime(path, ns=(when, when))

            with patch.object(sys, "path", sys.path[:]), patch.dict(sys.modules):
                # Ignore any helpers already loaded by a parent test runner.
                for name in ("dxa_int8_cases", "run_de_gzip"):
                    sys.modules.pop(name, None)
                data = runpy.run_path(str(dv / LOADER))
            self.assertEqual(next(data["smoke"]()).seed, 246)
            roles = runpy.run_path(str(TABLE))
            contract = dict(host_roles_sha256=data["digest"](TABLE), verilator_inputs=roles["VERILATOR_INPUTS"])
            with self.assertRaisesRegex(AssertionError, "unpinned Verilator launcher"):
                data["check_launcher"](dv / LOADER, contract, TABLE)
            with self.assertRaisesRegex(AssertionError, "client host role table changed"):
                data["check_launcher"](dv / LOADER, contract, dv / "dxa_int8_cases.py")


if __name__ == "__main__":
    unittest.main()
