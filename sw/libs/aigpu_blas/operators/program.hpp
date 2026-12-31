// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "plan.hpp"

namespace aigpu::blas::operators {

/// Logical tensors point into private storage or read-only external
/// operand matrices. Zero initialization represents an omitted slot.
struct Views {
  Tensor planes[plane_count];
  Buffer records;

  Tensor gradient(size_t operand) const {
    return operand < AIGPU_ARG_COUNT ? planes[derivative(operand)] : Tensor{};
  }

  Tensor gradient_or(size_t operand, size_t temporary) const {
    auto target = gradient(operand);
    return target.absent() && temporary < plane_count ? planes[temporary] : target;
  }

  /// A transposed nonempty destination implements the framework's
  /// [out,in] weight order without a physical copy of the derivatives.
  Tensor transposed_gradient(size_t operand) const {
    auto target = gradient(operand);
    return target.absent() ? Tensor{} : target.transpose();
  }
};

/// Build the same typed operator sequence for host and device runners.
/// Every step consumes the original operands or a previous step's
/// complete result. Separate submissions supply the required barriers.
class Program {
public:
  explicit Program(const Views& views)
      : views_(views) {}

  Program(const Views&&) = delete;

  template <typename Runner>
  Status execute(const Contract& contract, Runner& runner) const {
    Status status = contract.check();
    if (status != Status::ok) {
      return status;
    }
    if (contract.normalize()) {
      return normalize(contract, runner);
    }
    if (contract.softmax()) {
      return softmax(contract, runner);
    }
    dnn::Epilogue epilogue;
    status = activation(contract.shape, epilogue.function);
    if (status != Status::ok) {
      return status;
    }
    epilogue.alpha = contract.shape.alpha;
    epilogue.beta = contract.shape.beta;
    epilogue.rows = {get(AIGPU_ARG_ROW_GAIN).data, get(AIGPU_ARG_ROW_BIAS).data};
    epilogue.columns = {get(AIGPU_ARG_GAIN).data, get(AIGPU_ARG_BIAS).data};
    epilogue.gate = get(AIGPU_ARG_GATE);
    epilogue.residual = get(AIGPU_ARG_RESIDUAL);
    if (contract.linear_map()) {
      return linear_map(contract, epilogue, runner);
    }
    return pointwise(contract, epilogue, runner);
  }

private:
  using Step = linear::Step;
  using Operand = linear::Operand;
  const Views& views_;

  Tensor get(size_t slot) const {
    return views_.planes[slot];
  }

  linear::Gradients gradients() const {
    linear::Gradients g;
    g.upstream = get(upstream);
    g.d_product = get(d_product);
    g.d_input = views_.gradient(AIGPU_ARG_X);
    g.d_weight = views_.transposed_gradient(AIGPU_ARG_WEIGHT);
    g.d_up = views_.transposed_gradient(AIGPU_ARG_UP);
    g.d_projected = get(d_projected);
    g.d_factor = views_.transposed_gradient(AIGPU_ARG_DOWN);
    g.d_gate = views_.gradient(AIGPU_ARG_GATE);
    g.d_residual = views_.gradient(AIGPU_ARG_RESIDUAL);
    g.d_preactivation = get(d_preactivation);
    g.d_row_bias = views_.gradient_or(AIGPU_ARG_ROW_BIAS, d_row);
    g.d_row_gain = views_.gradient(AIGPU_ARG_ROW_GAIN);
    g.d_column_bias = views_.gradient_or(AIGPU_ARG_BIAS, d_column);
    g.d_column_gain = views_.gradient(AIGPU_ARG_GAIN);
    return g;
  }

  template <typename Runner>
  Status linear_map(const Contract& contract, const dnn::Epilogue& epilogue, Runner& runner) const {
    linear::Layer layer;
    auto& main = layer.main;
    main.left = Operand::dense(get(AIGPU_ARG_X));
    main.right = Operand::dense(get(AIGPU_ARG_WEIGHT).transpose());
    main.epilogue = epilogue;
    main.output = get(result);
    main.saved = get(saved);
    constexpr linear::Arithmetic modes[] = {
      linear::Arithmetic::fused, linear::Arithmetic::compensated, linear::Arithmetic::wide
    };
    main.mode = modes[contract.shape.arithmetic];
    if (contract.shape.rank) {
      layer.factor = Operand::dense(get(AIGPU_ARG_DOWN).transpose());
      main.adapter.down = Operand::dense(get(projected));
      main.adapter.up = Operand::dense(get(AIGPU_ARG_UP).transpose());
      main.adapter.weight = contract.shape.adapter;
    }
    Status status = layer.forward(runner);
    if (status != Status::ok || !contract.reverse()) {
      return status;
    }
    return layer.backward(gradients(), runner);
  }

  template <typename Runner>
  Status affine(const dnn::Epilogue& epilogue, dnn::Axis axis, Tensor dz, Tensor bias,
                Tensor gain, Runner& runner) const {
    if (bias.absent()) {
      return Status::ok;
    }
    Tensor original = gain.absent() ? Tensor{} : get(AIGPU_ARG_X);
    dnn::AffineGradient gradient;
    Status status = dnn::AffineGradient::bind(epilogue, axis, dz, original, bias, gain, gradient);
    if (status != Status::ok) {
      return status;
    }
    return runner(axis == dnn::Axis::rows ? Step::row_affine : Step::column_affine, gradient);
  }

  template <typename Runner>
  Status pointwise(const Contract& contract, const dnn::Epilogue& epilogue, Runner& runner) const {
    dnn::Pointwise forward{get(AIGPU_ARG_X), get(result), epilogue};
    Status status = runner(Step::forward, forward);
    if (status != Status::ok || !contract.reverse()) {
      return status;
    }
    auto g = gradients();
    auto dx = views_.gradient_or(AIGPU_ARG_X, d_product);
    dnn::PointwiseBackward reverse{forward.input, g.upstream, epilogue, dx,
                                    g.d_gate, g.d_residual, g.d_preactivation};
    status = runner(Step::differentiate, reverse);
    if (status == Status::ok) {
      status = affine(epilogue, dnn::Axis::rows, g.d_preactivation, g.d_row_bias,
                      g.d_row_gain, runner);
    }
    if (status == Status::ok) {
      status = affine(epilogue, dnn::Axis::columns, g.d_preactivation, g.d_column_bias,
                      g.d_column_gain, runner);
    }
    return status;
  }

  template <typename Runner>
  Status normalize(const Contract& contract, Runner& runner) const {
    const auto& shape = contract.shape;
    dnn::Norm norm;
    norm.input = get(AIGPU_ARG_X);
    norm.residual = get(AIGPU_ARG_RESIDUAL);
    norm.gate = get(AIGPU_ARG_GATE);
    norm.affine = {get(AIGPU_ARG_GAIN).data, get(AIGPU_ARG_BIAS).data};
    norm.alpha = shape.alpha;
    norm.beta = shape.beta;
    norm.groups = shape.groups;
    norm.epsilon = shape.epsilon;
    norm.kind = shape.operation == AIGPU_OP_RMS_NORM
              ? dnn::Normalization::rms : dnn::Normalization::layer;
    norm.gain = shape.unit_offset ? dnn::Gain::unit_offset : dnn::Gain::direct;
    dnn::Normalize forward{norm, get(result), {}, views_.records};
    Status status = runner(Step::forward, forward);
    if (status != Status::ok || !contract.reverse()) {
      return status;
    }
    dnn::NormDerivative state{norm, get(upstream), views_.records};
    auto dx = views_.gradient_or(AIGPU_ARG_X, d_product);
    if (!dx.absent()) {
      dnn::NormalizeBackward reverse{state, {}, dx, views_.gradient(AIGPU_ARG_RESIDUAL),
                                     views_.gradient(AIGPU_ARG_GATE), {}};
      status = runner(Step::differentiate, reverse);
    }
    if (status == Status::ok && (shape.gradients & column_parameters)) {
      auto gain = views_.gradient_or(AIGPU_ARG_GAIN, d_column);
      dnn::NormParameters parameters{state, gain, views_.gradient(AIGPU_ARG_BIAS)};
      status = runner(Step::column_affine, parameters);
    }
    return status;
  }

  template <typename Runner>
  Status softmax(const Contract& contract, Runner& runner) const {
    const auto& shape = contract.shape;
    dnn::Logits logits;
    logits.input = get(AIGPU_ARG_X);
    logits.bias = get(AIGPU_ARG_SCORE_BIAS);
    logits.column_bias = get(AIGPU_ARG_BIAS).data;
    logits.scale = shape.alpha;
    logits.cap = shape.cap;
    auto kind = shape.operation == AIGPU_OP_SOFTMAX
              ? dnn::Representation::probability : dnn::Representation::logarithm;
    dnn::Softmax forward{logits, get(result), views_.records, kind};
    Status status = runner(Step::forward, forward);
    if (status != Status::ok || !contract.reverse()) {
      return status;
    }
    auto dx = views_.gradient_or(AIGPU_ARG_X, d_product);
    auto dz = views_.gradient_or(AIGPU_ARG_SCORE_BIAS, d_affine);
    dnn::SoftmaxBackward reverse{logits, get(upstream), dx, dz, views_.records, kind};
    status = runner(Step::differentiate, reverse);
    if (status != Status::ok || !contract.requested(AIGPU_ARG_BIAS)) {
      return status;
    }
    return affine({}, dnn::Axis::columns, dz, views_.gradient(AIGPU_ARG_BIAS), {}, runner);
  }
};

} // namespace aigpu::blas::operators
