// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "feedback.hpp"
#include "gradient.hpp"
#include "routing.hpp"
#include "sequence_loss.hpp"
#include "transfer.hpp"
#include "../aigpu_blas/engine.hpp"

namespace aigpu::moe {

using blas::device::Engine;
using blas::device::Invocation;
using blas::device::Outcome;
using blas::device::Stage;

inline Invocation invocation(const Gate& op) {
  return {"aigpu_moe_gate", op.elements(), Stage::multiply};
}

inline Invocation invocation(const Admit& op) {
  return {"aigpu_moe_admit", op.elements(), Stage::reduce};
}

inline Invocation invocation(const Prefix& op) {
  return {"aigpu_moe_prefix", op.elements(), Stage::reduce};
}

inline Invocation invocation(const Assign& op) {
  return {"aigpu_moe_assign", op.elements(), Stage::repack};
}

inline Invocation invocation(const Reverse& op) {
  return {"aigpu_moe_reverse", op.elements(), Stage::repack};
}

inline Invocation invocation(const Audit& op) {
  return {"aigpu_moe_audit", op.elements(), Stage::validate};
}

inline Invocation invocation(const Scatter& op) {
  return {"aigpu_moe_scatter", op.data.output.chunks(), Stage::repack};
}

inline Invocation invocation(const Combine& op) {
  return {"aigpu_moe_combine", op.data.output.chunks(), Stage::reduce};
}

inline Invocation invocation(const WeightGradient& op) {
  return {"aigpu_moe_weight_gradient", op.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const RouterGradient& op) {
  return {"aigpu_moe_router_gradient", op.output.rows, Stage::reduce};
}

inline Invocation invocation(const Feedback& op) {
  return {"aigpu_moe_feedback", op.next_bias.chunks(), Stage::reduce};
}

inline Invocation invocation(const Measure& op) {
  return {"aigpu_moe_measure", op.elements(), Stage::reduce};
}

inline Invocation invocation(const SequenceReduce& op) {
  return {"aigpu_moe_sequence_reduce", op.elements(), Stage::reduce};
}

class Device {
public:
  explicit Device(Engine& engine)
      : engine_(engine) {}

  const Outcome& last() const {
    return last_;
  }

  template <typename Operation>
  Status run(const Operation& op, Metrics& metrics) {
    last_ = engine_.run(op, &metrics);
    if (last_.status == Status::ok && !last_.success()) {
      return Status::rejected;
    }
    return last_.status;
  }

private:
  Engine& engine_;
  Outcome last_;
};

} // namespace aigpu::moe
