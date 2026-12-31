// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "shape.hpp"

namespace aigpu::dnn::cross {

enum Workspace : size_t {
  XStats,
  MemoryStats,
  QueryProjection,
  KeyProjection,
  ValueProjection,
  Context,
  Mass,
  Weighted,
  QuerySlope,
  KeySlope,
  ValueSlope,
  HeadSlope,
  XSlope,
  MemorySlope,
  WorkspaceCount
};

struct Model : batch::Contract<Config, AIGPU_CROSS_COUNT, 63, WorkspaceCount, 1, 1, 4> {
  static constexpr size_t Result = outputs;
  static constexpr size_t Upstream = inputs + operands;
  static constexpr size_t Queries = controls;
  static constexpr size_t Keys = Queries + 1;
  static constexpr size_t Visible = Keys + 1;
  static constexpr size_t Keep = Visible + 1;

  bool cache() const {
    return !flag(AIGPU_CROSS_RECOMPUTE);
  }

  bool norm(bool query) const {
    return flag(query ? AIGPU_CROSS_RMS_X : AIGPU_CROSS_RMS_MEMORY);
  }

  bool source_slope(bool query) const {
    return query ? wants(AIGPU_CROSS_X) || wants(AIGPU_CROSS_X_GAIN)
                 : wants(AIGPU_CROSS_MEMORY) || wants(AIGPU_CROSS_MEMORY_GAIN);
  }

  bool dq() const {
    return source_slope(true) || wants(AIGPU_CROSS_WQ) || wants(AIGPU_CROSS_BQ);
  }

  bool dk() const {
    return source_slope(false) || wants(AIGPU_CROSS_WK) || wants(AIGPU_CROSS_BK);
  }

  bool dv() const {
    return source_slope(false) || wants(AIGPU_CROSS_WV) || wants(AIGPU_CROSS_BV);
  }

  bool head() const {
    return wants(AIGPU_CROSS_HEAD_SCALE) || wants(AIGPU_CROSS_SLOPE);
  }

  bool logits() const {
    return dq() || dk() || head();
  }

  bool attention() const {
    return logits() || dv();
  }

  bool output_parameters() const {
    return wants(AIGPU_CROSS_WO) || wants(AIGPU_CROSS_BO) || wants(AIGPU_CROSS_LAYER_SCALE);
  }

  Geometry geometry() const {
    Geometry g;
    Geometry::describe(config, g);
    return g;
  }

  size_t operand_count(size_t index) const {
    return geometry().operand(index);
  }

  /// Groups of matrix and bias parameters share a row layout. Their
  /// disjoint outputs allow a single program stage with one work
  /// range per requested operand.
  size_t gradients_for(size_t operand, const Geometry& g) const {
    return wants(operand) ? g.operand(operand) : 0;
  }

  size_t count(size_t slot) const {
    if (slot >= derivative(0) && slot < source(operands)) {
      return extent(*this, slot);
    }
    Geometry g = geometry();
    switch (slot) {
    case XStats:
      return norm(true) ? g.q.tokens * 4 : 0;
    case MemoryStats:
      return norm(false) ? g.k.tokens * 4 : 0;
    case QueryProjection:
      return cache() ? g.q.elements() : 0;
    case KeyProjection:
      return cache() ? g.k.elements() : 0;
    case ValueProjection:
      return cache() ? g.v.elements() : 0;
    case Context:
      return 2 * g.q.tokens * g.channels;
    case Mass:
      return attention() ? 3 * g.q.rows() : 0;
    case Weighted:
      return logits() ? 2 * g.q.rows() : 0;
    case QuerySlope:
      return dq() ? 2 * g.q.elements() : 0;
    case KeySlope:
      return dk() ? 2 * g.k.elements() : 0;
    case ValueSlope:
      return dv() ? 2 * g.v.elements() : 0;
    case HeadSlope:
      return head() ? 4 * g.q.rows() : 0;
    case XSlope:
      return wants(AIGPU_CROSS_X_GAIN) ? g.q.tokens * g.q.input : 0;
    case MemorySlope:
      return wants(AIGPU_CROSS_MEMORY_GAIN) ? g.k.tokens * g.k.input : 0;
    case Result:
      return g.operand(AIGPU_CROSS_RESIDUAL);
    case Upstream:
      return config.gradients ? g.operand(AIGPU_CROSS_RESIDUAL) : 0;
    case Queries:
      return flag(AIGPU_CROSS_QUERIES) ? g.q.tokens : 0;
    case Keys:
      return flag(AIGPU_CROSS_KEYS) ? g.batches * g.keys : 0;
    case Visible:
      return flag(AIGPU_CROSS_VISIBLE) ? g.q.tokens * g.keys : 0;
    case Keep:
      return flag(AIGPU_CROSS_KEEP) ? g.q.rows() * g.keys : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_CROSS_RECOMPUTE | AIGPU_CROSS_QUERIES | AIGPU_CROSS_KEYS
        | AIGPU_CROSS_SHARED | AIGPU_CROSS_KEEP | AIGPU_CROSS_VISIBLE
        | AIGPU_CROSS_RMS_X | AIGPU_CROSS_RMS_MEMORY;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (!kernels::finite(c.scale) || !kernels::finite(c.cap) || !kernels::finite(c.epsilon)
        || !kernels::finite(c.multiplier)) {
      return Status::nonfinite;
    }
    if (c.scale <= 0 || c.cap < 0 || (has(AIGPU_CROSS_X_GAIN) && !norm(true))
        || (has(AIGPU_CROSS_MEMORY_GAIN) && !norm(false))
        || ((norm(true) || norm(false)) ? c.epsilon <= 0 : c.epsilon != 0)
        || (flag(AIGPU_CROSS_KEEP) ? c.multiplier < 1 : c.multiplier != 0)) {
      return Status::invalid_argument;
    }
    Geometry g;
    status = Geometry::describe(c, g);
    if (status != Status::ok) {
      return status;
    }
    if (g.q.tokens > SIZE_MAX / 4 || g.k.tokens > SIZE_MAX / 4 || g.q.rows() > SIZE_MAX / 4
        || g.q.tokens * g.channels > SIZE_MAX / 2
        || (dq() && g.q.elements() > SIZE_MAX / 2)
        || (dk() && g.k.elements() > SIZE_MAX / 2)
        || (dv() && g.v.elements() > SIZE_MAX / 2)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;
static_assert(sizeof(Model) == 80);
static_assert(sizeof(Data) == 80 + 16 * Model::slots);

} // namespace aigpu::dnn::cross
