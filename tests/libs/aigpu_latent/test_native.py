# SPDX-License-Identifier: Apache-2.0
"""Check the MLA ABI against independent explicit expansion in Python."""

import ctypes as c
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import (Array, F32, Handle, Shape, U32, library,
                                     reference, source)


class LatentShape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "queries", "keys", "heads", "kv_heads", "content", "rotary", "values",
        "rank", "window", "page_size", "page_count", "first_offset", "partitions",
    )] + [("scale", F32), ("cap", F32)]


class LatentSizes(c.Structure):
    _fields_ = [(name, c.c_uint64) for name in (
        "q_elements", "latent_elements", "pe_elements", "projection_elements",
        "y_elements", "page_ids", "arena_bytes", "metadata_bytes",
        "workspace_bytes", "device_bytes",
    )]


def expand(shape, code, positions, projection):
    rows = shape.page_count * shape.page_size or shape.keys
    keys = []
    values = []
    for row in range(rows):
        for group in range(shape.kv_heads):
            for i in range(shape.content + shape.values):
                first = (group * (shape.content + shape.values) + i) * shape.rank
                dot = math.fsum(code[row * shape.rank + r] * projection[first + r]
                                for r in range(shape.rank))
                (keys if i < shape.content else values).append(dot)
            keys.extend(positions[row * shape.rotary:(row + 1) * shape.rotary])
    geometry = Shape(shape.queries, shape.keys, shape.heads, shape.kv_heads,
                     shape.content + shape.rotary, shape.values, shape.window, shape.page_size,
                     shape.page_count, shape.first_offset, shape.partitions, shape.scale, shape.cap)
    return geometry, (F32 * len(keys))(*keys), (F32 * len(values))(*values)


def run(path, module):
    case = unittest.TestCase()
    lib = library(path)
    lib.aigpu_mla_requirements.argtypes = [c.POINTER(LatentShape), c.POINTER(LatentSizes)]
    lib.aigpu_mla_requirements.restype = c.c_int32
    lib.aigpu_mla_run.argtypes = [
        Handle, c.POINTER(LatentShape), Array, Array, Array, Array, c.POINTER(U32), Array,
    ]
    lib.aigpu_mla_run.restype = c.c_int32
    case.assertEqual(c.sizeof(LatentShape), 60)
    case.assertEqual(c.sizeof(LatentSizes), 80)
    sizes = LatentSizes()
    direct = LatentShape(2, 3, 2, 2, 2, 2, 3, 2, 0, 0, 0, 0, 1, .25, 0)
    paged = LatentShape(1, 4, 2, 1, 2, 2, 1, 3, 3, 2, 2, 1, 2, .5, 1.25)

    def success(code):
        case.assertEqual(code, 0, lib.aigpu_flash_error().decode())
        case.assertEqual(lib.aigpu_flash_error(), b"")

    success(lib.aigpu_mla_requirements(direct, sizes))
    case.assertEqual((sizes.q_elements, sizes.latent_elements, sizes.pe_elements), (16, 6, 6))
    case.assertEqual((sizes.projection_elements, sizes.y_elements), (20, 12))
    for field, value in (
        ("queries", 4), ("kv_heads", 3), ("rank", 0), ("rotary", 0),
        ("content", 0), ("content", 2**32 - 1), ("rank", 2**32 - 1),
        ("page_size", 1), ("scale", 0), ("cap", math.inf), ("partitions", 0),
    ):
        bad = LatentShape.from_buffer_copy(direct)
        setattr(bad, field, value)
        saved = bytes(sizes)
        case.assertNotEqual(lib.aigpu_mla_requirements(bad, sizes), 0)
        case.assertTrue(lib.aigpu_flash_error())
        case.assertEqual(bytes(sizes), saved)

    handle = Handle()
    success(lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle)))
    try:
        for shape, pages in ((direct, None), (paged, (U32 * 3)(1, 0, 1))):
            success(lib.aigpu_mla_requirements(shape, sizes))
            case.assertEqual(sizes.page_ids, len(pages) if pages is not None else 0)
            case.assertEqual(sizes.device_bytes,
                             sizes.arena_bytes + sizes.metadata_bytes + sizes.workspace_bytes)
            case.assertEqual(bool(sizes.workspace_bytes), shape.partitions > 1)
            q = source(sizes.q_elements, 0)
            latent = source(sizes.latent_elements, 1)
            pe = source(sizes.pe_elements, 2)
            weights = source(sizes.projection_elements, 3)
            out = source(sizes.y_elements, 4)
            saved = bytes(out)
            geometry, k, v = expand(shape, latent, pe, weights)
            expected = reference(geometry, q, k, v, pages)

            def reject(code, p, w, page_ids, target):
                case.assertNotEqual(lib.aigpu_mla_run(handle, shape, q, code, p, w,
                                                     page_ids, target), 0)
                case.assertTrue(lib.aigpu_flash_error())
                case.assertEqual(saved, bytes(out))

            reject(None, pe, weights, pages, out)
            reject(latent, None, weights, pages, out)
            reject(latent, pe, None, pages, out)
            reject(latent, pe, weights, pages, q)
            if pages is not None:
                reject(latent, pe, weights, (U32 * 3)(0, 2, 1), out)
            old = weights[0]
            weights[0] = math.nan
            reject(latent, pe, weights, pages, out)
            weights[0] = old
            success(lib.aigpu_mla_run(handle, shape, q, latent, pe, weights, pages, out))
            expanded = source(sizes.y_elements, 6)
            success(lib.aigpu_flash_run(handle, geometry, q, k, v, pages, expanded))
            for wanted, compressed, full in zip(expected, out, expanded, strict=True):
                case.assertAlmostEqual(wanted, compressed, delta=3e-6)
                case.assertAlmostEqual(wanted, full, delta=3e-6)
    finally:
        success(lib.aigpu_flash_close(handle))
    print("RV64 ctypes dense and paged latent attention passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
