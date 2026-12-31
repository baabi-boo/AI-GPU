// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "engine.hpp"
#include "layer.hpp"
#include "warp_vector.hpp"

namespace aigpu::dnn {

inline blas::device::Invocation invocation(const Pointwise& op) {
  return {"aigpu_pointwise", op.output.chunks(), blas::device::Stage::multiply};
}

inline blas::device::Invocation invocation(const PointwiseBackward& op) {
  return {"aigpu_pointwise_backward", op.d_input.chunks(), blas::device::Stage::multiply};
}

inline blas::device::Invocation invocation(const AffineGradient& op) {
  return {"aigpu_affine_gradient", op.d_bias.chunks(), blas::device::Stage::reduce};
}

} // namespace aigpu::dnn

namespace aigpu::blas::linear {

inline device::Invocation invocation(const Compress& op) {
  return {"aigpu_compress", op.output.values.lines(), device::Stage::repack};
}

inline device::Invocation invocation(const Expand& op) {
  return {"aigpu_expand", op.output.chunks(), device::Stage::repack};
}

inline device::Invocation invocation(const Product& op) {
  return {"aigpu_linear", op.output.chunks(), device::Stage::multiply};
}

inline device::Invocation invocation(const WarpVector& op) {
  size_t items = op.lanes == wmma::warp_size ? op.product.output.lines() : 0;
  return {"aigpu_warp_vector", items, device::Stage::multiply, true};
}

/// Layer executor with per-step runtime and kernel status. A failed runner
/// retains its error. Construct another runner to begin an independent job.
class DeviceRunner {
public:
  explicit DeviceRunner(device::Engine& engine)
      : engine_(engine) {}

  template <typename Operation>
  Status operator()(Step step, const Operation& operation) {
    if (!outcome_.success()) {
      return outcome_.status;
    }
    last_ = step;
    Metrics current;
    outcome_ = engine_.run(operation, engine_.collecting() ? &current : nullptr);
    if (outcome_.success()) {
      Status status = total_.add(current);
      if (status != Status::ok) {
        outcome_ = {status, device::Stage::read_statistics};
      } else {
        ++completed_;
      }
    }
    return outcome_.status;
  }

  device::Outcome outcome() const {
    return outcome_;
  }

  size_t completed() const {
    return completed_;
  }

  Step last_step() const {
    return last_;
  }

  const Metrics& metrics() const {
    return total_;
  }

private:
  device::Engine& engine_;
  Step last_ = Step::project;
  device::Outcome outcome_;
  size_t completed_ = 0;
  Metrics total_;
};

} // namespace aigpu::blas::linear
