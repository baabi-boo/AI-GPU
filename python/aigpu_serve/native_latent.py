# SPDX-License-Identifier: Apache-2.0
"""Synchronous compressed MLA over the shared aigpu_flash session."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math

import numpy as np

from .errors import InvalidModel, ResourceLimit, array, check, integer, state
from .native_attention import (NativeAttention, NativeCost, NativePlan, Staging,
                               _F32, _U32)


class _MlaShape(ct.Structure):
    _fields_ = [
        ("queries", ct.c_uint32), ("keys", ct.c_uint32),
        ("heads", ct.c_uint32), ("kv_heads", ct.c_uint32),
        ("content", ct.c_uint32), ("rotary", ct.c_uint32),
        ("values", ct.c_uint32), ("rank", ct.c_uint32),
        ("window", ct.c_uint32), ("page_size", ct.c_uint32),
        ("page_count", ct.c_uint32), ("first_offset", ct.c_uint32),
        ("partitions", ct.c_uint32), ("scale", ct.c_float), ("cap", ct.c_float),
    ]


class _MlaSizes(ct.Structure):
    _fields_ = [
        ("q_elements", ct.c_uint64), ("latent_elements", ct.c_uint64),
        ("pe_elements", ct.c_uint64), ("projection_elements", ct.c_uint64),
        ("y_elements", ct.c_uint64), ("page_ids", ct.c_uint64),
        ("arena_bytes", ct.c_uint64), ("metadata_bytes", ct.c_uint64),
        ("workspace_bytes", ct.c_uint64), ("device_bytes", ct.c_uint64),
    ]


@dataclass(frozen=True, slots=True)
class LatentPlan:
    """One sequence. The physical page shape is independent of the number of heads."""

    storage: NativePlan
    content: int
    values: int
    groups: int

    def __post_init__(self):
        check(isinstance(self.storage, NativePlan) and self.storage.kv_heads == 1,
              "expected shared latent pages")
        for name in ("content", "values", "groups"):
            object.__setattr__(self, name, integer(getattr(self, name), name, 1, 65536))
        check(self.storage.heads % self.groups == 0, "invalid latent projection groups")
        check(self.storage.values + self.content <= (1 << 32) - 1, "query width overflow")
        check(self.storage.width + self.storage.values <= (1 << 32) - 1, "absorbed width overflow")
        check(self.groups * (self.content + self.values) <= (1 << 32) - 1, "projection row overflow")

    @property
    def query_shape(self):
        return self.storage.queries, self.storage.heads, self.content + self.storage.values

    @property
    def output_shape(self):
        return self.storage.queries, self.storage.heads, self.values

    @property
    def projection_shape(self):
        return self.groups, self.content + self.values, self.storage.width

    @property
    def elements(self):
        shapes = (self.query_shape, self.storage.key_shape, self.storage.value_shape,
                  self.projection_shape, self.output_shape)
        return tuple(map(math.prod, shapes))

    @property
    def transfer_bytes(self):
        return 4 * (sum(self.elements) + self.storage.page_count)

    def abi(self):
        p = self.storage
        return _MlaShape(p.queries, p.keys, p.heads, self.groups, self.content, p.values,
                         self.values, p.width, p.window, p.page_size, p.page_count,
                         p.first_offset, p.partitions, p.scale, p.cap)

    @classmethod
    def build(cls, projection, view, queries, policy, partitions):
        pages = NativePlan.build(view, queries, projection.heads, policy, partitions)
        spec = projection.spec
        state(pages.width == spec.kv_rank and pages.values == spec.rotary_width,
              "staged cache does not match latent weights")
        return cls(pages, spec.content_width, spec.value_width, projection.heads)


@dataclass(frozen=True, slots=True)
class LatentDeviceCost(NativeCost):
    projection_bytes: int
    latent_bytes: int
    position_bytes: int


class NativeLatentAttention(NativeAttention):
    """The loaded library and module must implement both flash and MLA entry points."""

    def _bind(self):
        library = super()._bind()
        try:
            requirements = library.aigpu_mla_requirements
            requirements.argtypes = [ct.POINTER(_MlaShape), ct.POINTER(_MlaSizes)]
            requirements.restype = ct.c_int32
            run = library.aigpu_mla_run
            run.argtypes = [ct.c_void_p, ct.POINTER(_MlaShape), _F32, _F32, _F32, _F32, _U32, _F32]
            run.restype = ct.c_int32
        except AttributeError as exc:
            raise InvalidModel("native library does not include compressed MLA") from exc
        return library

    def latent_requirements(self, plan):
        self._ensure()
        check(isinstance(plan, LatentPlan), "expected a latent attention plan")
        raw = plan.abi()
        sizes = _MlaSizes()
        self._check(self._lib.aigpu_mla_requirements(ct.byref(raw), ct.byref(sizes)))
        lengths = (sizes.q_elements, sizes.latent_elements, sizes.pe_elements,
                   sizes.projection_elements, sizes.y_elements)
        state(lengths == plan.elements and sizes.page_ids == plan.storage.page_count,
              "native latent buffer size disagreement")
        check(sizes.device_bytes <= self.device_bytes, "latent device budget exceeded", ResourceLimit)
        p = plan.storage
        return LatentDeviceCost(p.queries, p.keys, p.page_count, p.partitions, plan.transfer_bytes,
                                sizes.device_bytes, sizes.workspace_bytes, sizes.projection_elements * 4,
                                sizes.latent_elements * 4, sizes.pe_elements * 4)

    def _launch(self, plan, view, query, matrix, layer):
        shape = plan.abi()
        staging = Staging.gather(view, layer, plan.storage)
        q = np.require(query, dtype=np.float32, requirements=("C", "A"))
        array(q, plan.query_shape, "compressed MLA query", exact_dtype=np.float32)
        state(matrix.shape == plan.projection_shape, "latent weight shape mismatch")
        output = np.empty(plan.output_shape, dtype=np.float32)
        code = self._lib.aigpu_mla_run(self._handle, ct.byref(shape), q.ctypes.data_as(_F32),
                                       staging.keys.ctypes.data_as(_F32), staging.values.ctypes.data_as(_F32),
                                       matrix.ctypes.data_as(_F32), staging.pages.ctypes.data_as(_U32),
                                       output.ctypes.data_as(_F32))
        self._check(code)
        self.calls += 1
        self.transferred += plan.transfer_bytes
        return array(output, plan.output_shape, "compressed MLA output", exact_dtype=np.float32)

    def apply_latent(self, query, batch, projection, policy):
        self._ensure()
        policy = projection.validate(query, batch, policy)
        out_shape = batch.count, projection.heads, projection.spec.value_width
        required = 4 * math.prod(out_shape)
        check(required <= projection.weights.storage.output_bytes,
              "latent result exceeds output limit", ResourceLimit)
        plans = {}
        costs = {}
        for span in batch.spans:
            name = span.work.name
            view = batch.kv.view(name)
            view.table(projection.layer)
            plan = LatentPlan.build(projection, view, len(span.work.ids), policy, self.partitions)
            check(plan.transfer_bytes + required <= self.host_bytes,
                  "latent host budget exceeded", ResourceLimit)
            costs[name] = self.latent_requirements(plan)
            plans[name] = plan
        matrix = projection.matrix(byte_limit=self.host_bytes)
        state(matrix.dtype == np.float32 and matrix.flags.c_contiguous and matrix.flags.aligned,
              "invalid latent weight storage")
        output = np.empty(out_shape, dtype=np.float32)
        for span in batch.spans:
            name = span.work.name
            view = batch.kv.view(name)
            output[span.token_slice] = self._launch(plans[name], view, query[span.token_slice],
                                                    matrix, projection.layer)
            self.peak_device = max(self.peak_device, costs[name].device_bytes)
        return output, costs
