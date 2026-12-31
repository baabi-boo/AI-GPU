# SPDX-License-Identifier: Apache-2.0
"""Structured inference with live, explicitly lifted torch.export parameters."""

from __future__ import annotations

from dataclasses import dataclass
import threading
from types import MappingProxyType

import torch
from torch.export.graph_signature import ConstantArgument, InputKind, OutputKind, TensorArgument
from torch.utils import _pytree as tree

from .types import Fixed, Port, need


@dataclass(frozen=True, slots=True)
class Binding:
    name: str
    position: int | None
    key: str | None
    signature: Port | Fixed

    def read(self, inputs, lifted):
        if self.position is not None:
            value = inputs[self.position]
        else:
            value = lifted[self.key]
        self.signature.check(value)
        return value


def _lift(ep, spec):
    key = spec.target
    need(type(key) is str, "lifted tensor has no name")
    if spec.kind == InputKind.CONSTANT_TENSOR or spec.kind == InputKind.BUFFER and not spec.persistent:
        source = ep.constants
    else:
        need(spec.kind in (InputKind.PARAMETER, InputKind.BUFFER), "unknown lifted input kind")
        source = ep.state_dict
    need(key in source, f"missing export value {key}")
    return source[key]


def _bind(ep):
    nodes = [v for v in ep.graph.nodes if v.op == "placeholder"]
    signature = ep.graph_signature
    need(len(nodes) == len(signature.input_specs), "inconsistent export signature")
    user = 0
    lifted = {}
    parameters = set()
    examples = []
    bindings = []
    for node, spec in zip(nodes, signature.input_specs, strict=True):
        need(node.name == spec.arg.name, f"input order disagrees for {node.name}")
        key = position = None
        if spec.kind == InputKind.USER_INPUT:
            position = user
            user += 1
            if isinstance(spec.arg, ConstantArgument):
                value = spec.arg.value
                port = Fixed(node.name, value)
            else:
                need(isinstance(spec.arg, TensorArgument), "expected a specialized scalar or tensor input")
                value = node.meta.get("val")
                port = Port.capture(node.name, value)
        else:
            need(isinstance(spec.arg, TensorArgument), "tokens and lifted objects are unsupported")
            key = spec.target
            value = _lift(ep, spec)
            port = Port.capture(node.name, node.meta.get("val"))
            port.check(value)
            if key in lifted:
                need(lifted[key] is value, "conflicting lifted tensor names")
            lifted[key] = value
            if spec.kind == InputKind.PARAMETER or spec.kind == InputKind.BUFFER and spec.persistent:
                parameters.add(key)
        examples.append(value)
        bindings.append(Binding(node.name, position, key, port))
    need(all(spec.kind == OutputKind.USER_OUTPUT for spec in signature.output_specs),
         "mutation and effect outputs are unsupported")
    return tuple(bindings), examples, lifted, frozenset(parameters)


class Exported:
    """Bind a static exported graph and preserve its argument and result pytrees.

    Parameters initially share storage with the source program. Rebinding
    changes only this instance. Inputs and lifted state are rechecked at
    every call, including after an in-place checkpoint update.
    """

    def __init__(self, backend, program):
        from .backend import Backend

        need(isinstance(backend, Backend), "expected a B2 compiler backend")
        need(isinstance(program, torch.export.ExportedProgram), "expected a torch.export.ExportedProgram")
        need(not program.range_constraints, "dynamic export constraints are unsupported")
        self._input_tree = program.call_spec.in_spec
        self._output_tree = program.call_spec.out_spec
        need(self._input_tree is not None and self._output_tree is not None, "missing export call structure")
        self._bindings, examples, self._lifted, self._parameter_names = _bind(program)
        need(sum(item.position is not None for item in self._bindings) == self._input_tree.num_leaves,
             "export input tree disagrees with its signature")
        need(len(program.graph_signature.output_specs) == self._output_tree.num_leaves,
             "export output tree disagrees with its signature")
        self._execute = backend.lower(program.graph_module, examples)
        self._lock = threading.RLock()
        self._backend = backend

    @property
    def bindings(self):
        return self._bindings

    @property
    def parameters(self):
        self._backend._owner()
        with self._lock:
            return MappingProxyType({k: self._lifted[k] for k in sorted(self._parameter_names)})

    def rebind(self, values):
        """Replace the complete parameter and persistent buffer set together."""
        self._backend._owner()
        with self._lock:
            self._backend._live()
            incoming = dict(values)
            need(self._parameter_names == incoming.keys(), "checkpoint parameter set differs")
            for item in self._bindings:
                if item.key in incoming:
                    item.signature.check(incoming[item.key])
            self._lifted.update(incoming)

    @torch.no_grad()
    def __call__(self, *args, **kwargs):
        self._backend._owner()
        leaves, spec = tree.tree_flatten((args, kwargs))
        need(spec == self._input_tree, "arguments differ from the exported call structure")
        with self._lock:
            values = [item.read(leaves, self._lifted) for item in self._bindings]
            result = self._execute(*values)
        need(isinstance(result, (tuple, list)), "export did not return flat leaves")
        return tree.tree_unflatten(list(result), self._output_tree)
