# SPDX-License-Identifier: Apache-2.0
"""Multi-layer recurrent networks using the native directional scan."""

from __future__ import annotations

from dataclasses import dataclass
import math

import torch
from torch import nn

from ..kernels.execution import BinaryPort, check, dims, integer, scalar
from ..nn.base import Bound, boolean, factory_options
from ..nn.conversion import projection_options
from .chunks import Chunks
from .native import Recurrence
from .sequence import Sequence


def _stack(values):
    return values[0].unsqueeze(0) if len(values) == 1 else torch.stack(values)


def _probability(value):
    p = scalar(value, "dropout", low=0.)
    check(p < 1., "dropout must be below one")
    return p


def _name(field, layer, index):
    return f"{field}_l{layer}" + ("_reverse" if index else "")


def _state_component(value, label, sequence, layers, size):
    shape = (layers, size) if sequence.single else (layers, sequence.input.shape[0], size)
    check(dims(value, label, minimum=2, maximum=3) == shape, f"expected {label} shape {shape}")
    check(value.device == sequence.input.device and value.dtype == sequence.input.dtype,
          f"{label} storage must match input")
    return value.unsqueeze(1) if sequence.single else value


@dataclass(frozen=True, slots=True, eq=False)
class DropoutMasks:
    """Interlayer dropout decisions in batch-first order, excluding the last layer."""

    masks: tuple[torch.Tensor, ...]

    def __post_init__(self):
        check(type(self.masks) is tuple, "expected an immutable sequence of keep tensors")
        for tensor in self.masks:
            dims(tensor, "keep", minimum=3, maximum=3)
            check(tensor.dtype == torch.bool, "interlayer masks must be boolean")

    def to(self, device):
        return DropoutMasks(tuple(t.to(device) for t in self.masks))

    def check(self, count, batch, time, width, device):
        check(len(self.masks) == count, "incorrect number of interlayer masks")
        for value in self.masks:
            BinaryPort((batch, time, width)).check(value, "keep", device)


class Recurrent(Bound, nn.Module):
    """A stack of native RNN, GRU, LSTM or coupled-gate layers.

    The parameter names of standard cells match PyTorch. Positional
    state is a hidden tensor or a pair of hidden and cell tensors.
    Enable and reset masks always use batch-major chronological order.
    """

    def __init__(self, session, input_size, hidden_size, *, spec=Recurrence(), num_layers=1,
                 projection=0, bias=True, peephole=False, projection_bias=False, batch_first=False,
                 dropout=0., chunks=None, max_tokens=1 << 22, device=None, dtype=None):
        super().__init__()
        self._configure(session, input_size, hidden_size, spec, num_layers, projection,
                        bias, peephole, projection_bias, batch_first, dropout, chunks, max_tokens)
        factory = factory_options(device, dtype)
        for name, shape in self._shapes():
            self.register_parameter(name, nn.Parameter(torch.empty(shape, **factory)))
        self.reset_parameters()

    def _configure(self, session, input_size, hidden_size, spec, num_layers, projection,
                   bias, peephole, projection_bias, batch_first, dropout, chunks, max_tokens):
        self._bind(session)
        check(isinstance(spec, Recurrence) and spec.final, "module requires a scan with final state")
        check(chunks is None or isinstance(chunks, Chunks), "expected a Chunks policy")
        self.spec = spec
        self.input_size = integer(input_size, "input size")
        self.hidden_size = integer(hidden_size, "hidden size")
        self.num_layers = integer(num_layers, "layers", high=1024)
        self.proj_size = integer(projection, "projection", low=0, high=hidden_size)
        self.bias = boolean(bias, "bias")
        self.peephole = boolean(peephole, "peephole")
        self.projection_bias = boolean(projection_bias, "projection_bias")
        self.batch_first = boolean(batch_first, "batch_first")
        self.dropout = _probability(dropout)
        self.max_tokens = integer(max_tokens, "token budget")
        self.chunks = chunks
        check(self.num_layers > 1 or not self.dropout, "dropout requires more than one layer")
        check(spec.has_cell or not (projection or peephole), "only LSTM supports projections or peepholes")
        check(projection or not (projection_bias or spec.projection_clip), "missing projected state")
        integer(self.output_size, "output size")
        integer(self.spec.gates * hidden_size, "gate rows")

    @classmethod
    def from_torch(cls, session, layer, *, share=False, chunks=None,
                   recompute=False, max_tokens=1 << 22):
        """Bind or copy a PyTorch RNNBase without modifying its class or advancing the RNG."""
        check(type(layer) in (nn.RNN, nn.GRU, nn.LSTM), "expected an ordinary RNN, GRU or LSTM")
        boolean(share, "share")
        projection_options(layer, "recurrent", shared=share)
        cell = layer.nonlinearity if type(layer) is nn.RNN else "gru" if type(layer) is nn.GRU else "lstm"
        spec = Recurrence(cell, "both" if layer.bidirectional else "forward", recompute=recompute)
        result = cls.__new__(cls)
        nn.Module.__init__(result)
        result._configure(session, layer.input_size, layer.hidden_size, spec, layer.num_layers,
                          layer.proj_size, layer.bias, False, False, layer.batch_first,
                          layer.dropout, chunks, max_tokens)
        original = dict(layer.named_parameters(remove_duplicate=False))
        expected = dict(result._shapes())
        check(original.keys() == expected.keys() and not list(layer.buffers()),
              "unexpected recurrent parameters or buffers")
        for name, shape in expected.items():
            param = original[name]
            check(tuple(param.shape) == shape, f"incompatible {name}")
            if not share:
                param = nn.Parameter(param.detach().clone(), requires_grad=param.requires_grad)
            result.register_parameter(name, param)
        return result.train(layer.training)

    @property
    def bidirectional(self):
        return self.spec.directions == 2

    @property
    def hidden_width(self):
        return self.proj_size or self.hidden_size

    @property
    def output_size(self):
        return self.hidden_width * self.spec.directions

    @property
    def state_layers(self):
        return self.num_layers * self.spec.directions

    @property
    def active_dropout(self):
        return self.dropout if self.training else 0.

    def _shapes(self):
        width = self.input_size
        rows = self.spec.gates * self.hidden_size
        for layer in range(self.num_layers):
            for index in range(self.spec.directions):
                yield _name("weight_ih", layer, index), (rows, width)
                yield _name("weight_hh", layer, index), (rows, self.hidden_width)
                if self.bias:
                    yield _name("bias_ih", layer, index), (rows,)
                    yield _name("bias_hh", layer, index), (rows,)
                if self.proj_size:
                    yield _name("weight_hr", layer, index), (self.proj_size, self.hidden_size)
                    if self.projection_bias:
                        yield _name("bias_hr", layer, index), (self.proj_size,)
                if self.peephole:
                    yield _name("weight_ph", layer, index), (self.spec.gates - 1, self.hidden_size)
            width = self.output_size

    @torch.no_grad()
    def reset_parameters(self):
        scale = 1. / math.sqrt(self.hidden_size)
        for param in self.parameters():
            param.uniform_(-scale, scale)

    def _parameters_for(self, layer):
        def read(key, gated=False):
            values = [getattr(self, _name(key, layer, i)) for i in range(self.spec.directions)]
            weights = _stack(values)
            if gated:
                weights = weights.reshape(self.spec.directions, self.spec.gates,
                                          self.hidden_size, *weights.shape[2:])
            return weights

        args = dict(wi=read("weight_ih", True), wh=read("weight_hh", True))
        if self.bias:
            args.update(bi=read("bias_ih", True), bh=read("bias_hh", True))
        if self.proj_size:
            args["projection"] = read("weight_hr")
            if self.projection_bias:
                args["projection_bias"] = read("bias_hr")
        if self.peephole:
            args["peephole"] = read("weight_ph")
        return args

    def _initial(self, sequence, state):
        if state is None:
            return None
        if self.spec.has_cell:
            check(type(state) is tuple and len(state) == 2, "LSTM requires a (hidden, cell) pair")
            h = _state_component(state[0], "hidden", sequence, self.state_layers, self.hidden_width)
            c = _state_component(state[1], "cell", sequence, self.state_layers, self.hidden_size)
            return torch.cat((h, c), dim=-1)
        return _state_component(state, "hidden", sequence, self.state_layers, self.hidden_width)

    def _final(self, sequence, carries):
        states = torch.cat(carries, dim=0)
        if sequence.single:
            states = states.squeeze(1)
        if self.spec.has_cell:
            states = states.split((self.hidden_width, self.hidden_size), dim=-1)
        return states

    def zeros(self, batch=None):
        """Initial state on the parameter device. Omit batch for an unbatched sequence."""
        prefix = (self.state_layers,) if batch is None else (self.state_layers, integer(batch, "batch"))
        source = self.weight_ih_l0
        hidden = source.new_zeros((*prefix, self.hidden_width))
        if not self.spec.has_cell:
            return hidden
        return hidden, source.new_zeros((*prefix, self.hidden_size))

    def sample(self, batch, time, *, generator=None, locked=False):
        """Draw interlayer masks, optionally reusing the decision at every time step."""
        batch = integer(batch, "batch")
        time = integer(time, "time")
        boolean(locked, "locked")
        check(batch * time <= self.max_tokens, "dropout exceeds token budget")
        check(self.active_dropout, "interlayer dropout is disabled")
        shape = (batch, 1 if locked else time, self.output_size)
        values = []
        for _ in range(self.num_layers - 1):
            data = torch.rand(shape, device=self.weight_ih_l0.device, dtype=torch.float32, generator=generator)
            values.append((data >= self.active_dropout).expand(batch, time, self.output_size))
        return DropoutMasks(tuple(values))

    def _dropout(self, sequence, masks, generator):
        if not self.active_dropout:
            check(masks is None and generator is None, "interlayer dropout is disabled")
            return None
        b, t, _ = sequence.input.shape
        if masks is None:
            masks = self.sample(b, t, generator=generator)
        check(isinstance(masks, DropoutMasks), "expected DropoutMasks")
        masks.check(self.num_layers - 1, b, t, self.output_size, sequence.input.device)
        return masks

    def _run(self, sequence, state, reset, masks):
        carries = []
        data = sequence.input
        d = self.spec.directions
        for layer in range(self.num_layers):
            initial = None if state is None else state[layer*d:(layer+1)*d]
            args = self._parameters_for(layer)
            args.update(input=data, initial=initial, reset=reset, enabled=sequence.enabled)
            if self.chunks is None:
                response = self.spec(self.session, **args)
            else:
                response = self.chunks(self.session, self.spec, **args)
            carries.append(response.final)
            data = response.output.flatten(2)
            if masks is not None and layer < self.num_layers - 1:
                keep = masks.masks[layer]
                data = (data.float() * keep / (1. - self.active_dropout)).to(data.dtype)
        return sequence.restore(data), self._final(sequence, carries)

    def forward(self, input, hx=None, *, lengths=None, enabled=None, reset=None, masks=None, generator=None):
        """Process dense, unbatched or packed sequences and return all terminal states."""
        sequence = Sequence.read(input, batch_first=self.batch_first, width=self.input_size,
                                 lengths=lengths, enabled=enabled, max_tokens=self.max_tokens)
        state = self._initial(sequence, hx)
        if reset is not None:
            b, t, _ = sequence.input.shape
            BinaryPort((self.spec.directions, b, t)).check(reset, "reset", sequence.input.device)
        check(masks is None or generator is None, "supply dropout masks or a generator")
        chosen = self._dropout(sequence, masks, generator)
        return self._run(sequence, state, reset, chosen)

    def extra_repr(self):
        return (f"cell={self.spec.cell}, input_size={self.input_size}, hidden_size={self.hidden_size}, "
                f"layers={self.num_layers}, direction={self.spec.direction}, batch_first={self.batch_first}, "
                f"dropout={self.dropout:g}, projection={self.proj_size}")
