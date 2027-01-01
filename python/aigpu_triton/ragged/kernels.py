# SPDX-License-Identifier: Apache-2.0
"""Row-local programs used by the ragged dispatcher.

Pointers address dense tiles. The length vector and a fixed grid map
live lanes to the caller's compressed row representation. Every store
covers its full destination so execution does not read any output input.
"""

from .. import language as tl
from ..kernel import jit
from ..linker import inline


@jit
def moments(data, lengths, totals, means, variances, minima, maxima, imin, imax,
            WIDTH: tl.constexpr):
    row = tl.program_id(0)
    count = tl.load(lengths+row)
    col = tl.arange(0, WIDTH)
    x = tl.load(data+row*WIDTH+col).to(tl.float32)
    active = col < count
    denom = tl.maximum(count, 1).to(tl.float32)
    total = tl.sum(tl.where(active, x, 0.), axis=0)
    mean = total/denom
    delta = tl.where(active, x-mean, 0.)
    var = tl.sum(tl.square(delta), axis=0)/denom
    lower = tl.where(active, x, float("inf"))
    upper = tl.where(active, x, -float("inf"))
    tl.store(totals+row, total)
    tl.store(means+row, mean)
    tl.store(variances+row, var)
    tl.store(minima+row, tl.where(count > 0, tl.min(lower, 0), 0.))
    tl.store(maxima+row, tl.where(count > 0, tl.max(upper, 0), 0.))
    tl.store(imin+row, tl.where(count > 0, tl.argmin(lower, 0), -1))
    tl.store(imax+row, tl.where(count > 0, tl.argmax(upper, 0), -1))


@jit
def ranking(data, lengths, ids, scores, WIDTH: tl.constexpr, K: tl.constexpr, HIGH: tl.constexpr):
    row = tl.program_id(0)
    count = tl.load(lengths+row)
    col = tl.arange(0, WIDTH)
    x = tl.load(data+row*WIDTH+col).to(tl.float32)
    if HIGH:
        values = tl.where(col < count, x, -float("inf"))
    else:
        values = tl.where(col < count, x, float("inf"))
    selected = tl.topk_indices(values, K, axis=0, largest=HIGH)
    rank = tl.arange(0, K)
    valid = rank < count
    dest = row*K+rank
    tl.store(ids+dest, tl.where(valid, selected, -1))
    tl.store(scores+dest, tl.where(valid, tl.take_along_axis(x, selected), 0.))


@inline(effects="pure")
def normalized(x, col, count):
    active = col < count
    block = tl.where(active, x, -float("inf"))
    anchor = tl.where(count > 0, tl.max(block, 0), 0.)
    masses = tl.exp(block-anchor)
    winner = tl.argmax(block, 0)
    tail = tl.sum(tl.where(col == winner, 0., masses), axis=0)
    # The peak and log of the scaled denominator are exposed separately
    # so a caller need not add a small correction to a large logit.
    return masses/(1.+tail), anchor, tl.log1p(tail), winner


@jit
def softmax(data, lengths, probabilities, peak, log_partition, WIDTH: tl.constexpr):
    row = tl.program_id(0)
    count = tl.load(lengths+row)
    col = tl.arange(0, WIDTH)
    pos = row*WIDTH+col
    values = tl.load(data+pos).to(tl.float32)
    p, anchor, correction, winner = normalized(values, col, count)
    tl.store(probabilities+pos, p)
    tl.store(peak+row, anchor)
    tl.store(log_partition+row, correction)


@jit
def derivative(data, gradients, lengths, probabilities, dx, WIDTH: tl.constexpr):
    row = tl.program_id(0)
    count = tl.load(lengths+row)
    col = tl.arange(0, WIDTH)
    pos = row*WIDTH+col
    values = tl.load(data+pos).to(tl.float32)
    g = tl.load(gradients+pos)
    p, anchor, correction, winner = normalized(values, col, count)
    at_peak = tl.sum(tl.where(col == winner, g, 0.), axis=0)
    # Subtract a shared gradient before forming the dot product.
    # For a probability rounded to one the smaller terms still
    # determine its derivative and must survive this subtraction.
    shifted = tl.where(col < count, g-at_peak, 0.)
    mean = tl.sum(shifted*p, axis=0)
    tl.store(probabilities+pos, p)
    tl.store(dx+pos, (shifted-mean)*p)


@jit
def prefix(data, resets, seeds, lengths, inclusive, exclusive,
           WIDTH: tl.constexpr, REVERSE: tl.constexpr):
    row = tl.program_id(0)
    count = tl.load(lengths+row)
    col = tl.arange(0, WIDTH)
    pos = row*WIDTH+col
    valid = col < count
    values = tl.load(data+pos)
    heads = tl.load(resets+pos)
    seed = tl.load(seeds+row)
    a = tl.segmented_sum(values, heads, initial=seed, reverse=REVERSE)
    b = tl.segmented_sum(values, heads, initial=seed, reverse=REVERSE, exclusive=True)
    tl.store(inclusive+pos, tl.where(valid, a, seed))
    tl.store(exclusive+pos, tl.where(valid, b, seed))


@jit
def inverse_cdf(data, tickets, lengths, cumulative, totals, selected, starts, stops, WIDTH: tl.constexpr):
    row = tl.program_id(0)
    count = tl.load(lengths+row)
    draw = tl.load(tickets+row)
    col = tl.arange(0, WIDTH)
    pos = row*WIDTH+col
    mass = tl.where(col < count, tl.load(data+pos), 0)
    prefix_values = tl.cumsum(mass)
    total = tl.sum(mass, axis=0)
    index = tl.sum((prefix_values <= draw).to(tl.int32), axis=0)
    first = tl.sum(tl.where(col < index, mass, 0), axis=0)
    chosen = tl.sum(tl.where(col == index, mass, 0), axis=0)
    tl.store(cumulative+pos, prefix_values)
    tl.store(totals+row, total)
    tl.store(selected+row, tl.where(total > 0, index, -1))
    tl.store(starts+row, first)
    tl.store(stops+row, first+chosen)
