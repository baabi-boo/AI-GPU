// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "linear.hpp"
#include "../aigpu_dnn/affine_gradient.hpp"
#include "../aigpu_dnn/map.hpp"

namespace aigpu::blas::linear {

enum class Step : uint8_t {
  project,
  forward,
  differentiate,
  row_affine,
  column_affine,
  d_weight,
  d_up,
  d_projected,
  d_factor,
  d_input
};

/// Record the first failed operation and only completed output statistics.
/// Use on host-accessible descriptors. A device runner can implement the
/// same call operator by submitting and checking a launch for each step.
class HostRunner {
public:
  explicit HostRunner(size_t workers)
      : workers_(workers) {}

  template <typename Operation>
  Status operator()(Step step, const Operation& operation) {
    if (status_ != Status::ok) {
      return status_;
    }
    last_ = step;
    Metrics metrics;
    status_ = tensor::run_host(operation, workers_, metrics);
    if (status_ == Status::ok) {
      status_ = total_.add(metrics);
    }
    if (status_ == Status::ok) {
      ++completed_;
    }
    return status_;
  }

  size_t completed() const {
    return completed_;
  }

  Status status() const {
    return status_;
  }

  Step last_step() const {
    return last_;
  }

  const Metrics& metrics() const {
    return total_;
  }

private:
  size_t workers_;
  size_t completed_ = 0;
  Status status_ = Status::ok;
  Step last_ = Step::project;
  Metrics total_;
};

/// All matrix derivatives refer to decoded values. The upstream derivative
/// is for the output before encoding. The product and any intermediate
/// gradients used by another step are held as unscaled FP32.
struct Gradients {
  Tensor upstream;
  Tensor d_product;
  Tensor d_input;
  Tensor d_weight;
  Tensor d_up;
  Tensor d_projected;
  Tensor d_factor;
  Tensor d_gate;
  Tensor d_residual;
  Tensor d_preactivation;
  Tensor d_row_bias;
  Tensor d_row_gain;
  Tensor d_column_bias;
  Tensor d_column_gain;

  bool affine_requested() const {
    return !d_row_bias.absent() || !d_column_bias.absent()
        || !d_row_gain.absent() || !d_column_gain.absent();
  }

  /// Check all writes against each other and the forward graph. A consumer
  /// may depend on an intermediate, but never modifies it in place.
  template <typename Forward>
  Status check_storage(const Forward& forward) const {
    Status status = upstream.check();
    if (status != Status::ok) {
      return status;
    }
    const Tensor* writes[] = {
        &d_product, &d_input, &d_weight, &d_up, &d_projected, &d_factor,
        &d_gate, &d_residual, &d_preactivation, &d_row_bias, &d_row_gain,
        &d_column_bias, &d_column_gain};
    for (size_t i = 0; i < sizeof(writes) / sizeof(writes[0]); ++i) {
      const Tensor& view = *writes[i];
      if (view.absent()) {
        continue;
      }
      status = view.check(Access::writable);
      if (status != Status::ok) {
        return status;
      }
      if (forward.overlaps(view.data.region()) || forward.overlaps(view.scales.region())
          || upstream.overlaps(view)) {
        return Status::overlap;
      }
      for (size_t j = 0; j < i; ++j) {
        if (view.overlaps(*writes[j])) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }
};

namespace detail {

struct Inspector {
  template <typename Operation>
  Status operator()(Step, const Operation& operation) const {
    return operation.check();
  }
};

inline bool full_precision(const Tensor& tensor) {
  return tensor.format == quant::Format::f32 && tensor.tensor_scale == 1.0f;
}

} // namespace detail

/// Dense or structured linear layer with an optional trainable low-rank
/// update: P = X W + weight * (X A) B. The caller supplies A as factor,
/// B as main.adapter.up and storage for X A as main.adapter.down.
struct Layer {
  Product main;
  Operand factor;

  bool overlaps(Region region) const {
    return main.overlaps(region) || factor.overlaps(region);
  }

  bool adapted() const {
    return !main.adapter.absent();
  }

  Status check() const {
    Status status = main.check();
    if (status != Status::ok) {
      return status;
    }
    if (!adapted()) {
      return factor.absent() ? Status::ok : Status::invalid_argument;
    }
    const auto& projection = main.adapter.down;
    if (projection.sparse() || !detail::full_precision(projection.values)) {
      return Status::unsupported;
    }
    status = project().check();
    if (status != Status::ok) {
      return status;
    }
    if (factor.overlaps(main.output) || factor.overlaps(main.saved)
        || main.right.overlaps(projection.values) || main.adapter.up.overlaps(projection.values)
        || main.epilogue.overlaps(projection.values)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  /// The runner must preserve submission order and stop on any failed step.
  template <typename Runner>
  Status forward(Runner& runner) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    if (adapted()) {
      status = runner(Step::project, project());
      if (status != Status::ok) {
        return status;
      }
    }
    return runner(Step::forward, main);
  }

  Status check_backward(const Gradients& gradients) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    if (main.saved.absent() || gradients.d_product.absent()) {
      return Status::invalid_argument;
    }
    status = gradients.check_storage(*this);
    if (status != Status::ok) {
      return status;
    }
    status = check_dependencies(gradients);
    if (status != Status::ok) {
      return status;
    }
    detail::Inspector inspect;
    return derivatives(gradients, inspect);
  }

  /// Use only after a successful forward with the same inputs, projection
  /// and saved product. Validate the entire reverse graph before writing.
  template <typename Runner>
  Status backward(const Gradients& gradients, Runner& runner) const {
    Status status = check_backward(gradients);
    return status == Status::ok ? derivatives(gradients, runner) : status;
  }

private:
  Product project() const {
    Product operation;
    operation.left = main.left;
    operation.right = factor;
    operation.output = main.adapter.down.values;
    operation.mode = main.mode;
    return operation;
  }

  Status check_dependencies(const Gradients& g) const {
    if (!detail::full_precision(g.d_product)) {
      return Status::unsupported;
    }
    if (!adapted() && (!g.d_projected.absent() || !g.d_factor.absent() || !g.d_up.absent())) {
      return Status::invalid_argument;
    }
    if (adapted() && (!g.d_input.absent() || !g.d_factor.absent())) {
      if (g.d_projected.absent()) {
        return Status::invalid_argument;
      }
      if (!detail::full_precision(g.d_projected)) {
        return Status::unsupported;
      }
    }
    if ((!g.d_column_gain.absent() && g.d_column_bias.absent())
        || (!g.d_row_gain.absent() && g.d_row_bias.absent())) {
      return Status::invalid_argument;
    }
    if (g.affine_requested()) {
      if (g.d_preactivation.absent()) {
        return Status::invalid_argument;
      }
      if (!detail::full_precision(g.d_preactivation)) {
        return Status::unsupported;
      }
    }
    return Status::ok;
  }

  template <typename Runner>
  Status affine(const Gradients& g, dnn::Axis axis, Runner& runner) const {
    bool row = axis == dnn::Axis::rows;
    const Tensor& gain = row ? g.d_row_gain : g.d_column_gain;
    const Tensor& bias = row ? g.d_row_bias : g.d_column_bias;
    if (bias.absent()) {
      return Status::ok;
    }
    dnn::AffineGradient operation;
    Status status = dnn::AffineGradient::bind(main.epilogue, axis, g.d_preactivation,
                                             gain.absent() ? Tensor{} : main.saved,
                                             bias, gain, operation);
    if (status != Status::ok) {
      return status;
    }
    return runner(row ? Step::row_affine : Step::column_affine, operation);
  }

  template <typename Runner>
  Status multiply(Step step, const Operand& left, const Operand& right, float scale,
                  const Adapter& adapter, const Tensor& output, Runner& runner) const {
    if (output.absent()) {
      return Status::ok;
    }
    Product operation;
    operation.left = left;
    operation.right = right;
    operation.output = output;
    operation.epilogue.alpha = scale;
    operation.adapter = adapter;
    operation.mode = main.mode;
    return runner(step, operation);
  }

  template <typename Runner>
  Status derivatives(const Gradients& g, Runner& runner) const {
    dnn::PointwiseBackward point{main.saved, g.upstream, main.epilogue, g.d_product,
                                 g.d_gate, g.d_residual, g.d_preactivation};
    Status status = runner(Step::differentiate, point);
    if (status != Status::ok) {
      return status;
    }
    status = affine(g, dnn::Axis::rows, runner);
    if (status != Status::ok) {
      return status;
    }
    status = affine(g, dnn::Axis::columns, runner);
    if (status != Status::ok) {
      return status;
    }
    Operand gradient = Operand::dense(g.d_product);
    status = multiply(Step::d_weight, main.left.transpose(), gradient, 1, {}, g.d_weight, runner);
    if (status != Status::ok) {
      return status;
    }
    Adapter contribution;
    if (adapted()) {
      const auto& update = main.adapter;
      status = multiply(Step::d_up, update.down.transpose(), gradient, update.weight,
                        {}, g.d_up, runner);
      if (status != Status::ok) {
        return status;
      }
      status = multiply(Step::d_projected, gradient, update.up.transpose(), update.weight,
                        {}, g.d_projected, runner);
      if (status != Status::ok) {
        return status;
      }
      Operand projected = Operand::dense(g.d_projected);
      status = multiply(Step::d_factor, main.left.transpose(), projected, 1,
                        {}, g.d_factor, runner);
      if (status != Status::ok) {
        return status;
      }
      contribution = {projected, factor.transpose(), 1};
    }
    return multiply(Step::d_input, gradient, main.right.transpose(), 1,
                    contribution, g.d_input, runner);
  }
};

} // namespace aigpu::blas::linear
