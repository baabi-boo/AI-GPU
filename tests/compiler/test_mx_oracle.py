# SPDX-License-Identifier: Apache-2.0
"""Opt-in comparison of the Python MX integer model with the SimX TFR functional unit."""

from __future__ import annotations

import argparse
import ctypes as ct
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc.ir import ArithmeticFault
from aigpu_cc.lowp.formats import Format
from aigpu_cc.mx.fedp import fedp
from aigpu_cc.mx.instruction import Instruction


def oracle(compiler, root):
    source = Path(__file__).resolve()
    common = source.parents[2] / "sw" / "common"
    output = root / "oracle.so"
    subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2", "-fPIC",
                    "-shared", "-I", common, source.with_suffix(".cpp"), "-o", output],
                   timeout=120, check=True)
    function = ct.CDLL(str(output)).mx_oracle
    function.argtypes = [ct.c_uint32]*6 + [ct.c_uint8]*2
    function.restype = ct.c_uint32
    return function


def panel(random, kind, *, near):
    encoding = kind.element.encoding
    if kind is Format.NVFP4:
        scale = random.randint(8, 126)
        last = encoding.largest
    else:
        scale = random.randint(116, 138) if near else random.randint(0, 254)
        largest_field = 254 + encoding.bias - scale
        last = min(encoding.largest, ((largest_field+1) << encoding.fraction)-1)
    result = []
    for _ in range(2):
        packed = 0
        for start in range(0, 32, kind.bits):
            value = random.randint(1, last)
            if random.getrandbits(1):
                value |= encoding.sign
            packed |= value << start
        result.append(packed)
    return tuple(result), scale


def compare(native, seed, count):
    random = Random(seed)
    case = unittest.TestCase()
    for code in range(8, 12):
        matrix = Instruction.from_code(code)
        histogram = {"finite": 0, "overflow": 0, "underflow": 0, "rounded_up": 0, "sticky": 0}
        for i in range(count):
            a, sa = panel(random, matrix.format, near=i%2)
            b, sb = panel(random, matrix.format, near=i%2)
            carry = random.getrandbits(32)
            if i % 3 == 0 or carry & 0x7f800000 == 0x7f800000:
                carry = 0
            expected = native(code, *a, *b, carry, sa, sb)
            diagnostic = matrix.format.value, i, a, b, sa, sb, carry, hex(expected)
            if expected & 0x7f800000 == 0x7f800000:
                with case.assertRaises(ArithmeticFault, msg=diagnostic):
                    fedp(matrix, a, b, sa, sb, carry)
                histogram["overflow"] += 1
                continue
            reduction = fedp(matrix, a, b, sa, sb, carry)
            result = reduction.rounding
            case.assertEqual(result.word, expected, diagnostic)
            histogram["finite"] += 1
            histogram["underflow"] += int(result.exponent <= 0 and bool(result.total))
            histogram["rounded_up"] += int(result.increment)
            histogram["sticky"] += int(result.sticky)
        print(matrix.format.value, histogram, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="c++")
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--count", type=int, default=4096)
    parser.add_argument("--seed", type=int, default=20261231)
    args = parser.parse_args()
    if not (args.build / "config.mk").is_file():
        parser.error("choose a configured application build tree")
    if not 1 <= args.count <= 100000:
        parser.error("--count must be between 1 and 100000")
    with TemporaryDirectory(dir=args.build) as directory:
        compare(oracle(args.compiler, Path(directory)), args.seed, args.count)


if __name__ == "__main__":
    main()
