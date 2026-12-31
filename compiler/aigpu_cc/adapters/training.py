# SPDX-License-Identifier: Apache-2.0
"""Compile adapters with role-specific learning rates and optional fixed input factors."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from .. import autodiff as ad, training as tr
from ..bundle import publish_new
from ..ir import InvalidIR, Tensor, dumps, fingerprint
from ..ir.codec import encode_json
from ..ir.types import integer
from ..rv64.repository import create
from ..training.config import MAX_STEPS
from .bank import Bank
from .plan import Plan


def optimizer(plan, loss, schedule, *, method=tr.AdamW(), freeze_a=False, output_schedule=None,
              magnitude_schedule=None, weight_decay=0., accumulation=1, scaling=tr.Scaling(),
              clip_norm=None, policy=ad.Policy()):
    """Prepare a checked training recipe for the three adapter roles.

    The A and B matrices share weight decay. Magnitudes receive their
    own group without decay. An explicit output schedule can make B
    adapt faster than A, independent of the rank scaling in the model.
    """
    if type(plan) is not Plan or type(schedule) is not tr.Schedule or type(freeze_a) is not bool:
        raise InvalidIR("expected a plan, a default schedule and a boolean fixed-A option")
    if freeze_a and output_schedule is not None:
        raise InvalidIR("use the main schedule for B when A is fixed")
    inputs = tuple(layer.a for layer in plan.layers)
    outputs = tuple(layer.b for layer in plan.layers)
    directions = tuple(layer.magnitude for layer in plan.layers if layer.magnitude is not None)
    if not directions and magnitude_schedule is not None:
        raise InvalidIR("a magnitude schedule requires at least one dora target")
    groups = []
    if freeze_a:
        groups.append(tr.Group(outputs, schedule, method, weight_decay))
    elif output_schedule is None:
        groups.append(tr.Group((*inputs, *outputs), schedule, method, weight_decay))
    else:
        groups.append(tr.Group(inputs, schedule, method, weight_decay))
        groups.append(tr.Group(outputs, output_schedule, method, weight_decay))
    if directions:
        group_schedule = schedule if magnitude_schedule is None else magnitude_schedule
        groups.append(tr.Group(directions, group_schedule, method))
    return tr.Recipe(loss, groups, accumulation, scaling, clip_norm, policy)


@dataclass(frozen=True, slots=True, init=False)
class FineTune:
    """Pin every omitted adapter weight before constructing the reverse graph.

    Fixed A matrices have neither an adjoint nor optimizer slots. The
    compiled program fingerprint includes their exact values. Other
    source arguments are never admitted as trainable parameters.
    """

    bank: Bank = field(repr=False)
    fixed: Mapping[str, Tensor]
    program: tr.Program = field(repr=False)

    def __init__(self, bank, recipe, *, max_state_bytes=256 << 20):
        if type(bank) is not Bank or type(recipe) is not tr.Recipe:
            raise InvalidIR("expected an initialized bank and a training recipe")
        active = set(recipe.parameters)
        if not active <= set(bank.values):
            raise InvalidIR("only adapter arguments can be learned by the compiled optimizer")
        fixed = {k: v for k, v in bank.values.items() if k not in active}
        training = bank.plan.training.specialize(fixed) if fixed else bank.plan.training
        program = tr.Program(training, recipe, max_state_bytes=max_state_bytes)
        object.__setattr__(self, "bank", bank)
        object.__setattr__(self, "fixed", MappingProxyType(fixed))
        object.__setattr__(self, "program", program)

    def initial(self):
        return self.program.initial({k: self.bank.values[k] for k in self.program.parameter_types})

    def _check(self, state):
        if type(state) is not tr.State or state.program_sha256 != self.program.digest:
            raise InvalidIR("fine-tuning state differs from compiled adapter program")

    def extract(self, state):
        """Recover accepted model values and reattach the fixed factors."""
        self._check(state)
        return self.bank.plan.bind({**state.parameters, **self.fixed})

    def batches(self, state, batches, *, seed=None, budget=tr.RunBudget()):
        """Package a bounded sequence with dropout addressed by the consumed microbatch count."""
        self._check(state)
        plan = self.bank.plan
        if type(batches) not in (list, tuple) or type(budget) is not tr.RunBudget:
            raise InvalidIR("expected explicit source batches and a training budget")
        budget.admit(self.program, len(batches))
        if len(batches) > MAX_STEPS-state.clock.attempts:
            raise InvalidIR("adapter stream exceeds attempt counter range")
        if seed is None:
            if plan.keep:
                raise InvalidIR("training with dropout requires an explicit stream seed")
            return tuple(plan.batch(batch) for batch in batches)
        integer(seed, "dropout seed", 0, (1 << 64)-1)
        if not plan.keep:
            raise InvalidIR("dropout seed requires a projection with active dropout")
        return tuple(plan.batch(x, seed=seed, attempt=state.clock.attempts+i)
                     for i, x in enumerate(batches))

    def describe(self):
        program = self.program
        return {
            "source_bank_sha256": self.bank.digest, "program_sha256": program.digest,
            "trainable": tuple(program.parameter_types), "fixed": {k: v.digest() for k, v in self.fixed.items()},
            "trainable_bytes": sum(t.nbytes for t in program.parameter_types.values()),
            "fixed_bytes": sum(v.type.nbytes for v in self.fixed.values()),
            "state_bytes": program.state_bytes, "graph_sha256": fingerprint(program.graph),
            "forward_sha256": fingerprint(program.source), "optimizer": program.recipe.describe(),
        }

    def write(self, path, *, max_shard_bytes=2 << 30):
        """Prepare standalone inputs for the TensorIR training and RV64 compilers."""
        state = self.initial()
        forward = dumps(self.program.source)
        step = dumps(self.program.graph)
        root = create(path)
        publish_new(root / "forward.json", forward)
        publish_new(root / "optimizer.json", self.program.recipe.dumps())
        publish_new(root / "step.json", step)
        state.write(root / "initial", max_shard_bytes=max_shard_bytes)
        record = {**self.describe(), "initial_sha256": state.digest}
        publish_new(root / "training-inputs.json", encode_json(record))
        return record
