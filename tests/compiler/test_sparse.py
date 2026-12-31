# SPDX-License-Identifier: Apache-2.0
"""Structured two-of-four codecs, packed register layout and live matrix semantics."""

from dataclasses import replace
import itertools
import json
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor, TensorType, dumps, loads, reference, rv64
from aigpu_cc import simt, sparse
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64x.matrix import MatrixType, Role
from aigpu_cc.simt.replay import ReplayLimits


def layer(b, inputs, name="", *, dtype="i8", m=9, k=33, n=7, lhs=(), rhs=(),
          transpose_b=False, transpose_out=False, bias=True, activation="none",
          layout="row", mask_layout="row", right_layout="row", seed=57):
    rng = np.random.default_rng(seed)
    bounds = (0, 23) if dtype == "u8" else (-11, 12)
    floating = dtype not in ("i8", "u8")

    def values(shape, layout):
        samples = rng.integers(*bounds, size=shape)
        return Tensor.from_array(samples / 16 if floating else samples, dtype=dtype, layout=layout)

    def port(key, value):
        label = name+key
        inputs[label] = value
        t = value.type
        return b.input(label, t.shape, t.dtype, t.layout)

    source = values((*lhs, m, k), layout)
    right = values((*rhs, n, k) if transpose_b else (*rhs, k, n), right_layout)
    packed = sparse.pack(source, mode="magnitude")
    masks = Tensor.from_array(packed.masks.array(), dtype="u8", layout=mask_layout)
    args = [port("a", packed.values), port("masks", masks), port("b", right)]
    if bias:
        shift = rng.integers(-7, 7, size=(m if transpose_out else n,))
        args.append(port("bias", Tensor.from_array(shift, dtype="fp32" if floating else "i32")))
    return b.op("dot_sparse", *args, transpose_b=transpose_b, transpose_out=transpose_out,
                activation=activation, name=name+"result")


def example(**options):
    b = Builder("sparse_product")
    inputs = {}
    result = layer(b, inputs, **options)
    return b.finish(result), inputs


def network():
    b = Builder("ragged_sparse")
    inputs = {}
    results = [
        layer(b, inputs, "i", k=35, m=9, n=17, layout="column", activation="relu"),
        layer(b, inputs, "u", dtype="u8", k=32, m=8, n=16, transpose_out=True,
              right_layout="column", mask_layout="column"),
        layer(b, inputs, "h", dtype="fp16", k=19, m=6, n=11, lhs=(2, 1), rhs=(1, 2),
              transpose_b=True, transpose_out=True),
        layer(b, inputs, "f", dtype="bf16", k=16, m=5, n=3, transpose_b=True, bias=False),
    ]
    return b.finish(*results), inputs


class Packing(unittest.TestCase):
    def test_committed_bits(self):
        for dtype in ("i8", "u8", "fp16", "bf16"):
            for k in range(1, 12):
                x = np.arange(1, 6*k+1).reshape(2, 3, k)
                x[..., 0::4] = 0
                x[..., 2::4] = 0
                source = Tensor.from_array(x, dtype=dtype, layout="column")
                packed = sparse.pack(source, layout="row")
                self.assertEqual(packed.unpack(layout="column"), source)
                self.assertEqual(sparse.select(source, packed.masks, layout="row"), packed)
                self.assertEqual(packed.values.type.shape[-1], k//4*2+min(2, k%4))
                self.assertEqual(sum(packed.describe()["mask_counts"].values()), 6*((k+3)//4))
                g = packed.geometry
                for i in range(g.length):
                    point = (1, 1, i)
                    record = packed.locate(point)
                    self.assertEqual(record["mask"], packed.masks.array()[1, 1, i//4])
                    if record["slot"] is None:
                        self.assertEqual(x[point], 0)
                        self.assertIsNone(record["value_byte"])
                    else:
                        self.assertEqual(g.dense_index(record["slot"], record["mask"]), i)
                        self.assertEqual(packed.values.array()[1, 1, record["slot"]], x[point])

    def test_nan_signed_zero_and_nonfinite(self):
        bits = np.array([[0x8000, 0, 0x7c01, 0], [0x7fff, 0, 0, 0xffc1]], dtype="<u2")
        for fmt in ("fp16", "bf16"):
            src = Tensor(TensorType(bits.shape, fmt), bits.tobytes())
            result = sparse.pack(src)
            np.testing.assert_array_equal(result.masks.array(), [[5], [9]])
            self.assertEqual(result.unpack(), src)
            with self.assertRaisesRegex(ArithmeticFault, "finite"):
                sparse.pack(src, mode="magnitude")
        with self.assertRaisesRegex(ArithmeticFault, "occupied"):
            sparse.pack(Tensor.from_array([[-0., 1., 1., 0.]], dtype="bf16"))

    def test_weighted_and_ties(self):
        src = Tensor.from_array([[-128, 97, 104, 104, -8, 8, 0]], dtype="i8")
        greedy = sparse.pack(src, mode="magnitude")
        np.testing.assert_array_equal(greedy.values.array(), [[-128, 104, -8, 8]])
        weights = Tensor.from_array([1., 10., .1, 2., 3., 1., 1.], dtype="fp32")
        aware = sparse.pack(src, mode="weighted", importance=weights)
        np.testing.assert_array_equal(aware.masks.array(), [[10, 3]])
        np.testing.assert_array_equal(aware.unpack().array(), [[0, 97, 0, 104, -8, 8, 0]])
        for value in (0., -1., np.nan, np.inf):
            with self.assertRaises(InvalidIR):
                sparse.pack(src, mode="weighted", importance=Tensor.splat(weights.type, value))
        for bad in (dict(mode="weighted"), dict(mode="opaque"), dict(importance=weights)):
            with self.assertRaises(InvalidIR):
                sparse.pack(src, **bad)

    def test_every_mask(self):
        for k in (1, 2, 3, 4):
            source = Tensor.from_array([list(range(k))], dtype="u8")
            for mask in range(16):
                tags = Tensor.from_array([[mask]], dtype="u8")
                if mask not in sparse.alternatives(k):
                    with self.assertRaises(ArithmeticFault):
                        sparse.select(source, tags)
                else:
                    selected = sparse.select(source, tags)
                    expected = [[i if (1 << i) & mask else 0 for i in range(k)]]
                    np.testing.assert_array_equal(selected.unpack().array(), expected)

    def test_chunk_boundary_and_bad_tail(self):
        g = sparse.Geometry(TensorType((129, 517), "i8", "column"))
        source = Tensor.splat(g.source, 0)
        packed = sparse.pack(source)
        self.assertEqual(packed.unpack(), source)
        bad = bytearray(packed.masks.data)
        bad[-1] = 5
        with self.assertRaisesRegex(ArithmeticFault, r"128, 129"):
            sparse.Packed(packed.values, Tensor(g.masks, bytes(bad)), g.length)

    def test_reject_malformed_types(self):
        for spec in (TensorType((1, 4), "fp32"), TensorType((4,), "i8")):
            with self.assertRaises(InvalidIR):
                sparse.Geometry(spec)
        g = sparse.Geometry(TensorType((2, 33), "fp16"))
        with self.assertRaisesRegex(InvalidIR, "compressed"):
            sparse.Geometry.checked(g.source, g.masks, 33)
        with self.assertRaisesRegex(InvalidIR, "u8"):
            sparse.Geometry.checked(g.values, g.masks.cast("i8"), 33)
        with self.assertRaises(InvalidIR):
            sparse.compressed_length(False)


class Instruction(unittest.TestCase):
    def test_encodings_and_fpr(self):
        for kind in MatrixType:
            op = sparse.Instruction(kind)
            self.assertEqual(sparse.Instruction.decode(op.word), op)
            self.assertEqual(op.word >> 20 & 31, 1)
            with self.assertRaises(InvalidIR):
                sparse.Instruction.decode(op.word ^ (1 << 20))
            with self.assertRaises(InvalidIR):
                sparse.Instruction.decode(op.word ^ (1 << 7))
            for reg in range(1, 32):
                load = sparse.Load(op, reg)
                self.assertEqual(sparse.Load.decode(load.word), load)
                with self.assertRaises(InvalidIR):
                    sparse.Load.decode(load.word | (1 << 7))
        for role in Role:
            for index in sparse.words(role):
                self.assertEqual(index, sparse.logical(role, sparse.physical(role, index)))
        self.assertEqual(len(sparse.micro_ops()), 16)
        for op in sparse.micro_ops():
            for lane in range(8):
                for word in range(2):
                    a, lo, hi = op.sources(lane, word)
                    self.assertEqual(a % 2, word)
                    self.assertEqual(hi, lo+1)

    def test_selector_bit_inversion(self):
        for kind in MatrixType:
            bits = set()
            for row, i in itertools.product(range(8), range(kind.depth)):
                location = sparse.locate(kind, row, i)
                self.assertEqual(location, sparse.origin(kind, location.lane, location.bit))
                self.assertEqual(location.bank, row//4*2+i//(kind.depth//2))
                self.assertEqual(location.mask_bit, i%4)
                self.assertLess(location.packet_byte, kind.depth)
                bits.add((location.lane, location.bit))
            self.assertEqual(len(bits), 8*kind.depth)
            for lane in range(kind.depth//4, 8):
                self.assertIsNone(sparse.origin(kind, lane, 0))

    def test_gather_filters_and_padding(self):
        for kind in MatrixType:
            size = kind.packing
            bits = kind.input.bits
            numbers = range(1, size*2+1)
            b = sum(v << (i*bits) for i, v in enumerate(numbers))

            def code(r, i):
                return sparse.PATTERNS[(r+i)%6]

            packet = sparse.Packet.pack(kind, code)
            self.assertEqual(sparse.Packet.read(kind, packet.bytes()), packet)
            for row in range(8):
                for pair in range(4):
                    accepted = []
                    for i, value in enumerate(numbers):
                        group = pair*size//2+i//4
                        self.assertEqual(packet.mask(row, group), code(row, group))
                        if code(row, group) & (1 << (i%4)):
                            accepted.append(value)
                    expected = sum(v << (i*bits) for i, v in enumerate(accepted))
                    self.assertEqual(packet.gather(row, pair, b & 0xffffffff, b >> 32), expected)
            with self.assertRaises(ArithmeticFault):
                sparse.Packet(kind, (0,)*8)
            with self.assertRaises(InvalidIR):
                sparse.Packet.read(kind, packet.bytes()[:-1])
            if size == 2:
                with self.assertRaisesRegex(ArithmeticFault, "padding"):
                    sparse.Packet(kind, (*packet.words[:-1], 1))


class Scheduled(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.data = network()
        cls.policy = simt.WarpPolicy(simt.Rectangle(1, 2), slots=2, producers=1, staging="both")
        cls.plan = rv64.lower(cls.graph, rv64.Options(block=24, max_blocks=1, sparse=cls.policy))

    def test_mixed_replay(self):
        self.assertEqual(loads(dumps(self.graph)), self.graph)
        self.assertEqual(rv64.Options.parse(json.loads(json.dumps(self.plan.options.describe()))), self.plan.options)
        expected = reference.evaluate(self.graph, self.data)
        replay = rv64.replay_scheduled(self.plan, self.data)
        self.assertEqual(replay.outputs, expected)
        self.assertTrue(all(c.exact for c in rv64.compare_tfr(self.plan, replay, expected)))
        self.assertEqual(replay.describe()["sparse_elements"], 560)
        self.assertTrue(all(item.sparse for item in replay.matrices))
        self.assertEqual(replay.issued, 36)
        with self.assertRaisesRegex(InvalidIR, "matrix stages"):
            rv64.compare_tfr(self.plan, replace(replay, matrices=replay.matrices[:-1]), expected)
        with self.assertRaisesRegex(InvalidIR, "WMMA"):
            rv64.replay_tfr(self.plan, self.data, replay_limits=ReplayLimits(max_matrix=35))
        with self.assertRaises(InvalidIR):
            rv64.replay_tfr(self.plan, self.data, replay_limits=ReplayLimits(max_outputs=559))

    def test_dense_oracle(self):
        for stage in self.plan.stages:
            p = stage.sparse.problem
            args = [self.data[key] for key in p.operation.inputs]
            dense = sparse.Packed(*args[:2], p.k).unpack()
            dtype = np.int64 if p.kind.input.integral else np.float32
            left, right = dense.array().astype(dtype), args[2].array().astype(dtype)
            result = left @ (right.swapaxes(-1, -2) if p.transpose_b else right)
            if p.transpose_out:
                result = result.swapaxes(-1, -2)
            if p.bias is not None:
                result += args[3].array()
            if p.activation == "relu":
                result = np.maximum(0, result)
            np.testing.assert_array_equal(sparse.execute(p, tuple(args)).array(), result)

    def test_selector_failure(self):
        bad = dict(self.data)
        bad["imasks"] = Tensor.splat(bad["imasks"].type, 0x13)
        with self.assertRaisesRegex(ArithmeticFault, "mask"):
            rv64.replay_tfr(self.plan, bad)
        with self.assertRaisesRegex(ArithmeticFault, "mask"):
            reference.evaluate(self.graph, bad)
        stage = next(s for s in self.plan.stages if s.operation.name == "iresult")
        item = rv64.metrics.DeviceFault(stage.ordinal, "iresult", 16, 16, rv64.Fault.INVALID_PACKING)
        self.assertFalse(item.cooperative_item(self.plan).consumer)
        with self.assertRaisesRegex(InvalidIR, "worker"):
            replace(item, item=0, thread=0).cooperative_item(self.plan)

    def test_structural_omissions(self):
        graph, inputs = example(dtype="fp16", m=1, k=4, n=1, bias=False)
        inputs["a"] = Tensor.from_array([[1, 2]], dtype="fp16")
        inputs["b"] = Tensor.from_array([[4], [7], [np.inf], [np.nan]], dtype="fp16")
        inputs["masks"] = Tensor.splat(inputs["masks"].type, 3)
        plan = rv64.lower(graph, rv64.Options(block=8))
        self.assertEqual(rv64.replay_tfr(plan, inputs).outputs["result"].array().item(), 18.)
        self.assertEqual(reference.evaluate(graph, inputs)["result"].array().item(), 18.)

    def test_owners_and_consumers(self):
        for stage in self.plan.stages:
            program = stage.sparse
            g = program.grid
            owners = set()
            for index in range(g.items):
                task = g.task(index)
                for dest in task.destinations:
                    self.assertEqual(g.owner(dest.coordinates), (task, dest))
                    owners.add(dest.coordinates)
            self.assertEqual(len(owners), stage.operation.type.numel)
            self.assertEqual(g.issued_macs, g.matrix_ops*32*g.kind.depth)
            self.assertIn("wmma_sp", program.text())
            self.assertEqual(program.storage.slots, 2)
            self.assertIn("__syncthreads()", rv64.emit_source(self.plan).decode())

    def test_capture_and_differential(self):
        stage = next(s for s in self.plan.stages if s.operation.name == "iresult")
        operands = rv64.tfr_operands(self.plan, self.data, stage)
        issue = sparse.capture(stage.sparse, operands.outputs, 0, 0, 1)
        self.assertEqual(sparse.Issue.parse(json.loads(json.dumps(issue.describe()))), issue)
        result = issue.run()
        self.assertTrue(sparse.compare(issue, result)["equal"])
        for malformed in (True, "f0", -1, 8):
            with self.assertRaisesRegex(InvalidIR, "register"):
                result.word(malformed, 0)
        forged = result.describe()
        forged["f3"][7] ^= 1
        report = sparse.compare(issue, sparse.Fragment.parse(Role.C, forged))
        self.assertEqual(report["mismatches"], 1)
        detail = report["details"][0]
        self.assertEqual((detail["fpr"], detail["lane"]), (3, 7))
        self.assertEqual(len(detail["steps"]), 2)
        self.assertEqual(detail["steps"][-1]["lane"], 7)
        packed = issue.describe()
        del packed["c"]["f0"]
        with self.assertRaisesRegex(InvalidIR, "FPR"):
            sparse.Issue.parse(packed)

    def test_slots_and_traffic(self):
        for stage in self.plan.stages:
            program = stage.sparse
            g, s, p = program.grid, program.storage, program.problem
            counts = sparse.Counts.measure(program)
            info = sparse.analyze(program)
            self.assertEqual(info.read_bytes+info.write_bytes, program.cost.global_bytes)
            self.assertEqual(sum(item.requests for item in info.local), counts.local_groups*g.tiles)
            for panel in s.panels:
                for word in range(panel.size):
                    line, group = divmod(word, panel.groups)
                    slot = panel.slot(line, group)
                    self.assertEqual(panel.invert(slot), (line, group))
                    loc = s.lookup(s.stride+s.offset(panel)+slot*4)
                    self.assertEqual((loc["slot"], loc["line"], loc["word"]), (1, line, group))
            packed = sparse.Packed(*(self.data[k] for k in p.operation.inputs[:2]), p.k)
            point = p.output(p.batches-1, p.m-1, p.n-1)
            kept = 0
            for k in range(p.k):
                path = sparse.explain(program, packed, point, k)
                self.assertEqual(k//g.kind.depth, path.step)
                self.assertEqual(path.output_byte, p.operation.type.byte_offset(point))
                self.assertEqual(path.selected, bool(path.mask & (1 << (k%4))))
                kept += path.selected
            self.assertEqual(kept, p.geometry.width)

    def test_static_bounds_and_bases(self):
        from aigpu_cc.tile.trace import Range
        from aigpu_cc.rv64.experiment import Design, select, sweep

        g, _ = example(k=16, m=8, n=8, bias=False)
        base = rv64.Options(block=8, sparse=simt.WarpPolicy())
        variants = sweep(base, staging=(simt.Staging.DIRECT, simt.Staging.LEFT, simt.Staging.RIGHT))
        choice = select(Design(g, variants))
        self.assertEqual(len(choice.predictions), 3)
        for variant in variants:
            prog = rv64.lower(g, variant).stages[0].sparse
            sparse.analyze(prog)
            sparse.analyze(prog, local=False)
            addresses = sparse.Addresses.dense(prog)
            with self.assertRaisesRegex(InvalidIR, "aligned"):
                sparse.requests(prog, bases=replace(addresses, a=1))
            with self.assertRaisesRegex(InvalidIR, "limit"):
                sparse.requests(prog, scope=Range(limit=1))
        with self.assertRaises(CapacityError):
            rv64.lower(g, replace(base, max_work=1))
        with self.assertRaises(CapacityError):
            rv64.lower(g, replace(base, sparse=simt.WarpPolicy(shared_limit=0)))
        with self.assertRaises(InvalidIR):
            rv64.lower(g, replace(base, block=16, sparse=simt.WarpPolicy(simt.Rectangle(1, 1))))

    def test_invalid_ir(self):
        b = Builder()
        a = b.input("a", (8, 2), "i8")
        tags = b.input("tags", (8, 1), "u8")
        bias = b.input("bias", (8,), "fp32")
        for k, dtype in ((6, "i8"), (4, "bf16")):
            x = b.input(f"x{k}", (k, 8), dtype)
            with self.assertRaises(InvalidIR):
                b.op("dot_sparse", a, tags, x)
        with self.assertRaises(InvalidIR):
            b.op("dot_sparse", a, tags, a, bias, transpose_b=True)
        wide = b.input("wide", (1, 40000), "u8")
        mask = b.input("mask", (1, 20000), "u8")
        with self.assertRaisesRegex(InvalidIR, "accumulation"):
            b.op("dot_sparse", wide, mask, b.input("long", (80000, 1), "u8"))
