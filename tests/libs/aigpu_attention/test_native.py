# SPDX-License-Identifier: Apache-2.0
"""Independent flat-array reference and numerical derivatives for the attention C API."""

import ctypes as c
import math
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aigpu_paged.test_native import Array, F32, Handle, U32, library

U8 = c.c_uint8
U64 = c.c_uint64
FULL = 2**32 - 1
SEQUENCES, BIAS, MASK, KEEP, SLOPES, SCALES, LSE, ENTROPY, G_LSE, G_ENTROPY = (
    1 << i for i in range(10)
)
DQ, DK, DV, DB, DH, DS = (1 << i for i in range(6))


class Shape(c.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "queries", "keys", "heads", "kv_heads", "width", "values", "order",
        "flags", "gradients", "partitions", "left", "right", "sinks",
        "bias_axes", "mask_axes", "keep_axes", "query_block", "key_block", "block_scope",
        "block_entries", "first_position", "positions", "first_feature", "rotary_features",
        "pairing", "reserved",
    )] + [(name, F32) for name in ("scale", "cap", "multiplier")]


class Sequence(c.Structure):
    _fields_ = [(name, U32) for name in ("queries", "keys", "query_origin", "key_origin")]


class Sizes(c.Structure):
    _fields_ = [(name, U64) for name in (
        "query_rows", "kv_rows", "query", "key", "value", "output", "bias", "mask", "keep",
        "rotary", "offsets", "arena", "metadata", "tape", "split", "device",
    )]


class Arrays(c.Structure):
    _fields_ = [(name, Array) for name in (
        "query", "key", "value", "bias", "slopes", "head_scales", "rotary",
    )] + [
        ("sequences", c.POINTER(Sequence)), ("mask", c.POINTER(U8)), ("keep", c.POINTER(U8)),
        ("offsets", c.POINTER(U32)), ("columns", c.POINTER(U32)),
    ] + [(name, Array) for name in (
        "upstream", "g_logsumexp", "g_entropy", "output", "logsumexp", "entropy",
        "d_query", "d_key", "d_value", "d_bias", "d_heads", "d_shared",
    )]


def functions(path):
    lib = library(path)
    base = [c.POINTER(Shape), c.POINTER(Arrays)]
    lib.aigpu_attn_requirements.argtypes = [c.POINTER(Shape), c.POINTER(Sizes)]
    lib.aigpu_attn_host.argtypes = [*base, U32]
    lib.aigpu_attn_run.argtypes = [Handle, *base]
    for fn in (lib.aigpu_attn_requirements, lib.aigpu_attn_host, lib.aigpu_attn_run):
        fn.restype = c.c_int32
    return lib


def project(shape, slot, head, token, axes=7, kv=False):
    index = 0
    terms = [(4, slot, shape.batches), (2, head, shape.kv_heads if kv else shape.heads),
             (1, token, shape.keys if kv else shape.queries)]
    if shape.order:
        terms[1], terms[2] = terms[2], terms[1]
    for bit, part, width in terms:
        if axes & bit:
            index = index * width + part
    return index


def rotate(shape, data, vector, position):
    pairs = shape.rotary_features // 2
    for i in range(pairs):
        angle = 2*((position - shape.first_position)*pairs + i)
        cosine, sine = data.rotary[angle:angle+2]
        a = shape.first_feature + (i if shape.pairing else 2*i)
        b = a + (pairs if shape.pairing else 1)
        x, y = vector[a], vector[b]
        vector[a], vector[b] = x*cosine-y*sine, x*sine+y*cosine
    return vector


def block(shape, data, batch, head, token, key):
    if not shape.query_block:
        return True
    plane = (0, batch, head, batch*shape.heads+head)[shape.block_scope]
    rows = math.ceil(shape.queries / shape.query_block)
    offset = plane*rows + token//shape.query_block
    start, stop = data.offsets[offset:offset+2]
    return start < stop and key//shape.key_block in data.columns[start:stop]


def reference(shape, data):
    count = shape.batches * shape.heads * shape.queries
    output = [0.]*(count*shape.values)
    partition = [0.]*count
    entropy = [0.]*count
    for slot in range(shape.batches):
        limits = data.sequences[slot] if data.sequences else Sequence(shape.queries, shape.keys)
        for head in range(shape.heads):
            shared = head // (shape.heads // shape.kv_heads)
            scale = shape.scale * (data.head_scales[head] if data.head_scales else 1.)
            for token in range(limits.queries):
                row = project(shape, slot, head, token)
                position = token + limits.query_origin
                start = row*shape.width
                q = rotate(shape, data, data.query[start:start+shape.width], position)
                terms = []
                for i in range(limits.keys):
                    distance = int(limits.key_origin + i) - int(position)
                    if distance > shape.right or (distance < -shape.left and i >= shape.sinks):
                        continue
                    if not block(shape, data, slot, head, token, i):
                        continue

                    def index(axes):
                        return project(shape, slot, head, token, axes)*shape.keys+i

                    if data.mask and not data.mask[index(shape.mask_axes)]:
                        continue
                    r = project(shape, slot, shared, i, kv=True)
                    j = r*shape.width
                    k = rotate(shape, data, data.key[j:j+shape.width], i + limits.key_origin)
                    score = scale * math.fsum(x*y for x, y in zip(q, k, strict=True))
                    if data.slopes:
                        score += distance*data.slopes[head]
                    if data.bias:
                        score += data.bias[index(shape.bias_axes)]
                    if shape.cap:
                        score = shape.cap*math.tanh(score/shape.cap)
                    factor = shape.multiplier * data.keep[index(shape.keep_axes)] if data.keep else 1.
                    terms.append((score, factor, r))
                if not terms:
                    continue
                maximum = max(term[0] for term in terms)
                logs = [score - maximum for score, _, _ in terms]
                weights = [math.exp(value) for value in logs]
                mass = math.fsum(weights)
                partition[row] = maximum + math.log(mass)
                entropy[row] = math.log(mass) - math.fsum(
                    p*d for p, d in zip(weights, logs, strict=True)) / mass
                for lane in range(shape.values):
                    output[row*shape.values + lane] = math.fsum(
                        factor*weight*data.value[r*shape.values + lane]
                        for (_, factor, r), weight in zip(terms, weights, strict=True)) / mass
    return output, partition, entropy


def objective(shape, data):
    vectors = reference(shape, data)
    gradients = data.upstream, data.g_logsumexp, data.g_entropy
    return math.fsum(sum(value*incoming[i] for i, value in enumerate(vector))
                     for vector, incoming in zip(vectors, gradients, strict=True) if incoming)


def difference(shape, data, name, index=None):
    h = 2**-12
    if index is None:
        def edit(value):
            setattr(shape, name, value)
            return getattr(shape, name)
        old = getattr(shape, name)
    else:
        target = getattr(data, name)

        def edit(value):
            target[index] = value
            return target[index]
        old = target[index]
    high = edit(old+h)
    plus = objective(shape, data)
    low = edit(old-h)
    minus = objective(shape, data)
    edit(old)
    return (plus-minus)/(high-low)


def gradients(shape, arrays, size):
    wanted = {}
    for field, bit in (("query", DQ), ("key", DK), ("value", DV), ("bias", DB)):
        if shape.gradients & bit:
            wanted["d_" + field] = [difference(shape, arrays, field, index)
                                    for index in range(getattr(size, field))]
    if shape.gradients & DH:
        wanted["d_heads"] = [
            difference(shape, arrays, name, index) if getattr(arrays, name) else 0.
            for index in range(shape.heads) for name in ("head_scales", "slopes")
        ]
    if shape.gradients & DS:
        wanted["d_shared"] = [difference(shape, arrays, "scale"),
                              difference(shape, arrays, "cap") if shape.cap else 0.]
    return wanted

def sparse(shape):
    if not shape.query_block:
        return None, None
    slots = (1, shape.batches, shape.heads, shape.batches*shape.heads)[shape.block_scope]
    rows = slots*math.ceil(shape.queries/shape.query_block)
    blocks = math.ceil(shape.keys/shape.key_block)
    offsets = [0]
    columns = []
    for row in range(rows):
        if row % 4 != 3:
            columns += [key for key in range(blocks) if not key or (key+row) % 5]
        offsets.append(len(columns))
    shape.block_entries = len(columns)
    return (U32*len(offsets))(*offsets), (U32*len(columns))(*columns)


def example(lib, shape, handle=None):
    case = unittest.TestCase()

    def success(code):
        case.assertEqual(code, 0, lib.aigpu_flash_error().decode())
        case.assertEqual(lib.aigpu_flash_error(), b"")

    offsets, columns = sparse(shape)
    size = Sizes()
    success(lib.aigpu_attn_requirements(shape, size))
    case.assertEqual(size.query_rows, shape.batches*shape.heads*shape.queries)
    case.assertEqual(size.kv_rows, shape.batches*shape.kv_heads*shape.keys)
    case.assertEqual(size.split, (80 + 8*shape.values)*size.query_rows*shape.partitions)
    case.assertEqual(size.device, size.arena+size.metadata+size.tape+size.split)
    flags = shape.flags
    rng = random.Random(964)

    def floats(n, positive=False):
        if not n:
            return None
        return (F32*n)(*(rng.uniform(.3 if positive else -.85, 1.) for _ in range(n)))

    def binary(n, clear):
        return (U8*n)(*(int(i % clear != clear-1) for i in range(n))) if n else None

    seqs = None
    if flags & SEQUENCES:
        seqs = (Sequence*shape.batches)(*(
            Sequence(shape.queries - (i % 2), shape.keys - (i % 2),
                     shape.first_position + 1, shape.first_position)
            for i in range(shape.batches)))
    data = Arrays(floats(size.query), floats(size.key), floats(size.value),
                  floats(size.bias), floats(shape.heads) if flags & SLOPES else None,
                  floats(shape.heads, True) if flags & SCALES else None,
                  floats(size.rotary), seqs, binary(size.mask, 5), binary(size.keep, 3),
                  offsets, columns, floats(size.output) if shape.gradients else None,
                  floats(size.query_rows) if flags & G_LSE else None,
                  floats(size.query_rows) if flags & G_ENTROPY else None)
    results = reference(shape, data)
    wanted = {"output": results[0]}
    if flags & LSE:
        wanted["logsumexp"] = results[1]
    if flags & ENTROPY:
        wanted["entropy"] = results[2]
    if shape.gradients:
        wanted.update(gradients(shape, data, size))
    buffers = {name: floats(len(target)) for name, target in wanted.items()}
    for name, buf in buffers.items():
        setattr(data, name, buf)

    def check():
        for name, reference_values in wanted.items():
            for i, (value, target) in enumerate(zip(buffers[name], reference_values, strict=True)):
                case.assertAlmostEqual(value, target, delta=4e-6*(1+abs(target)), msg=f"{name}[{i}]")

    def saved():
        return [bytes(x) for x in buffers.values()]

    def reject(**fields):
        invalid = Arrays.from_buffer_copy(data)
        before = saved()
        for name, value in fields.items():
            setattr(invalid, name, value)
        case.assertNotEqual(lib.aigpu_attn_host(shape, invalid, 2), 0)
        case.assertTrue(lib.aigpu_flash_error())
        if handle:
            case.assertNotEqual(lib.aigpu_attn_run(handle, shape, invalid), 0)
        case.assertEqual(before, saved())

    def corrupt(pointer, index, value):
        old = pointer[index]
        pointer[index] = value
        reject()
        pointer[index] = old

    reject(output=data.query)
    reject(query=None)
    reject(slopes=None if data.slopes else data.query)
    reject(bias=None if data.bias else data.key)
    reject(upstream=None if data.upstream else data.value)
    reject(d_key=data.output)
    reject(g_entropy=None if data.g_entropy else data.query)
    reject(rotary=None if data.rotary else data.output)
    reject(mask=None if data.mask else c.cast(data.output, c.POINTER(U8)))
    if data.sequences:
        reject(sequences=None)
        reject(sequences=c.cast(data.output, c.POINTER(Sequence)))
        old = seqs[0].queries
        seqs[0].queries = shape.queries + 1
        reject()
        seqs[0].queries = old
    if data.rotary:
        corrupt(data.rotary, 0, math.inf)
        if data.sequences:
            old = seqs[0].query_origin
            seqs[0].query_origin = shape.first_position + shape.positions
            reject()
            seqs[0].query_origin = old
    if data.head_scales:
        corrupt(data.head_scales, 0, 0)
    if offsets:
        corrupt(offsets, size.offsets-1, shape.block_entries+1)
        reject(columns=None)
        corrupt(columns, 0, shape.keys)
    if data.mask:
        corrupt(data.mask, size.mask-1, 2)
        reject(mask=c.cast(data.output, c.POINTER(U8)))
    if data.keep:
        corrupt(data.keep, 0, 2)
    success(lib.aigpu_attn_host(shape, data, 5))
    check()
    first = saved()
    success(lib.aigpu_attn_host(shape, data, 1))
    case.assertEqual(saved(), first)
    if handle:
        for buf in buffers.values():
            c.memset(c.addressof(buf), 0xa5, c.sizeof(buf))
        success(lib.aigpu_attn_run(handle, shape, data))
        check()


def run(path, module=None):
    case = unittest.TestCase()
    case.assertEqual(c.sizeof(Shape), 120)
    case.assertEqual(c.sizeof(Sizes), 128)
    case.assertEqual(c.sizeof(Arrays), 24*c.sizeof(Handle))
    lib = functions(path)
    for order in (0, 1):
        for axes in range(8):
            flags = BIAS | MASK | SLOPES | KEEP | LSE | ENTROPY
            shape = Shape(2, 3, 5, 2, 1, 3, 2, order, flags, DB | DH | DS,
                          axes % 4, 1, 2, 1, axes, (axes+2)%8, (axes+3)%8,
                          2, 2, axes % 4, scale=.75, multiplier=1.25)
            example(lib, shape)
    for leaf in (0, DQ, DK, DV, DS, DQ | DK | DV):
        example(lib, Shape(1, 2, 3, 2, 1, 2, 3, flags=ENTROPY, gradients=leaf,
                           left=FULL, right=FULL, scale=.5))
    example(lib, Shape(2, 3, 5, 2, 1, 6, 3, 1, 1023, 63, 3, 2, 1, 1, 6, 3, 5,
                       2, 2, 2, first_position=3, positions=5, first_feature=1,
                       rotary_features=4, pairing=1, scale=.5, cap=1.25, multiplier=1.4))
    handle = Handle()
    if module:
        success = lib.aigpu_flash_open(str(module).encode(), 2, c.byref(handle))
        case.assertEqual(success, 0, lib.aigpu_flash_error().decode())
    try:
        example(lib, Shape(1, 2, 3, 2, 1, 2, 2, left=FULL, right=0, scale=.7), handle)
        example(lib, Shape(1, 2, 3, 2, 1, 2, 2, 1, 1023, 63, 2, 2, 1, 1, 1, 3, 2,
                           1, 1, 0, first_position=3, positions=3, rotary_features=2,
                           scale=.75, cap=1.25, multiplier=1.4), handle)
    finally:
        if handle:
            case.assertEqual(lib.aigpu_flash_close(handle), 0)
    target = "host and RV64" if module else "host"
    print(f"C17 ctypes attention {target} score projections, derivatives and layouts passed")


if __name__ == "__main__":
    run(*sys.argv[1:])
