# SPDX-License-Identifier: Apache-2.0
"""Small dense Jacobian and curvature matrices with independently selectable row/column assembly."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..ir import DType, InvalidIR, Tensor, TensorType
from ..ir.types import integer
from .diagnostics import Budget, _budget, _real
from .linear import LinearMap
from .reverse import Pullback, _checked


@dataclass(frozen=True, slots=True)
class Frame:
    """Concatenation of named logical values in row-major coordinate order."""

    specs: Mapping[str, TensorType]

    def __post_init__(self):
        if not isinstance(self.specs, Mapping) or not self.specs:
            raise InvalidIR("a coordinate frame requires one or more named tensors")
        specs = dict(self.specs)
        for k, v in specs.items():
            if type(k) is not str or type(v) is not TensorType or v.dtype is not DType.FP32:
                raise InvalidIR("coordinate frames require named FP32 tensors")
        object.__setattr__(self, "specs", MappingProxyType(specs))

    @property
    def length(self):
        return sum(t.numel for t in self.specs.values())

    def slices(self):
        begin = 0
        for name, spec in self.specs.items():
            yield name, slice(begin, begin+spec.numel)
            begin += spec.numel

    def interval(self, name):
        for key, interval in self.slices():
            if key == name:
                return interval
        raise InvalidIR(f"no such coordinate block {name!r}")

    def describe(self):
        return [{"name": name, "shape": self.specs[name].shape, "layout": self.specs[name].layout.value,
                 "begin": interval.start, "end": interval.stop}
                for name, interval in self.slices()]

    def coordinate(self, index):
        integer(index, "coordinate index", 0, self.length-1)
        for name, interval in self.slices():
            if index < interval.stop:
                shape = self.specs[name].shape
                relative = index-interval.start
                return name, tuple(int(i) for i in np.unravel_index(relative, shape))
        raise InvalidIR("incomplete coordinate frame")

    def flatten(self, values):
        prepared = _checked(values, self.specs, "coordinate")
        result = np.empty(self.length, dtype=np.float32)
        for name, interval in self.slices():
            result[interval] = _real(prepared[name], name).reshape(-1)
        return result

    def inflate(self, vector):
        array = np.asarray(vector)
        if (array.shape != (self.length,) or array.dtype.kind not in "fiu"
                or not np.isfinite(array).all() or np.any(abs(array.astype(np.float64)) > np.finfo(np.float32).max)):
            raise InvalidIR("expected a finite vector matching the coordinate count")
        return {key: Tensor.from_array(array[sl].reshape(self.specs[key].shape), self.specs[key])
                for key, sl in self.slices()}

    def basis(self):
        """Enumerate basis vectors using the same zero tensors on unaffected ports."""
        zero = {key: Tensor.splat(type_, 0.) for key, type_ in self.specs.items()}
        for key, spec in self.specs.items():
            vector = np.zeros(spec.shape, np.float32)
            for i in range(spec.numel):
                vector.flat[i] = 1.
                yield {**zero, key: Tensor.from_array(vector, spec)}
                vector.flat[i] = 0.


@dataclass(frozen=True, slots=True)
class Matrix:
    rows: Frame
    columns: Frame
    values: Tensor
    strategy: str
    evaluations: int
    work: int

    def __post_init__(self):
        if type(self.rows) is not Frame or type(self.columns) is not Frame:
            raise InvalidIR("expected two coordinate frames")
        expected = TensorType((self.rows.length, self.columns.length), DType.FP32)
        if type(self.values) is not Tensor or self.values.type != expected:
            raise InvalidIR("matrix does not match the coordinate frames")
        if type(self.strategy) is not str or self.strategy not in ("rows", "columns", "curvature"):
            raise InvalidIR("bad derivative matrix strategy")
        if self.strategy == "curvature" and tuple(self.rows.specs.items()) != tuple(self.columns.specs.items()):
            raise InvalidIR("a curvature matrix requires identical frames")
        count = self.rows.length if self.strategy == "rows" else self.columns.length
        integer(self.evaluations, "matrix evaluations", count, count)
        integer(self.work, "matrix work", 0, (1 << 63)-1)

    def block(self, row, column):
        """View d output[row] / d input[column] in the operands' original axis order."""
        i, j = self.rows.interval(row), self.columns.interval(column)
        shape = self.rows.specs[row].shape+self.columns.specs[column].shape
        return self.values.array()[i, j].reshape(shape)

    def multiply(self, vector, *, transpose=False):
        """Dense host diagnostic with FP64 dot products and a final FP32 cast."""
        if type(transpose) is not bool:
            raise InvalidIR("expected a boolean transpose flag")
        left, right = (self.columns, self.rows) if transpose else (self.rows, self.columns)
        a = self.values.array().astype(np.float64)
        product = (a.T if transpose else a) @ right.flatten(vector)
        return left.inflate(product)

    def describe(self):
        array = self.values.array().astype(np.float64)
        if not np.isfinite(array).all():
            raise InvalidIR("nonfinite derivative matrix")
        result = {
            "shape": self.values.type.shape, "sha256": self.values.digest(),
            "rows": self.rows.describe(), "columns": self.columns.describe(),
            "strategy": self.strategy, "evaluations": self.evaluations, "work": self.work,
            "nonzero": int(np.count_nonzero(array)),
            "frobenius_norm": float(np.linalg.norm(array)),
            "max_absolute": float(np.max(np.abs(array))),
        }
        if self.strategy == "curvature":
            result["trace"] = float(np.trace(array))
            result["antisymmetric_max"] = float(np.abs(array-array.T).max())
        return result


def jacobian(program: Pullback, inputs, *, strategy="auto", budget=Budget()):
    """Assemble a small derivative matrix. Never allocate it before checking the full cost."""
    size = _budget(program, budget)
    if program.request.seed != "inputs":
        raise InvalidIR("a Jacobian requires a dynamic vector pullback")
    if type(strategy) is not str or strategy not in ("auto", "rows", "columns"):
        raise InvalidIR("Jacobian strategy must be auto, rows or columns")
    rows = Frame(program.seed_types)
    columns = Frame(program.gradient_types)
    if strategy == "auto":
        strategy = "rows" if rows.length <= columns.length else "columns"
    elements = size+rows.length*columns.length
    if strategy == "rows":
        work = budget.admit(elements, (rows.length, program.graph))
        matrix = np.empty((rows.length, columns.length), np.float32)
        for i, seed in enumerate(rows.basis()):
            v = program.run(inputs, seed, limits=budget.limits)
            matrix[i] = columns.flatten(v.gradients)
        return Matrix(rows, columns, Tensor.from_array(matrix), strategy, rows.length, work)
    direct = LinearMap(program)
    work = budget.admit(elements, (columns.length, direct.graph))
    matrix = np.empty((rows.length, columns.length), np.float32)
    for j, direction in enumerate(columns.basis()):
        tangent = direct.run(inputs, direction, limits=budget.limits)
        matrix[:, j] = rows.flatten(tangent.products)
    return Matrix(rows, columns, Tensor.from_array(matrix), strategy, columns.length, work)


def hessian(program: Pullback, inputs, *, budget=Budget()):
    """Assemble the derivative of the scalar gradient without symmetrizing away errors."""
    size = _budget(program, budget)
    if program.request.seed != "scalar":
        raise InvalidIR("curvature requires a scalar gradient")
    frame = Frame(program.gradient_types)
    direct = LinearMap(program)
    elements = size+frame.length*frame.length
    work = budget.admit(elements, (frame.length, direct.graph))
    matrix = np.empty((frame.length, frame.length), np.float32)
    for i, direction in enumerate(frame.basis()):
        response = direct.run(inputs, direction, limits=budget.limits)
        # The reverse-over-reverse transform supplies H^T e_i.
        matrix[i] = frame.flatten(response.products)
    return Matrix(frame, frame, Tensor.from_array(matrix), "curvature", frame.length, work)
