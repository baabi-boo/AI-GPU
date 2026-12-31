# SPDX-License-Identifier: Apache-2.0
"""Typed test adapter for paired sequence and terminal-state APIs."""

from __future__ import annotations

import ctypes as c
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aigpu_paged.test_native import F32, Handle, U32, library

case = unittest.TestCase()


def ok(lib, rc):
    case.assertEqual(rc, 0, lib.aigpu_flash_error().decode())


def close(actual, expected, where):
    case.assertEqual(len(actual), len(expected), where)
    for i, (y, z) in enumerate(zip(actual, expected)):
        if not math.isclose(y, z, rel_tol=6e-6, abs_tol=2e-7):
            case.fail(f"{where} index {i} got {y} expected {z}")


class Protocol:
    """A device is opened only on entry to a context carrying a module."""

    masks = ("enabled", "reset")

    def __init__(self, path, prefix, shape, count, image=None):
        class Counts(c.Structure):
            _fields_ = [("elements", c.c_uint64 * count)] + [(key, c.c_uint64) for key in (
                "result_elements", "final_elements", "workspace_bytes", "staging_bytes", "device_bytes",
            )]

        class Buffers(c.Structure):
            _fields_ = [("inputs", Handle * count)] + [(name, Handle) for name in (
                "upstream", "final_upstream", "enabled", "reset", "result", "final_state",
            )] + [("derivatives", Handle * count)]

        self.lib = library(path)
        self.image = image
        self.handle = Handle()
        self.buffers = Buffers
        self.counts = Counts
        self.count = count
        self.requirements = getattr(self.lib, prefix + "_requirements")
        self.host = getattr(self.lib, prefix + "_host")
        self.device = getattr(self.lib, prefix + "_run")
        self.requirements.argtypes = [c.POINTER(shape), c.POINTER(Counts)]
        jobs = [c.POINTER(shape), c.POINTER(Buffers)]
        self.host.argtypes = [*jobs, U32]
        self.device.argtypes = [Handle, *jobs]
        for fn in (self.requirements, self.host, self.device):
            fn.restype = c.c_int32

    def __enter__(self):
        if self.image:
            ok(self.lib, self.lib.aigpu_flash_open(str(self.image).encode(), 2, c.byref(self.handle)))
        return self

    def __exit__(self, *exc):
        if self.handle:
            ok(self.lib, self.lib.aigpu_flash_close(self.handle))
            self.handle = Handle()

    def evaluate(self, shape, inputs, results, workers=7, *, reject=False):
        info = self.counts()
        ok(self.lib, self.requirements(shape, info))
        expected = [len(inputs.get(i, ())) for i in range(self.count)]
        case.assertEqual(list(info.elements), expected)
        case.assertEqual(info.result_elements, results["result"])
        case.assertEqual(info.final_elements, results.get("final_state", 0))
        arrays = self.buffers()
        sources = {}
        for key, values in inputs.items():
            kind = c.c_uint8 if key in self.masks else F32
            sources[key] = (kind * len(values))(*values)
            if isinstance(key, int):
                arrays.inputs[key] = c.addressof(sources[key])
            else:
                setattr(arrays, key, c.addressof(sources[key]))
        sizes = dict(results)
        for i, n in enumerate(expected):
            if shape.gradients & (1 << i):
                sizes[i] = n
        outputs = {}
        for key, n in sizes.items():
            outputs[key] = (F32 * n)(*([594.125] * n))
            if isinstance(key, int):
                arrays.derivatives[key] = c.addressof(outputs[key])
            else:
                setattr(arrays, key, c.addressof(outputs[key]))
        case.assertEqual(info.staging_bytes, 4 * sum(sizes.values()))
        case.assertEqual(info.device_bytes,
                         sum(c.sizeof(t) for t in sources.values()) + info.staging_bytes + info.workspace_bytes)
        if self.handle:
            status = self.device(self.handle, shape, arrays)
        else:
            status = self.host(shape, arrays, workers)
        if reject:
            case.assertNotEqual(status, 0)
            case.assertTrue(self.lib.aigpu_flash_error())
            for target in outputs.values():
                case.assertTrue(all(x == 594.125 for x in target))
        else:
            ok(self.lib, status)
        return {key: list(array) for key, array in outputs.items()}
