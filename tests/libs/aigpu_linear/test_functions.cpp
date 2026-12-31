// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/affine_gradient.hpp"
#include "aigpu_dnn/map.hpp"
#include "tensor_fixture.hpp"

#include <cfloat>

using namespace tensor_fixture;
using namespace aigpu::dnn;

namespace {

const Function functions[] = {
    {Activation::identity}, {Activation::relu}, Function::clamp(-1, 2),
    Function::leaky_relu(0.125), Function::elu(1.5), {Activation::sigmoid},
    {Activation::tanh}, {Activation::softplus}, {Activation::silu}, {Activation::gelu},
    {Activation::gelu_tanh}, {Activation::hard_swish}, {Activation::mish},
    {Activation::squared_relu}};

double reference(const Function& op, double x) {
  switch (op.kind) {
  case Activation::identity:
    return x;
  case Activation::relu:
    return std::max(0.0, x);
  case Activation::clamp:
    return std::clamp<double>(x, op.first, op.second);
  case Activation::leaky_relu:
    return x > 0 ? x : x * op.first;
  case Activation::elu:
    return x > 0 ? x : op.first * std::expm1(x);
  case Activation::sigmoid:
    return 1 / (1 + std::exp(-x));
  case Activation::tanh:
    return std::tanh(x);
  case Activation::softplus:
    return std::log1p(std::exp(x));
  case Activation::silu:
    return x / (1 + std::exp(-x));
  case Activation::gelu:
    return x * 0.5 * std::erfc(-x / std::sqrt(2.0));
  case Activation::gelu_tanh:
    return x * 0.5 * (1 + std::tanh(std::sqrt(2 / std::acos(-1.0)) * (x + 0.044715 * x * x * x)));
  case Activation::hard_swish:
    return x * std::clamp(x + 3, 0.0, 6.0) / 6;
  case Activation::mish:
    return x * std::tanh(std::log1p(std::exp(x)));
  case Activation::squared_relu:
    return std::pow(std::max(0.0, x), 2.0);
  }
  std::abort();
}

double slope(const Function& f, double x) {
  constexpr double h = 1e-5;
  return (reference(f, x + h) - reference(f, x - h)) / (2 * h);
}

void scalar() {
  for (auto op : functions) {
    REQUIRE(op.check() == Status::ok);
    for (int i = -1200; i < 1200; ++i) {
      float x = (i + 0.5f) / 64;
      Evaluation combined;
      REQUIRE(op.evaluate<true>(x, combined) == Status::ok);
      NEAR(combined.value, reference(op, x), 2e-6, 2e-6);
      NEAR(combined.derivative, slope(op, x), 3e-6, 1e-6);
      Evaluation forward;
      REQUIRE(op.evaluate<false>(x, forward) == Status::ok);
      REQUIRE(forward.value == combined.value && forward.derivative == 0);
    }
    for (float value : {-FLT_MAX, FLT_MAX}) {
      Evaluation actual;
      if (value > 0 && op.kind == Activation::squared_relu) {
        REQUIRE(op.evaluate<true>(value, actual) == Status::overflow);
      } else {
        REQUIRE(op.evaluate<true>(value, actual) == Status::ok);
        REQUIRE(std::isfinite(actual.value) && std::isfinite(actual.derivative));
      }
    }
    Evaluation result;
    REQUIRE(op.evaluate<true>(NAN, result) == Status::nonfinite);
  }
  REQUIRE(Function::clamp(1, -1).check() == Status::invalid_argument);
  REQUIRE(Function::elu(-1).check() == Status::invalid_argument);
  REQUIRE(Function::leaky_relu(INFINITY).check() == Status::nonfinite);
  REQUIRE(Function{static_cast<Activation>(222)}.check() == Status::unsupported);
  Evaluation result;
  REQUIRE(Function{Activation::relu}.evaluate<true>(0, result) == Status::ok);
  REQUIRE(result.derivative == 0);
  REQUIRE(Function::leaky_relu(0.125).evaluate<true>(0, result) == Status::ok);
  REQUIRE(result.derivative == 0.125f);
}

void packed_mapping() {
  constexpr size_t rows = 3;
  constexpr size_t cols = 33;
  constexpr size_t cells = rows * cols;
  size_t index = 0;
  for (auto spec : formats) {
    Layout layout = index % 2 ? Layout::row_major : Layout::column_major;
    Pitched packed({rows, cols, layout, spec});
    Pitched gate({rows, cols, Layout::row_major, {q::Format::e4m3fn}});
    Pitched residual({rows, cols, Layout::column_major, {q::Format::f16}});
    Pitched upstream({rows, cols, layout, {q::Format::bf16}});
    Pitched dx({rows, cols, layout, {q::Format::f32}});
    Pitched dg(dx.shape);
    Pitched dr(dx.shape);
    Pitched dz(dx.shape);
    auto x = packed.fill(signal(cells, 31));
    auto g = gate.fill(signal(cells, 37));
    auto r = residual.fill(signal(cells, 43));
    auto u = upstream.fill(signal(cells, 47));
    Epilogue ep;
    ep.gate = gate.tensor();
    ep.residual = residual.tensor();
    ep.alpha = 0.0625f;
    ep.beta = -0.125f;
    ep.function = functions[index++ % std::size(functions)];
    std::vector<float> offsets{0.0009765625f, -0.0029296875f, 0.0048828125f};
    ep.rows.bias = location(offsets);
    Pitched result({rows, cols, layout, {q::Format::f32}});
    t::Metrics metrics;
    REQUIRE(t::run_host(Pointwise{packed.tensor(), result.output(), ep}, 7, metrics) == Status::ok);
    PointwiseBackward gradient{packed.tensor(), upstream.tensor(), ep, dx.output(),
                                dg.output(), dr.output(), dz.output()};
    REQUIRE(t::run_host(gradient, 5, metrics) == Status::ok);
    REQUIRE(metrics.elements == 4 * cells);
    std::vector<float> values(cells), input(cells), residual_grad(cells), gate_grad(cells), pre(cells);
    for (size_t i = 0; i < cells; ++i) {
      double z = ep.alpha * x[i] + offsets[i / cols] + ep.beta * r[i];
      double y = reference(ep.function, z);
      values[i] = g[i] * y;
      pre[i] = u[i] * g[i] * slope(ep.function, z);
      input[i] = pre[i] * ep.alpha;
      residual_grad[i] = pre[i] * ep.beta;
      gate_grad[i] = u[i] * y;
    }
    result.expect(values, 8e-6, 4e-6);
    dx.expect(input, 5e-6, 5e-6);
    dg.expect(gate_grad, 1e-5, 5e-6);
    dr.expect(residual_grad, 1e-5, 5e-6);
    dz.expect(pre, 8e-5, 5e-6);
    Pitched narrowed({rows, cols, Layout::row_major, spec});
    gradient.d_input = narrowed.output();
    gradient.d_gate = {};
    gradient.d_residual = {};
    gradient.d_preactivation = {};
    REQUIRE(t::run_host(gradient, 9, metrics) == Status::ok);
    Encoded expected(narrowed.shape);
    expected.fill(dx.packed().values());
    auto encoded = narrowed.packed();
    REQUIRE(expected.data == encoded.data && expected.scales == encoded.scales);
    gradient.d_gate = gradient.d_input;
    REQUIRE(gradient.check() == Status::overlap);
    gradient.d_gate = {};
    gradient.epilogue.beta = 0;
    REQUIRE(gradient.check() == Status::invalid_argument);
  }
}

} // namespace

int main() {
  scalar();
  packed_mapping();
  return check::done("activation and adjoint");
}
