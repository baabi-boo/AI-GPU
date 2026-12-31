# SPDX-License-Identifier: Apache-2.0
"""Live scalar SimX execution of dynamic microscaling from JIT source."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import rv64
import aigpu_triton as gpu
from test_jit_simx import show
from test_microscale import encode_case, operands, packing, projection


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp, gpu.SimX(env, build_timeout_s=180) as device:
        options = rv64.Options(block=8, max_blocks=2)
        launch = device.launch(options, compare=rv64.Tolerance(), writeback=True)
        args, expected = encode_case("mxfp6_e3m2")
        summary = packing[1](*args, launch=launch)
        show(case, summary)
        for target, correct in zip(args[1:4], expected, strict=True):
            case.assertEqual(target.tobytes(), correct.tobytes())
        args, expected = operands()
        path = Path(tmp) / "application"
        launch = device.launch(options, compare=rv64.Tolerance(), destination=path, writeback=True)
        report = projection[args[5]](*args, launch=launch)
        show(case, report)
        case.assertEqual(args[4].tobytes(), expected.tobytes())
        case.assertTrue(all(value.exact for value in report.comparisons))
        case.assertEqual(report.target, "simx-rv64")
        bindings = dict(zip(("x", "weight", "factors", "residual"), args[:4], strict=True))
        supplied = report.compilation.inputs(bindings)
        compiled = report.executable.module
        replay = rv64.verify_run(compiled, supplied, path, expected_sha256=report.result.digest())
        case.assertEqual(report.compilation.outputs(replay.result.outputs), report.outputs)
        case.assertFalse(any(v.matrix_sites for v in compiled.inventories))
    print("Packed FP6 conversion and dynamic MXFP8 by MXFP4 projection passed", flush=True)


if __name__ == "__main__":
    main()
