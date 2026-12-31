# SPDX-License-Identifier: Apache-2.0
"""Transpose calibrated output tiles into contiguous checkpoint components on disk."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from math import gcd

import numpy as np

from aigpu_sdk.extent import FileTensor

from ..errors import InvalidModel, check, state
from .encode import Error, fit_rows
from .fragments import Fragments


@dataclass(frozen=True, slots=True)
class FitReport:
    name: str
    tiles: int
    calibrated: bool
    decoded_sha256: str
    error: Error

    def describe(self):
        return {"name": self.name, "tiles": self.tiles, "calibrated": self.calibrated,
                "decoded_sha256": self.decoded_sha256, "error": self.error.describe()}


def fit_projection(source, choice, recipe, energy, *, consume=None):
    """Measure one projection, optionally streaming fitted tiles into a writer."""
    spec = source.inventory[choice.name]
    layout = recipe.projection(*spec.shape, prefix=spec.name.removesuffix("weight"))
    error = Error.zero()
    digest = hashlib.sha256()
    count = 0
    for start in range(0, spec.shape[0], choice.tile_rows):
        end = min(spec.shape[0], start + choice.tile_rows)
        _, tile = next(source.tiles(spec.name, start, end))
        fitted = fit_rows(tile, recipe, layout, energy)
        error += fitted.error
        digest.update(fitted.decode().astype("<f4", copy=False).tobytes())
        if consume is not None:
            consume(start, fitted)
        count += 1
    state(error.elements == spec.elements, "fit did not cover all logical weights")
    return FitReport(spec.name, count, energy is not None, digest.hexdigest(), error)


def rejected(report, policy):
    if policy.max_error is not None and report.error.maximum > policy.max_error:
        return f"{report.name} exceeds maximum absolute error"
    if policy.max_rms is not None and report.error.rms > policy.max_rms:
        return f"{report.name} exceeds RMS error limit"
    return None


def _write(stream, offset, data):
    stream.seek(offset)
    if stream.write(data) != len(data):
        raise OSError("short checkpoint spool write")


class Writer:
    """Fill a private file in output-major sweeps without mapping it into memory."""

    def __init__(self, stream, layout):
        self.stream = stream
        self.layout = layout
        self.objects = {item.name: item for item in layout.components}
        self.positions = dict.fromkeys(self.objects, 0)
        self.retained = {}
        stream.truncate(layout.output_bytes)

    def transfer(self, source, name):
        """Retain exact bytes, including BF16 and duplicated embedding tensors."""
        part = self.objects[name]
        state(self.positions[name] == 0, "duplicate dense component")
        digest = hashlib.sha256()
        for data in source.encoded_chunks(name):
            position = self.positions[name]
            state(position + len(data) <= part.size, "copied component exceeds planned size")
            _write(self.stream, part.offset + position, data)
            digest.update(data)
            self.positions[name] += len(data)
        state(self.positions[name] == part.size, "incomplete dense component")
        self.retained[name] = digest.hexdigest()

    def _indices(self, part, start, data):
        encoded = data.tobytes()
        state(len(encoded) == part.size, "unexpected group map length")
        if start == 0:
            _write(self.stream, part.offset, encoded)
            self.positions[part.name] = part.size
        else:
            self.stream.seek(part.offset)
            state(self.stream.read(part.size) == encoded, "group order changed between output tiles")

    def _columns(self, part, data):
        rows, columns = part.shape
        item = data.dtype.itemsize
        before = self.positions[part.name]
        width = data.shape[1]
        state(rows == data.shape[0] and before + width <= columns and
              part.size == rows * columns * item, "unexpected physical tile dimensions")
        if width == columns:
            _write(self.stream, part.offset, memoryview(data).cast("B"))
        else:
            for row in range(rows):
                offset = part.offset + (row * columns + before) * item
                _write(self.stream, offset, memoryview(data[row]).cast("B"))
        self.positions[part.name] += width

    def _append(self, start, name, data):
        part = self.objects[name]
        types = {"I32": "<i4", "F16": "<f2", "F32": "<f4"}
        state(data.dtype == np.dtype(types[part.dtype]) and data.flags.c_contiguous,
              "unexpected physical tile dtype or layout")
        if name.endswith(".g_idx"):
            self._indices(part, start, data)
        else:
            self._columns(part, data)

    def fit(self, source, choice, energy):
        spec = source.inventory[choice.name]
        name = spec.name
        prefix = name.removesuffix("weight")
        recipe = self.layout.recipe
        plan = recipe.projection(*spec.shape, prefix=prefix)
        block = 32 // gcd(32, recipe.bits)
        partial = choice.tile_rows < min(block, plan.outputs)
        fragments = Fragments(plan) if partial else None

        def receive(start, fitted):
            parts = fragments.push(start, fitted) if partial else fitted.physical(prefix).items()
            for key, data in parts:
                self._append(start, key, data)

        report = fit_projection(source, choice, recipe, energy, consume=receive)
        if partial:
            for key, data in fragments.finish():
                self._append(plan.outputs, key, data)
        reason = rejected(report, self.layout.options)
        if reason:
            raise InvalidModel(reason)
        return report

    def finish(self):
        packed = {item.name.removesuffix("weight") for item in self.layout.selected}
        for part in self.objects.values():
            count = part.size
            prefix, _, field = part.name.rpartition(".")
            if prefix + "." in packed and field in ("qweight", "qzeros", "scales"):
                count = part.shape[1]
            state(self.positions[part.name] == count, f"incomplete checkpoint component {part.name}")
        self.stream.flush()


def spool(source, layout, energies, path):
    choices = {item.name: item for item in layout.selected}
    reports = []
    with path.open("x+b") as stream:
        writer = Writer(stream, layout)
        for name in source.encoded_names:
            if name in choices:
                reports.append(writer.fit(source, choices[name], energies.get(name)))
            else:
                writer.transfer(source, name)
        writer.finish()
    extents = {part.name: FileTensor(path, part.dtype, part.shape, offset=part.offset,
                                     expected_sha256=writer.retained.get(part.name))
               for part in layout.components}
    return extents, tuple(reports)
