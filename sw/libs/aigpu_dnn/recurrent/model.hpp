// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/contract.hpp"

namespace aigpu::dnn::recurrent {

using Config = aigpu_recurrent_shape;
using Sizes = aigpu_recurrent_sizes;
using Arrays = aigpu_recurrent_arrays;
using kernels::Interval;

enum Workspace : size_t {
  States,
  Gates,
  Unprojected,
  GateGradient,
  CarryGradient,
  ProjectionGradient,
  ScaleGradient,
  WorkspaceCount
};

/// A stream owns one sequence and one direction. State and gate
/// tables are in traversal order for the forward and reverse scans.
/// Public activation arrays always keep their chronological order.
struct Model : batch::Sequence<Config, AIGPU_RECURRENT_COUNT, 7, WorkspaceCount> {
  bool lstm() const {
    return config.cell == AIGPU_RECURRENT_LSTM || config.cell == AIGPU_RECURRENT_COUPLED;
  }

  bool coupled() const {
    return config.cell == AIGPU_RECURRENT_COUPLED;
  }

  bool gru() const {
    return config.cell == AIGPU_RECURRENT_GRU_AFTER || config.cell == AIGPU_RECURRENT_GRU_BEFORE;
  }

  bool reset_after() const {
    return config.cell == AIGPU_RECURRENT_GRU_AFTER;
  }

  bool projected() const {
    return config.projection != 0;
  }

  bool training() const {
    return config.gradients != 0;
  }

  bool retain_gates() const {
    return training() && !flag(AIGPU_RECURRENT_RECOMPUTE);
  }

  bool retain_projection() const {
    return wants(AIGPU_RECURRENT_WP) || wants(AIGPU_RECURRENT_BP);
  }

  bool retain_adjoint() const {
    constexpr uint32_t direct = bit(AIGPU_RECURRENT_INITIAL) | bit(AIGPU_RECURRENT_WP)
                              | bit(AIGPU_RECURRENT_BP) | bit(AIGPU_RECURRENT_H_SCALE);
    return config.gradients & ~direct;
  }

  bool parameters() const {
    return config.gradients & ~(bit(AIGPU_RECURRENT_X) | bit(AIGPU_RECURRENT_INITIAL));
  }

  size_t directions() const {
    return config.direction == AIGPU_RECURRENT_BOTH ? 2 : 1;
  }

  bool reversed(size_t direction) const {
    return config.direction == AIGPU_RECURRENT_REVERSE || direction == 1;
  }

  size_t streams() const {
    return directions() * config.batches;
  }

  size_t gate_count() const {
    return lstm() ? (coupled() ? 3 : 4) : (gru() ? 3 : 1);
  }

  size_t output_width() const {
    return projected() ? config.projection : config.hidden;
  }

  size_t state() const {
    return output_width() + (lstm() ? config.hidden : 0);
  }

  size_t gate_size() const {
    return gate_count() * config.hidden;
  }

  size_t records() const {
    return training() ? size_t(config.tokens) + 1 : 2;
  }

  size_t gate_rows() const {
    return retain_gates() ? config.tokens : 1;
  }

  size_t gate_stride() const {
    // Reset-before reuses each gate across a full candidate column.
    // Reset-after retains the unmasked recurrent candidate for the
    // reset derivative independently of its saturation.
    return gate_size() + (gru() && (!reset_after() || training()) ? config.hidden : 0);
  }

  size_t slope_rows() const {
    return retain_adjoint() ? config.tokens : 1;
  }

  size_t slope_stride() const {
    // GRU candidate input and recurrent weight gradients differ.
    // Keep one auxiliary row per step for the recurrent factors.
    return gate_size() + (gru() ? config.hidden : 0);
  }

  size_t output_rows() const {
    return retain_projection() ? config.tokens : 1;
  }

  size_t feature_rows() const {
    return wants(AIGPU_RECURRENT_WP) ? config.tokens : 1;
  }

  size_t operand_count(size_t operand) const {
    switch (operand) {
    case AIGPU_RECURRENT_X:
      return rows() * config.input;
    case AIGPU_RECURRENT_WI:
      return directions() * gate_size() * config.input;
    case AIGPU_RECURRENT_WH:
      return directions() * gate_size() * output_width();
    case AIGPU_RECURRENT_BI:
    case AIGPU_RECURRENT_BH:
      return directions() * gate_size();
    case AIGPU_RECURRENT_INITIAL:
      return streams() * state();
    case AIGPU_RECURRENT_PEEPHOLE:
      return directions() * (gate_count() - 1) * config.hidden;
    case AIGPU_RECURRENT_WP:
      return directions() * output_width() * config.hidden;
    case AIGPU_RECURRENT_BP:
      return directions() * output_width();
    case AIGPU_RECURRENT_X_SCALE:
      return streams() * config.input;
    case AIGPU_RECURRENT_H_SCALE:
      return streams() * output_width();
    default:
      return 0;
    }
  }

  size_t count(size_t plane) const {
    switch (plane) {
    case States:
      return streams() * records() * state();
    case Gates:
      return streams() * gate_rows() * gate_stride();
    case Unprojected:
      return projected() ? streams() * feature_rows() * config.hidden : 0;
    case GateGradient:
      return training() ? streams() * slope_rows() * slope_stride() : 0;
    case CarryGradient:
      return training() ? streams() * 2 * state() : 0;
    case ProjectionGradient:
      return training() && projected() ? streams() * output_rows() * output_width() : 0;
    case ScaleGradient:
      return wants(AIGPU_RECURRENT_H_SCALE) ? streams() * config.tokens * output_width() : 0;
    case Result:
      return rows() * directions() * output_width();
    case Final:
      return flag(AIGPU_RECURRENT_FINAL) ? streams() * state() : 0;
    case Upstream:
      return training() ? rows() * directions() * output_width() : 0;
    case FinalUpstream:
      return flag(AIGPU_RECURRENT_FINAL_UPSTREAM) ? streams() * state() : 0;
    case Enabled:
      return flag(AIGPU_RECURRENT_ENABLED) ? rows() : 0;
    case Reset:
      return flag(AIGPU_RECURRENT_RESET) ? streams() * config.tokens : 0;
    default:
      return extent(*this, plane);
    }
  }

  Status check() const {
    constexpr uint32_t modes = AIGPU_RECURRENT_ENABLED | AIGPU_RECURRENT_RESET
                             | AIGPU_RECURRENT_FINAL | AIGPU_RECURRENT_FINAL_UPSTREAM
                             | AIGPU_RECURRENT_RECOMPUTE;
    Status status = flags(modes);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (!c.input || !c.hidden || !c.batches || !c.tokens || c.projection > c.hidden) {
      return Status::invalid_shape;
    }
    if (c.cell > AIGPU_RECURRENT_COUPLED || c.direction > AIGPU_RECURRENT_BOTH) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.cell_clip) || !kernels::finite(c.projection_clip)
        || !kernels::finite(c.forget_bias)) {
      return Status::nonfinite;
    }
    if (c.cell_clip < 0 || c.projection_clip < 0
        || (!lstm() && (projected() || c.cell_clip || c.forget_bias || has(AIGPU_RECURRENT_PEEPHOLE)))
        || (projected() != has(AIGPU_RECURRENT_WP))
        || (!projected() && (has(AIGPU_RECURRENT_BP) || c.projection_clip))
        || (flag(AIGPU_RECURRENT_FINAL_UPSTREAM) && (!flag(AIGPU_RECURRENT_FINAL) || !training()))
        || (flag(AIGPU_RECURRENT_RECOMPUTE) && !training())) {
      return Status::invalid_argument;
    }
    return bounds();
  }

private:
  static bool fits(size_t a, size_t b, size_t c) {
    size_t product;
    return kernels::checked_mul(a, b, product) && kernels::checked_mul(product, c, product);
  }

  Status bounds() const {
    const auto& c = config;
    size_t n;
    if (!kernels::checked_mul(directions(), c.batches, n)
        || !kernels::checked_mul(c.batches, c.tokens, n)
        || !kernels::checked_mul(gate_count() + 1, c.hidden, n)
        || !kernels::checked_add(c.tokens, 1, n)) {
      return Status::overflow;
    }
    if (!fits(rows(), c.input, 1) || !fits(streams(), c.tokens, output_width())
        || !fits(streams(), records(), state()) || !fits(streams(), gate_rows(), gate_stride())
        || !fits(directions(), gate_size(), c.input) || !fits(directions(), gate_size(), output_width())
        || (training() && !fits(streams(), slope_rows(), slope_stride()))
        || (projected() && !fits(streams(), feature_rows(), c.hidden))
        || (has(AIGPU_RECURRENT_X_SCALE) && !fits(streams(), c.input, 1))) {
      return Status::overflow;
    }
    // The state table has at least two records and each includes
    // the complete previous hidden vector. The recurrent matrix
    // dominates the projection matrix as G >= 1 and P <= H.
    return Status::ok;
  }
};

using Data = batch::Frame<Model>;
using Plan = batch::Layout<Model>;

static_assert(sizeof(Config) == 52 && sizeof(Model) == 56);
static_assert(sizeof(Sizes) == (Model::operands + 5) * sizeof(uint64_t));
static_assert(sizeof(Arrays) == (2 * Model::operands + 6) * sizeof(void*));
static_assert(sizeof(Data) == sizeof(Model) + 16 * Model::slots);

} // namespace aigpu::dnn::recurrent
