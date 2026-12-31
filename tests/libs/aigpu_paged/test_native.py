# SPDX-License-Identifier: Apache-2.0
"""Call the C ABI from ctypes and compare with independent scalar attention."""

import ctypes as c
import math
from pathlib import Path
import sys
import unittest


U32 = c.c_uint32
F32 = c.c_float
Handle = c.c_void_p
Array = c.POINTER(F32)


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "queries", "keys", "heads", "kv_heads", "width", "values", "window",
        "page_size", "page_count", "first_offset", "partitions",
    )] + [("scale", F32), ("cap", F32)]


class Sizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "q_elements", "k_elements", "v_elements", "y_elements", "page_ids",
        "arena_bytes", "metadata_bytes", "workspace_bytes", "device_bytes",
    )]


def library(path):
    # Vortex loads its selected driver after the dispatcher library.
    # The driver must be able to resolve that dispatcher's symbols.
    lib = c.CDLL(str(Path(path).resolve(strict=True)), mode=c.RTLD_GLOBAL)
    lib.aigpu_flash_error.argtypes = []
    lib.aigpu_flash_error.restype = c.c_char_p
    lib.aigpu_flash_open.argtypes = [c.c_char_p, U32, c.POINTER(Handle)]
    lib.aigpu_flash_close.argtypes = [Handle]
    lib.aigpu_flash_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    lib.aigpu_flash_run.argtypes = [
        Handle, c.POINTER(Shape), Array, Array, Array, c.POINTER(U32), Array,
    ]
    for function in (lib.aigpu_flash_open, lib.aigpu_flash_close,
                     lib.aigpu_flash_run, lib.aigpu_flash_requirements):
        function.restype = c.c_int32
    return lib


def source(count, seed):
    values = [((i * 13 + seed * 7) % 23 - 11) / 8 for i in range(count)]
    return (F32 * count)(*values)


def reference(shape, queries, keys, values, pages):
    result = []
    for t in range(shape.queries):
        stop = shape.keys - shape.queries + t + 1
        start = max(0, stop - shape.window) if shape.window else 0
        for h in range(shape.heads):
            group = h // (shape.heads // shape.kv_heads)
            projections = []
            for key in range(start, stop):
                physical = key
                if pages is not None:
                    block, inner = divmod(shape.first_offset + key, shape.page_size)
                    physical = pages[block] * shape.page_size + inner
                row = physical * shape.kv_heads + group
                query = t * shape.heads + h
                score = shape.scale * sum(
                    queries[query * shape.width + j] * keys[row * shape.width + j]
                    for j in range(shape.width)
                )
                if shape.cap:
                    score = shape.cap * math.tanh(score / shape.cap)
                projections.append((score, row))
            peak = max(s for s, _ in projections)
            weights = [(math.exp(s - peak), row) for s, row in projections]
            for j in range(shape.values):
                numerator = sum(p * values[r * shape.values + j] for p, r in weights)
                result.append(numerator / sum(p for p, _ in weights))
    return result


def run(path, module):
    case = unittest.TestCase()
    lib = library(path)
    dense = Shape(2, 3, 2, 1, 2, 3, 0, 0, 0, 0, 1, 0.5, 0)
    paged = Shape(1, 4, 2, 1, 2, 3, 3, 2, 2, 1, 3, 0.75, 1.25)
    case.assertEqual(c.sizeof(Shape), 52)
    case.assertEqual(c.sizeof(Sizes), 72)

    def success(code):
        case.assertEqual(code, 0, lib.aigpu_flash_error().decode())
        case.assertEqual(lib.aigpu_flash_error(), b"")

    sizes = Sizes()
    success(lib.aigpu_flash_requirements(c.byref(dense), c.byref(sizes)))
    case.assertEqual(sizes.workspace_bytes, 0)
    case.assertEqual(sizes.q_elements, 8)
    case.assertEqual(sizes.k_elements, 6)
    case.assertEqual(sizes.v_elements, 9)
    case.assertEqual(sizes.y_elements, 12)
    for key, value in (
        ("queries", 4), ("width", 0), ("kv_heads", 3), ("scale", 0),
        ("cap", math.nan), ("partitions", 0), ("partitions", 4),
        ("page_size", 2), ("first_offset", 1), ("page_count", 2),
    ):
        invalid = Shape.from_buffer_copy(dense)
        setattr(invalid, key, value)
        saved = bytes(sizes)
        case.assertNotEqual(lib.aigpu_flash_requirements(invalid, sizes), 0)
        case.assertTrue(lib.aigpu_flash_error())
        case.assertEqual(bytes(sizes), saved)

    handle = Handle()
    case.assertNotEqual(lib.aigpu_flash_open(None, 1, c.byref(handle)), 0)
    case.assertIsNone(handle.value)
    success(lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle)))
    case.assertTrue(handle.value)
    try:
        other = Handle()
        case.assertEqual(lib.aigpu_flash_open(str(module).encode(), 1, c.byref(other)), 4)
        case.assertIsNone(other.value)
        for shape, pages in ((dense, None), (paged, (U32 * 3)(1, 0, 1))):
            success(lib.aigpu_flash_requirements(shape, sizes))
            case.assertEqual(sizes.page_ids, 0 if pages is None else len(pages))
            case.assertEqual(sizes.device_bytes, sizes.workspace_bytes
                             + sizes.metadata_bytes + sizes.arena_bytes)
            case.assertEqual(bool(sizes.workspace_bytes), shape.partitions > 1)
            q = source(sizes.q_elements, 1)
            k = source(sizes.k_elements, 2)
            v = source(sizes.v_elements, 3)
            y = source(sizes.y_elements, 4)
            expected = reference(shape, q, k, v, pages)
            saved = bytes(y)

            def rejects(k_arg, p_arg):
                case.assertNotEqual(lib.aigpu_flash_run(handle, shape, q, k_arg, v, p_arg, y), 0)
                case.assertTrue(lib.aigpu_flash_error())
                case.assertEqual(bytes(y), saved)

            rejects(None, pages)
            rejects(k, (U32 * 1)(0) if pages is None else None)
            if pages is not None:
                rejects(k, (U32 * 3)(0, 1, 2))
            preserved = k[0]
            k[0] = math.nan
            rejects(k, pages)
            k[0] = preserved
            success(lib.aigpu_flash_run(handle, shape, q, k, v, pages, y))
            case.assertEqual(len(expected), len(y))
            for actual, desired in zip(y, expected):
                case.assertAlmostEqual(actual, desired, delta=2e-6)
    finally:
        success(lib.aigpu_flash_close(handle))
    case.assertNotEqual(lib.aigpu_flash_close(None), 0)
    print("RV64 ctypes dense and paged attention passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
