// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "gradient_plan.hpp"
#include "linear_runner.hpp"

namespace aigpu::blas::linear {

/// One reusable arena of intermediate and leaf derivatives. A successful
/// run permits publication of selected leaves until the next run. Updating
/// model inputs or weights also requires a new forward pass.
class DeviceGradients {
public:
  DeviceGradients() = default;
  DeviceGradients(const DeviceGradients&) = delete;
  DeviceGradients& operator=(const DeviceGradients&) = delete;

  device::Outcome prepare(device::Context context, const Layer& layer, Training request);
  device::Outcome run(device::Engine& engine, const Layer& layer, const Tensor& upstream);

  bool ready() const {
    return ready_ && storage_.size() != 0;
  }

  const GradientPlan& plan() const {
    return plan_;
  }

  Step last_step() const {
    return last_;
  }

  const Metrics& metrics() const {
    return metrics_;
  }

  Status get(Derivative field, Tensor& output) const;

  struct Readback {
    Derivative field;
    kernels::Matrix<float> output;
  };

  device::Outcome publish(device::Context context, Span<const Readback> targets) const;

private:
  device::Arena storage_;
  GradientPlan plan_;
  Step last_ = Step::differentiate;
  Metrics metrics_;
  bool ready_ = false;
};

} // namespace aigpu::blas::linear
