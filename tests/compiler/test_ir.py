# SPDX-License-Identifier: Apache-2.0
"""Type inference, SSA, tensor storage and interchange checks."""

import dataclasses
import itertools
from pathlib import Path
import tempfile
import unittest

import numpy as np

from aigpu_cc.ir import (
    ArithmeticFault, Builder, Constant, DType, Graph, Input, InvalidIR, Layout, Node,
    Tensor, TensorType, dumps, fingerprint, format_ir, from_record, infer, load, loads,
    to_record,
)
from aigpu_cc.ir.types import MAX_DIM


class TensorTest(unittest.TestCase):
    def test_layout_address_matches_data(self):
        for shape in ((), (1,), (3, 4), (2, 3, 5), (2, 3, 1, 7)):
            for layout in Layout:
                if len(shape) < 2 and layout == Layout.COLUMN:
                    continue
                values = np.arange(np.prod(shape), dtype=np.int32).reshape(shape)
                spec = TensorType(shape, "i32", layout)
                tensor = Tensor.from_array(values, spec)
                for index in itertools.product(*(range(d) for d in shape)):
                    start = spec.byte_offset(index)
                    self.assertEqual(int.from_bytes(tensor.data[start:start + 4], "little"), values[index])
                np.testing.assert_array_equal(values, tensor.array())
                self.assertEqual(len(tensor.digest()), 64)
                self.assertFalse(tensor.array().flags.writeable)

    def test_bfloat_rounding_bits(self):
        bits = np.array([
            0x3F80_7FFF, 0x3F80_8000, 0x3F80_8001, 0x3F81_8000,
            0xBF81_8000, 0x0000_8000, 0x0001_8000, 0x7F7F_FFFF,
            0x8000_0000, 0xFF80_0000, 0x7F80_0001, 0xFFFF_FFFF,
        ], dtype="<u4")
        expected = np.array([
            0x3F80, 0x3F80, 0x3F81, 0x3F82, 0xBF82, 0, 2, 0x7F80,
            0x8000, 0xFF80, 0x7FC0, 0xFFFF,
        ], dtype="<u2")
        tensor = Tensor.from_array(bits.view("<f4"), dtype="bf16")
        self.assertEqual(tensor.data, expected.tobytes())
        np.testing.assert_array_equal(tensor.array().view("<u4"), expected.astype("<u4") << 16)
        self.assertFalse(tensor.array().flags.writeable)

    def test_native_dtype(self):
        for name, dtype in (("?", "bool"), ("i1", "i8"), ("u1", "u8"), (">i4", "i32"),
                            ("f2", "fp16"), (">f4", "fp32")):
            with self.subTest(dtype=dtype):
                array = np.array([[1, 0]], dtype=name)
                tensor = Tensor.from_array(array)
                self.assertEqual(tensor.type, TensorType((1, 2), dtype))
                np.testing.assert_array_equal(tensor.array(), array)
        with self.assertRaises(InvalidIR):
            Tensor.from_array(np.zeros(4, dtype=np.uint16))
        with self.assertRaises(InvalidIR):
            Tensor.from_array(np.array([1.0]), dtype="i8")
        with self.assertRaises(InvalidIR):
            Tensor.from_array([1], dtype="bool")
        with self.assertRaises(ArithmeticFault):
            Tensor.from_array([128], dtype="i8")
        with self.assertRaises(ArithmeticFault):
            Tensor.from_array([-1], dtype="u8")

    def test_bad_types_and_addresses(self):
        for shape in ((True,), (0,), (2.0,), (-1,), (MAX_DIM + 1,), (MAX_DIM, MAX_DIM), (2,) * 9):
            with self.subTest(shape=shape), self.assertRaises(InvalidIR):
                TensorType(shape, "fp32")
        spec = TensorType((3, 1), "i8")
        self.assertEqual(spec.broadcast_strides((2, 3, 4)), (0, 1, 0))
        for index in ((-1, 0), (0, 1), (0, 0, 0), (3, 0), (True, 0)):
            with self.assertRaises(InvalidIR):
                spec.byte_offset(index)
        with self.assertRaises(InvalidIR):
            TensorType((4,), "i8", "column")
        with self.assertRaises(InvalidIR):
            spec.broadcast_strides((2, 3))
        with self.assertRaises(InvalidIR):
            Tensor(spec, bytearray(3))
        with self.assertRaises(InvalidIR):
            Tensor(spec, b"12")
        with self.assertRaises(InvalidIR):
            Tensor(TensorType((), "bool"), b"\x02")


def sample():
    b = Builder("example")
    b.input("a", (4, 5), "i8")
    b.input("unused", (1,))
    b.input("b", (3, 5), "i8", "column")
    b.constant("c", Tensor.from_array([1, 2, 3], dtype="i32"))
    first = b.op("matmul", "a", "b", "c", transpose_b=True, name="first")
    second = b.op("add", first, first)
    final = b.op("requantize", second, shift=3)
    return b.finish(second, final)


class GraphTest(unittest.TestCase):
    def test_slicing_and_specialization(self):
        graph = sample()
        self.assertEqual(graph.types["first"], TensorType((4, 3), "i32"))
        self.assertEqual(graph.uses["first"], (graph.outputs[0], graph.outputs[0]))
        live = graph.slice(("first",))
        self.assertEqual({i.name for i in live.inputs}, {"a", "b"})
        self.assertEqual(len(live.nodes), 1)
        self.assertEqual(live.reachable(), {"a", "b", "c", "first"})
        self.assertEqual(graph.slice(("a",), keep_inputs=True).inputs, graph.inputs)
        weight = Tensor.splat(live.types["b"], 1)
        bound = live.specialize({"b": weight})
        self.assertEqual(bound.inputs, graph.inputs[:1])
        self.assertEqual(bound.constants[-1].value, weight)
        self.assertEqual(bound.bindings({"a": Tensor.splat(bound.types["a"], 2)})["b"], weight)
        with self.assertRaises(InvalidIR):
            bound.bindings({})
        with self.assertRaises(InvalidIR):
            bound.specialize({"b": weight})
        with self.assertRaises(InvalidIR):
            bound.specialize({"a": weight})
        with self.assertRaises(InvalidIR):
            graph.slice(("unknown",))

    def test_invariant_checks(self):
        spec = TensorType((3,), "fp32")
        x = Input("x", spec)
        y = Node("y", "relu", ("x",), spec)
        t = Tensor.splat(spec, 2)
        for args in (
            ((x, x), (), (), ("x",)),
            ((x,), (Constant("x", t),), (), ("x",)),
            ((x,), (), (y, y), ("y",)),
            ((x,), (), (dataclasses.replace(y, inputs=("y",)),), ("y",)),
            ((x,), (), (dataclasses.replace(y, type=spec.cast("i32")),), ("y",)),
            ((x,), (), (), ("x", "x")),
            ((x,), (), (), ("z",)),
            ((x,), (), (), ()),
        ):
            with self.subTest(args=args), self.assertRaises(InvalidIR):
                Graph("bad", *args)

    def test_rejected_builder_operation_is_atomic(self):
        b = Builder()
        b.input("x", (1,))
        with self.assertRaises(InvalidIR):
            b.op("mul", "x", "missing", name="y")
        with self.assertRaises(InvalidIR):
            b.op("add", "x", "x", name="x")
        self.assertEqual(b.op("mul", "x", "x", name="y"), "y")
        self.assertEqual(len(b.finish("y").nodes), 1)

    def test_immutable_records(self):
        axes = [1, 0]
        b = Builder()
        b.input("x", (2, 3))
        y = b.op("transpose", "x", axes=axes)
        graph = b.finish(y)
        axes[0] = 0
        graph.nodes[0].options["axes"] = (0, 1)
        self.assertEqual(graph.nodes[0].options["axes"], (1, 0))
        with self.assertRaises(TypeError):
            graph.types["x"] = TensorType((), "bool")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            graph.inputs[0].name = "bad"

    def test_serde_and_canonical_attributes(self):
        graph = sample()
        for pretty in (True, False):
            data = dumps(graph, pretty=pretty)
            new = loads(data)
            self.assertEqual(new, graph)
            self.assertEqual(fingerprint(new), fingerprint(graph))
            self.assertEqual(dumps(new, pretty=pretty), data)
            with tempfile.TemporaryDirectory(dir=".") as directory:
                path = Path(directory) / "graph.json"
                path.write_bytes(data)
                self.assertEqual(load(path), graph)
        record = to_record(graph)
        del record["nodes"][0]["attrs"]["transpose_a"]
        self.assertEqual(from_record(record), graph)
        self.assertIn('matmul(%a, %b, %c)', format_ir(graph))
        self.assertNotIn("AQAAAAIAAAADAAAA", format_ir(graph))

    def test_bad_documents(self):
        for data in (b"\xff", b'{"k":1,"k":2}', b'{"k":NaN}', b"[1,]", b"null", b"["*2000):
            with self.assertRaises(InvalidIR):
                loads(data)
        for mutate in (
            lambda r: r.update(format="old"),
            lambda r: r.update(debug=True),
            lambda r: r["inputs"][0]["type"].update(shape=[4, 1]),
            lambda r: r["constants"][0].update(data="////////////////!"),
            lambda r: r["constants"][0].update(data="!!!!!!!!!!!!!!!!!"),
            lambda r: r["nodes"][0].update(extra=True),
            lambda r: r["nodes"][0]["attrs"].update(transpose_b=1),
            lambda r: r["nodes"][0]["attrs"].update(unknown=True),
            lambda r: r["nodes"][0]["attrs"].update(transpose_a=float("nan")),
            lambda r: r["nodes"][0]["type"].update(dtype="i8"),
            lambda r: r["nodes"][0].update(op="unknown"),
            lambda r: r["nodes"].reverse(),
            lambda r: r.update(outputs=["../bad"]),
        ):
            record = to_record(sample())
            mutate(record)
            with self.assertRaises(InvalidIR):
                from_record(record)


class InferenceTest(unittest.TestCase):
    def test_matrix_dimensions(self):
        a = TensorType((3, 1, 4, 7), "bf16")
        b = TensorType((1, 5, 2, 7), "bf16")
        spec, options = infer("matmul", (a, b), {"transpose_b": True})
        self.assertEqual(spec, TensorType((3, 5, 4, 2), "fp32"))
        self.assertEqual(infer("matmul", (a, b), options), (spec, options))

    def test_rejected_signatures(self):
        f = TensorType((2, 3), "fp32")
        i = f.cast("i32")
        h = f.cast("i8")
        b = f.cast("bool")
        limits = (TensorType((1, 131072), "i8"), TensorType((131072, 1), "i8"))
        for kind, args, attrs in (
            ("relu", (), {}),
            ("log", (i,), {}),
            ("add", (f, i), {}),
            ("div", (i, i), {}),
            ("floor_div", (f, f), {}),
            ("where", (i, f, f), {}),
            ("where", (b, f, i), {}),
            ("clamp", (h,), {"minimum": 0, "maximum": 255}),
            ("cast", (f,), {"dtype": "fp16", "saturate": True}),
            ("logical_xor", (i, i), {}),
            ("matmul", (f, f), {}),
            ("matmul", (i, i), {"transpose_b": True}),
            ("matmul", limits, {}),
            ("matmul", (h, h, h), {"transpose_b": True}),
            ("matmul", (h, h), {"transpose_b": True, "activation": "gelu"}),
            ("broadcast", (f,), {"shape": (3, 2)}),
            ("reshape", (f,), {"shape": (4, -1)}),
            ("reshape", (f,), {"shape": (-1, -1)}),
            ("transpose", (f,), {"axes": (0, -2)}),
            ("slice", (f,), {"starts": (0, 2), "ends": (2, 2)}),
            ("squeeze", (f,), {"axes": (-1,)}),
            ("gather", (f, f), {}),
            ("sum", (f,), {"axes": (1, -1)}),
            ("variance", (f,), {"correction": 6}),
            ("topk_indices", (f,), {"k": 4}),
            ("any", (i,), {}),
            ("softmax", (i,), {}),
            ("rms_norm", (f,), {"epsilon": 0.0}),
            ("layer_norm", (f, f), {}),
            ("rope", (f, f, f), {}),
            ("attention", (f, f, f), {}),
            ("attention", (TensorType((1, 2, 3, 4), "fp32"),) * 3, {"scale": True}),
            ("conv2d", (f, f), {}),
            ("max_pool2d", (f,), {"kernel": (2, 2)}),
            ("quantize", (h, f), {}),
            ("requantize", (i,), {"shift": 63}),
            ("dequantize", (h, i), {}),
            ("arange", (), {"stop": 0}),
            ("arange", (), {"stop": 1, "step": 0}),
            ("fill", (), {"shape": (4,), "dtype": "i8", "value": -129}),
        ):
            with self.subTest(kind=kind, attrs=attrs), self.assertRaises(InvalidIR):
                infer(kind, args, attrs)


if __name__ == "__main__":
    unittest.main()
