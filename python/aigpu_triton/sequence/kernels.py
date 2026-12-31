# SPDX-License-Identifier: Apache-2.0
"""Forward and adjoint JIT kernels for chunked segmented diagonal recurrences."""

from .. import language as tl
from ..kernel import jit
from ..linker import inline
from .operators import compose


@inline(effects="pure")
def propagate(scale: tl.float32, shift: tl.float32, head, carry: tl.float32,
              backward: tl.constexpr, scheme: tl.constexpr):
    """Restart before a flagged sample and include every input in its own output."""
    active = tl.where(head, 0., scale)
    product, offset = tl.segmented_scan((active, shift), 0, compose, head, reverse=backward,
                                         strategy=scheme)
    return product * carry + offset


@inline(effects="pure")
def addresses(batch, time, channels, length: tl.constexpr, width: tl.constexpr):
    row = batch * length + time
    return row, row[:, None] * width + channels[None, :]


@jit
def advance(scale, shift, initial, resets, states, final,
            T: tl.constexpr, C: tl.constexpr, TILE: tl.constexpr, STRATEGY: tl.constexpr):
    batch = tl.program_id(0)
    channels = tl.arange(0, C)
    edge = batch*C + channels
    carry = tl.load(initial + edge)
    parts = ()
    for start in tl.static_range(0, T, TILE):
        count = min(TILE, T-start)
        time = start + tl.arange(0, count)
        row, position = addresses(batch, time, channels, T, C)
        a, b = tl.load(scale + position), tl.load(shift + position)
        head = tl.load(resets + row)[:, None]
        block = propagate(a, b, head, carry, False, STRATEGY)
        parts += (block,)
        carry = block[-1, :]
    result = tl.concat(parts, axis=0)
    _, destination = addresses(batch, tl.arange(0, T), channels, T, C)
    tl.store(states + destination, result)
    tl.store(final + edge, carry)


@inline(effects="read")
def next_transition(scale, resets, row, index, active):
    """Use the identity transition from the final state to the terminal adjoint."""
    a = tl.load(scale + index, mask=active[:, None], other=1.)
    restart = tl.load(resets + row, mask=active, other=False)
    return a, restart[:, None]


@inline(effects="read")
def preceding(initial, states, resets, row, index, active):
    previous = tl.load(states + index, mask=active[:, None], other=0.)
    predecessor = tl.where(active[:, None], previous, initial)
    restart = tl.load(resets + row)[:, None]
    return tl.where(restart, 0., predecessor)


@jit
def pullback(scale, initial, resets, states, grad_states, grad_final,
             grad_scale, grad_shift, grad_initial,
             T: tl.constexpr, C: tl.constexpr, TILE: tl.constexpr, STRATEGY: tl.constexpr):
    batch = tl.program_id(0)
    channels = tl.arange(0, C)
    edge = batch*C + channels
    first = tl.load(initial + edge)
    carry = tl.load(grad_final + edge)
    products = ()
    adjoints = ()
    for index in tl.static_range(tl.cdiv(T, TILE)-1, -1, -1):
        start = index*TILE
        count = min(TILE, T-start)
        time = start + tl.arange(0, count)
        row, position = addresses(batch, time, channels, T, C)
        g = tl.load(grad_states + position)
        coefficient, boundary = next_transition(scale, resets, row+1, position+C, time+1 < T)
        grad = propagate(coefficient, g, boundary, carry, True, STRATEGY)
        previous = preceding(first, states, resets, row, position-C, time > 0)
        products = (grad*previous,) + products
        adjoints = (grad,) + adjoints
        carry = grad[0, :]
    _, destination = addresses(batch, tl.arange(0, T), channels, T, C)
    tl.store(grad_scale + destination, tl.concat(products, axis=0))
    tl.store(grad_shift + destination, tl.concat(adjoints, axis=0))
    a0 = tl.load(scale + batch*T*C + channels)
    reset = tl.load(resets + batch*T)
    tl.store(grad_initial + edge, tl.where(reset, 0., carry*a0))


@jit
def tangent(scale, initial, resets, states, delta_scale, delta_shift, delta_initial,
            delta_states, delta_final,
            T: tl.constexpr, C: tl.constexpr, TILE: tl.constexpr, STRATEGY: tl.constexpr):
    """Push a parameter perturbation through the saved forward trajectory."""
    batch = tl.program_id(0)
    channels = tl.arange(0, C)
    edge = batch*C + channels
    first = tl.load(initial + edge)
    carry = tl.load(delta_initial + edge)
    parts = ()
    for start in tl.static_range(0, T, TILE):
        count = min(TILE, T-start)
        time = start + tl.arange(0, count)
        row, position = addresses(batch, time, channels, T, C)
        previous = preceding(first, states, resets, row, position-C, time > 0)
        a = tl.load(scale + position)
        da = tl.load(delta_scale + position)
        db = tl.load(delta_shift + position)
        head = tl.load(resets + row)[:, None]
        block = propagate(a, previous*da + db, head, carry, False, STRATEGY)
        parts += (block,)
        carry = block[-1, :]
    _, destination = addresses(batch, tl.arange(0, T), channels, T, C)
    tl.store(delta_states + destination, tl.concat(parts, axis=0))
    tl.store(delta_final + edge, carry)
