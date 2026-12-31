# SPDX-License-Identifier: Apache-2.0
"""Exercise SDK CompiledGraph interchange with both shipping SDK frontends."""

from pathlib import Path
import tempfile
import unittest

import numpy as np

from aigpu_cc import InvalidIR, Tensor, dumps, loads
from aigpu_cc.frontend import import_sdk, write_checkpoint
from aigpu_cc.program import Options, compile_graph
from aigpu_cc.reference import evaluate
from aigpu_sdk.compiler import (
    CompiledGraph, OpKind, OpNode, TensorSpec, fuse_graph, lower_fx_trace_spec,
    lower_onnx_graph,
)


def one(op, shapes, output_shape, attrs=None, dtype="fp32", output_dtype=None):
    inputs = tuple(f"i{i}" for i in range(len(shapes)))
    tensors = {name: TensorSpec(name, shape, dtype) for name, shape in zip(inputs, shapes)}
    tensors["out"] = TensorSpec("out", output_shape, output_dtype or dtype)
    return CompiledGraph.create(
        name="one", inputs=inputs, outputs=("out",), tensors=tensors,
        nodes=(OpNode("op", op, inputs, ("out",), attrs or {}),),
    )


def execute(sdk, *arrays):
    imported = import_sdk(sdk)
    tensors = {name: Tensor.from_array(value, imported.graph.types[imported.names[name]])
               for name, value in zip(sdk.inputs + sdk.weights, arrays)}
    values = imported.feeds(tensors)
    graph = loads(dumps(imported.graph))
    result = compile_graph(graph, options=Options("reference")).run(values)
    return imported.results(result.outputs)


class SDKImport(unittest.TestCase):
    def test_onnx_spec_gemm_external_names_and_checkpoint(self):
        spec = {
            "name": "examples/Gemm",
            "inputs": [{"name": "1:x", "shape": [2, 3]}],
            "initializers": [{"name": "dense/kernel", "shape": [4, 3]},
                             {"name": "dense_kernel", "shape": [4]}],
            "outputs": ["out/value"],
            "nodes": [
                {"name": "relu", "op_type": "Relu", "inputs": ["_sdk_0"], "outputs": ["out/value"]},
                {"name": "mm", "op_type": "Gemm", "inputs": ["1:x", "dense/kernel", "dense_kernel"],
                 "outputs": ["_sdk_0"], "attributes": {"transB": 1, "alpha": 2.0, "beta": -0.25}},
            ],
        }
        imported = import_sdk(lower_onnx_graph(spec))
        self.assertEqual(imported.graph.name, "examples_Gemm")
        self.assertEqual(imported.names["dense_kernel"], "dense_kernel")
        self.assertNotEqual(imported.names["dense/kernel"], "dense_kernel")
        x = np.arange(6, dtype=np.float32).reshape(2, 3)
        w = np.arange(-7, 5, dtype=np.float32).reshape(4, 3)
        bias = np.arange(4, dtype=np.float32)
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            weights = {"kernel": Tensor.from_array(w), "dense_kernel": Tensor.from_array(bias)}
            path = write_checkpoint(Path(tmp) / "data", weights, max_shard_bytes=48).path
            graph = imported.bind(path, {"dense/kernel": "kernel"})
            with self.assertRaises(InvalidIR):
                imported.bind(path, {"1:x": "kernel"})
        self.assertEqual(len(graph.inputs), 1)
        supplied = imported.feeds({"1:x": Tensor.from_array(x)}, include_weights=False)
        result = imported.results(evaluate(graph, supplied))
        np.testing.assert_array_equal(result["out/value"].array(), np.maximum(2 * x @ w.T - bias / 4, 0))
        with self.assertRaises(InvalidIR):
            imported.feeds({"1:x": Tensor.from_array(x)})
        with self.assertRaises(InvalidIR):
            imported.results({})

    def test_fx_linear_layer_norm(self):
        graph = lower_fx_trace_spec({
            "name": "batch",
            "modules": {
                "norm": {"type": "nn.LayerNorm", "weight_shape": [3], "bias_shape": [3],
                         "dtype": "fp32", "eps": 1e-4},
                "dense": {"type": "nn.Linear", "weight_shape": [4, 3], "bias_shape": [4],
                          "dtype": "fp32"},
            },
            "nodes": [
                {"op": "placeholder", "name": "x", "target": "x", "args": [],
                 "meta": {"shape": [2, 2, 3], "dtype": "fp32"}},
                {"op": "call_module", "name": "h", "target": "norm", "args": ["x"]},
                {"op": "call_module", "name": "y", "target": "dense", "args": ["h"]},
                {"op": "output", "name": "out", "target": "output", "args": ["y"]},
            ],
        })
        x = np.arange(12, dtype=np.float32).reshape(2, 2, 3)
        scale = np.array([1, 3, 5], dtype=np.float32)
        offset = np.array([3, 0, 2], dtype=np.float32)
        w = np.arange(12, dtype=np.float32).reshape(4, 3)
        bias = np.array([7, 1, 8, 2], dtype=np.float32)
        weights = {"norm.weight": scale, "norm.bias": offset, "dense.weight": w, "dense.bias": bias}
        y = execute(graph, x, *(weights[n] for n in graph.weights))["y"].array()
        normalized = (x - x.mean(axis=-1, keepdims=True)) / np.sqrt(x.var(axis=-1, keepdims=True) + 1e-4)
        np.testing.assert_allclose(y, (normalized * scale + offset) @ w.T + bias, atol=1e-5)

    def test_fusions_preserve_rounding_boundaries(self):
        graph = lower_onnx_graph({
            "name": "fused",
            "inputs": [{"name": "x", "shape": [4, 3]}],
            "initializers": [
                {"name": "scale", "shape": [1, 3]},
                {"name": "up", "shape": [3, 3], "dtype": "fp16"},
                {"name": "bias", "shape": [4, 3], "dtype": "fp16"},
            ],
            "outputs": ["out"],
            "nodes": [
                {"name": "rms", "op_type": "RMSNormalization", "inputs": ["x", "scale"],
                 "outputs": ["n"], "attributes": {"epsilon": 1e-6}},
                {"name": "cast", "op_type": "Cast", "inputs": ["n"], "outputs": ["a"],
                 "attributes": {"to": 10}},
                {"name": "act", "op_type": "Silu", "inputs": ["a"], "outputs": ["s"]},
                {"name": "mul", "op_type": "Mul", "inputs": ["s", "a"], "outputs": ["g"]},
                {"name": "proj", "op_type": "MatMul", "inputs": ["g", "up"], "outputs": ["y"]},
                {"name": "add", "op_type": "Add", "inputs": ["y", "bias"], "outputs": ["out"]},
            ],
        })
        fused, report = fuse_graph(graph)
        self.assertEqual(report.total_fusions, 3)
        rng = np.random.default_rng(321)
        args = [rng.standard_normal(graph.tensors[n].shape) for n in graph.inputs + graph.weights]
        self.assertEqual(execute(fused, *args), execute(graph, *args))

    def test_attention_decode_and_cache(self):
        sdk = CompiledGraph.create(
            name="decode",
            inputs=("q", "cache", "new", "v"),
            outputs=("y", "all"),
            tensors={
                "q": TensorSpec("q", (1, 2)), "cache": TensorSpec("cache", (2, 2)),
                "new": TensorSpec("new", (1, 2)), "all": TensorSpec("all", (3, 2)),
                "v": TensorSpec("v", (3, 3)), "y": TensorSpec("y", (1, 3)),
            },
            nodes=(
                OpNode("append", OpKind.KV_CACHE_APPEND, ("cache", "new"), ("all",)),
                OpNode("gqa", OpKind.GQA_DECODE_ATTENTION, ("q", "all", "v"), ("y",), {"scale": 1.0}),
            ),
        )
        key = np.array([[1, 0], [2, 0], [3, 0]], dtype="f4")
        result = execute(sdk, [[1, 0]], key[:2], key[2:], np.eye(3))
        expected = np.exp(key[:, 0])
        np.testing.assert_allclose(result["y"].array()[0], expected / expected.sum(), rtol=2e-6)
        np.testing.assert_array_equal(result["all"].array(), key)

    def test_attention_ranks_and_rope(self):
        for op in ("FLASH_ATTENTION", "ATTENTION"):
            shape = (2, 3, 2)
            x = np.zeros(shape)
            v = np.arange(12).reshape(shape)
            mask = np.zeros((2, 3, 3))
            mask[1, :, 0] = -np.inf
            out = execute(one(op, [shape, shape, shape, mask.shape], shape, {"is_causal": True}),
                          x, x, v, mask)["out"].array()
            np.testing.assert_allclose(out[0], [[0, 1], [1, 2], [2, 3]])
            np.testing.assert_allclose(out[1], [[0, 0], [8, 9], [9, 10]])
        rope = one("ROPE", [(1, 4), (1, 2), (1, 2)], (1, 4), {"interleaved": True})
        out = execute(rope, [[1, 2, 3, 4]], [[0, 0]], [[1, 1]])
        np.testing.assert_array_equal(out["out"].array(), [[-2, 1, -4, 3]])

    def test_packed_swiglu_and_activation(self):
        x = np.arange(8, dtype="f4").reshape(2, 4)
        packed = one("SWIGLU", [x.shape], (2, 2))
        separate = one("SWIGLU", [(2, 2), (2, 2)], (2, 2))
        self.assertEqual(execute(packed, x), execute(separate, x[:, :2], x[:, 2:]))
        output = execute(one("SOFTMAX", [x.shape], x.shape, {"dim": 0}), x)
        np.testing.assert_allclose(output["out"].array().sum(axis=0), np.ones(4))
        output = execute(one("GELU", [x.shape], x.shape), x)
        self.assertEqual(output["out"].array()[0, 0], 0.0)

    def test_target_and_rejections(self):
        sdk = one("MATMUL", [(2, 4), (4, 3)], (2, 3), dtype="i8", output_dtype="fp32")
        imported = import_sdk(sdk)
        program = compile_graph(imported.graph, options=Options("dxa", host_ops=("cast",)))
        self.assertEqual(program.calls, 1)
        self.assertEqual(tuple(s.placement for s in program.steps), ("dxa", "host"))
        for sdk in (
            one("ROPE", [(1, 4)], (1, 4)),
            one("GELU", [(3,)], (3,), {"approximate": "tanh"}),
            one("SOFTMAX", [(2, 2)], (2, 2), {"dim": -1, "axis": 0}),
            one("ATTENTION", [(2, 2)] * 3, (2, 2), {"dropout_p": 0.1}),
            one("ATTENTION", [(2, 2), (3, 2), (3, 2)], (2, 2), {"causal": True}),
            one("CAST", [(2,)], (2,), {"to": 10}),
            one("MATMUL", [(3, 3)] * 2, (3, 3), {"transpose_a": 1}),
            one("RELU", [(1,)], (1,), {"extra": True}),
            one("RELU", [(1,)], (1,), dtype="f8_e4m3"),
        ):
            with self.subTest(sdk=sdk), self.assertRaises(InvalidIR):
                import_sdk(sdk)


if __name__ == "__main__":
    unittest.main()
