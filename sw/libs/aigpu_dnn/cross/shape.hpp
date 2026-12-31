// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/contract.hpp"

namespace aigpu::dnn::cross {

using Config = aigpu_cross_shape;
using Sizes = aigpu_cross_sizes;
using Arrays = aigpu_cross_arrays;
using kernels::Interval;

/// Row-major geometry for each independent projection bank. Q rows
/// belong to a query token. K and V share a possibly broadcast token
/// domain and group index but have independent feature depths.
struct Bank {
  size_t tokens;
  size_t heads;
  size_t depth;
  size_t input;
  size_t source;
  size_t matrix;
  size_t bias;
  size_t gain;

  size_t rows() const {
    return tokens * heads;
  }

  size_t features() const {
    return heads * depth;
  }

  size_t elements() const {
    return rows() * depth;
  }

  size_t row(size_t token, size_t head) const {
    return token * heads + head;
  }

  size_t feature(size_t head, size_t column) const {
    return head * depth + column;
  }

  size_t weight(size_t head, size_t column, size_t index) const {
    return feature(head, column) * input + index;
  }

  Status check() const {
    if (!tokens || !heads || !depth || !input) {
      return Status::invalid_shape;
    }
    size_t n;
    if (!kernels::checked_mul(tokens, heads, n)
        || !kernels::checked_mul(n, depth, n)
        || !kernels::checked_mul(tokens, input, n)
        || !kernels::checked_mul(heads, depth, n)
        || !kernels::checked_mul(n, input, n)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

struct Query {
  size_t batch;
  size_t position;
  size_t head;
};

enum class Projection : size_t {
  query,
  key,
  value
};

struct Geometry {
  Bank q{};
  Bank k{};
  Bank v{};
  size_t batches = 0;
  size_t queries = 0;
  size_t keys = 0;
  size_t output = 0;
  size_t replication = 0;
  size_t channels = 0;
  bool shared = false;

  static Status describe(const Config& c, Geometry& output) {
    if (!c.batches || !c.queries || !c.keys || !c.output || !c.heads || !c.groups
        || c.heads % c.groups) {
      return Status::invalid_shape;
    }
    Geometry g;
    g.batches = c.batches;
    g.queries = c.queries;
    g.keys = c.keys;
    g.output = c.output;
    g.replication = c.heads / c.groups;
    g.shared = c.controls & AIGPU_CROSS_SHARED;
    size_t tokens, memory;
    if (!kernels::checked_mul(c.batches, c.queries, tokens)
        || !kernels::checked_mul(g.shared ? 1 : c.batches, c.keys, memory)) {
      return Status::overflow;
    }
    g.q = {tokens, c.heads, c.depth, c.input, AIGPU_CROSS_X, AIGPU_CROSS_WQ,
           AIGPU_CROSS_BQ, AIGPU_CROSS_X_GAIN};
    g.k = {memory, c.groups, c.depth, c.memory, AIGPU_CROSS_MEMORY, AIGPU_CROSS_WK,
           AIGPU_CROSS_BK, AIGPU_CROSS_MEMORY_GAIN};
    g.v = {memory, c.groups, c.values, c.memory, AIGPU_CROSS_MEMORY, AIGPU_CROSS_WV,
           AIGPU_CROSS_BV, AIGPU_CROSS_MEMORY_GAIN};
    Status status = g.q.check();
    if (status == Status::ok) {
      status = g.k.check();
    }
    if (status == Status::ok) {
      status = g.v.check();
    }
    if (status != Status::ok) {
      return status;
    }
    size_t n;
    if (!kernels::checked_mul(c.heads, c.values, g.channels)
        || !kernels::checked_mul(tokens, g.channels, n)
        || !kernels::checked_mul(tokens, g.output, n)
        || !kernels::checked_mul(g.channels, g.output, n)
        || ((c.controls & AIGPU_CROSS_KEYS) && !kernels::checked_mul(g.batches, g.keys, n))
        || ((c.controls & AIGPU_CROSS_VISIBLE) && !kernels::checked_mul(tokens, g.keys, n))
        || ((c.controls & AIGPU_CROSS_KEEP) && !kernels::checked_mul(g.q.rows(), g.keys, n))) {
      return Status::overflow;
    }
    output = g;
    return Status::ok;
  }

  Bank bank(Projection which) const {
    switch (which) {
    case Projection::query:
      return q;
    case Projection::key:
      return k;
    default:
      return v;
    }
  }

  size_t operand(size_t index) const {
    switch (index) {
    case AIGPU_CROSS_X:
      return q.tokens * q.input;
    case AIGPU_CROSS_MEMORY:
      return k.tokens * k.input;
    case AIGPU_CROSS_WQ:
      return q.features() * q.input;
    case AIGPU_CROSS_WK:
      return k.features() * k.input;
    case AIGPU_CROSS_WV:
      return v.features() * v.input;
    case AIGPU_CROSS_WO:
      return channels * output;
    case AIGPU_CROSS_BQ:
      return q.features();
    case AIGPU_CROSS_BK:
      return k.features();
    case AIGPU_CROSS_BV:
      return v.features();
    case AIGPU_CROSS_BO:
    case AIGPU_CROSS_LAYER_SCALE:
      return output;
    case AIGPU_CROSS_X_GAIN:
      return q.input;
    case AIGPU_CROSS_MEMORY_GAIN:
      return k.input;
    case AIGPU_CROSS_HEAD_SCALE:
    case AIGPU_CROSS_SLOPE:
      return q.heads;
    case AIGPU_CROSS_RESIDUAL:
      return q.tokens * output;
    default:
      return 0;
    }
  }

  size_t token(Query query) const {
    return query.batch * queries + query.position;
  }

  size_t row(Query query) const {
    return q.row(token(query), query.head);
  }

  Query decode(size_t row) const {
    size_t token = row / q.heads;
    return {token / queries, token % queries, row % q.heads};
  }

  size_t memory(Query query, size_t key) const {
    return shared ? key : query.batch * keys + key;
  }

  size_t kv_row(Query query, size_t key) const {
    return k.row(memory(query, key), query.head / replication);
  }

  Interval batches_for(size_t token) const {
    size_t batch = token / keys;
    return shared ? Interval{0, batches} : Interval{batch, batch + 1};
  }

  Interval heads_for(size_t group) const {
    return {group * replication, (group + 1) * replication};
  }

  size_t context(size_t row, size_t i) const {
    return row * v.depth + i;
  }
};

} // namespace aigpu::dnn::cross
