// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/gradient_plan.hpp"
#include "tensor_fixture.hpp"

using namespace tensor_fixture;
using namespace aigpu::blas::linear;
namespace d = aigpu::dnn;

namespace {

constexpr size_t m = 3;
constexpr size_t n = 5;
constexpr size_t k = 4;
constexpr size_t rank = 2;

q::Shape shape(size_t h, size_t w, Layout layout = Layout::row_major) {
  return {h, w, layout, {q::Format::f32}};
}

std::vector<float> data_for(size_t count, unsigned seed) {
  auto values = signal(count, seed);
  for (float& value : values) {
    value /= 16;
  }
  return values;
}

struct Model {
  std::vector<float> x = data_for(m * k, 1);
  std::vector<float> w = data_for(k * n, 2);
  std::vector<float> a = data_for(k * rank, 3);
  std::vector<float> b = data_for(rank * n, 4);
  std::vector<float> residual = data_for(m * n, 5);
  std::vector<float> gate = data_for(m * n, 6);
  std::vector<float> row_gain = data_for(m, 7);
  std::vector<float> row_bias = data_for(m, 8);
  std::vector<float> col_gain = data_for(n, 9);
  std::vector<float> col_bias = data_for(n, 10);
  std::vector<float> dy = data_for(m * n, 11);
  static constexpr float alpha = 0.875f;
  static constexpr float beta = -0.375f;
  static constexpr float weight = -0.5f;

  double loss(bool adapted, std::vector<float>* values = nullptr) const {
    double sum = 0;
    for (size_t i = 0; i < m; ++i) {
      for (size_t j = 0; j < n; ++j) {
        double product = 0;
        for (size_t d = 0; d < k; ++d) {
          double w_ij = w[d * n + j];
          if (adapted) {
            for (size_t r = 0; r < rank; ++r) {
              w_ij += weight * a[d * rank + r] * b[r * n + j];
            }
          }
          product += x[i * k + d] * w_ij;
        }
        size_t index = i * n + j;
        double z = (product * alpha * row_gain[i] + row_bias[i]) * col_gain[j] + col_bias[j]
                 + beta * residual[index];
        double y = z * std::erfc(-z / std::sqrt(2.0)) * 0.5 * gate[index];
        if (values) {
          values->push_back(static_cast<float>(y));
        }
        sum += y * dy[index];
      }
    }
    return sum;
  }

  void differentiate(bool adapted, std::vector<float>& parameters, const Pitched& gradient) {
    auto observed = gradient.packed().values();
    REQUIRE(observed.size() == parameters.size());
    for (size_t i = 0; i < parameters.size(); ++i) {
      float& value = parameters[i];
      float original = value;
      constexpr double h = 1.0 / 4096;
      value = original + h;
      double upper = loss(adapted);
      value = original - h;
      double lower = loss(adapted);
      value = original;
      NEAR(observed[i], (upper - lower) / (2 * h), 3e-7, 2e-5);
    }
  }
};

void integration(bool adapted) {
  Model reference;
  Pitched x(shape(m, k));
  Pitched w(shape(k, n, Layout::column_major));
  Pitched a(shape(k, rank));
  Pitched b(shape(rank, n));
  Pitched residual(shape(m, n));
  Pitched gate(shape(m, n));
  Pitched y(shape(m, n, Layout::column_major));
  Pitched saved(y.shape);
  Pitched projected(shape(m, rank));
  Pitched dy(y.shape);
  x.fill(reference.x);
  w.fill(reference.w);
  a.fill(reference.a);
  b.fill(reference.b);
  residual.fill(reference.residual);
  gate.fill(reference.gate);
  dy.fill(reference.dy);
  Layer layer;
  auto& op = layer.main;
  op.left = Operand::dense(x.tensor());
  op.right = Operand::dense(w.tensor());
  op.mode = Arithmetic::wide;
  op.output = y.output();
  op.saved = saved.output();
  op.epilogue.alpha = Model::alpha;
  op.epilogue.beta = Model::beta;
  op.epilogue.residual = residual.tensor();
  op.epilogue.gate = gate.tensor();
  op.epilogue.rows = {location(reference.row_gain), location(reference.row_bias)};
  op.epilogue.columns = {location(reference.col_gain), location(reference.col_bias)};
  op.epilogue.function.kind = d::Activation::gelu;
  if (adapted) {
    layer.factor = Operand::dense(a.tensor());
    op.adapter = {Operand::dense(projected.output()), Operand::dense(b.tensor()), Model::weight};
  }
  HostRunner runner(7);
  REQUIRE(layer.forward(runner) == Status::ok);
  REQUIRE(runner.completed() == (adapted ? 2u : 1u));
  REQUIRE(runner.metrics().elements == 2 * m * n + (adapted ? m * rank : 0));
  std::vector<float> values;
  reference.loss(adapted, &values);
  y.expect(values, 1e-7, 2e-6);
  Pitched dx(x.shape), dw(w.shape), da(a.shape), db(b.shape);
  Pitched dp(y.shape), d_projected(projected.shape), dz(y.shape), dg(y.shape), dr(y.shape);
  Pitched drow(shape(m, 1)), brow(drow.shape);
  Pitched dcol(shape(1, n)), bcol(dcol.shape);
  Gradients grad;
  grad.upstream = dy.tensor();
  grad.d_product = dp.output();
  grad.d_input = dx.output();
  grad.d_weight = dw.output();
  if (adapted) {
    grad.d_factor = da.output();
    grad.d_up = db.output();
    grad.d_projected = d_projected.output();
  }
  grad.d_preactivation = dz.output();
  grad.d_gate = dg.output();
  grad.d_residual = dr.output();
  grad.d_row_gain = drow.output();
  grad.d_row_bias = brow.output();
  grad.d_column_gain = dcol.output();
  grad.d_column_bias = bcol.output();
  REQUIRE(layer.backward(grad, runner) == Status::ok);
  REQUIRE(runner.completed() == (adapted ? 10u : 6u));
  REQUIRE(runner.last_step() == Step::d_input);
  reference.differentiate(adapted, reference.x, dx);
  reference.differentiate(adapted, reference.w, dw);
  reference.differentiate(adapted, reference.gate, dg);
  reference.differentiate(adapted, reference.residual, dr);
  reference.differentiate(adapted, reference.row_gain, drow);
  reference.differentiate(adapted, reference.row_bias, brow);
  reference.differentiate(adapted, reference.col_gain, dcol);
  reference.differentiate(adapted, reference.col_bias, bcol);
  if (adapted) {
    reference.differentiate(true, reference.a, da);
    reference.differentiate(true, reference.b, db);
    auto broken = grad;
    broken.d_projected = {};
    REQUIRE(layer.check_backward(broken) == Status::invalid_argument);
    broken = grad;
    broken.d_factor = broken.d_up;
    REQUIRE(layer.check_backward(broken) == Status::overlap);
  }
  Training request;
  request.layout = Layout::column_major;
  GradientPlan plan;
  REQUIRE(GradientPlan::make(layer, request, plan) == Status::ok);
  REQUIRE(plan.size() == (adapted ? 13u : 10u));
  std::vector<uint8_t> allocation(plan.bytes(), Pitched::guard);
  Gradients planned;
  REQUIRE(plan.bind(layer, dy.tensor(), location(allocation), planned) == Status::ok);
  HostRunner alternate(3);
  REQUIRE(layer.backward(planned, alternate) == Status::ok);
  auto verify = [&](Derivative field, const Pitched& expected) {
    size_t index;
    REQUIRE(plan.index(field, index) == Status::ok);
    const auto& record = plan.slots()[index];
    REQUIRE(record.offset % 64 == 0);
    Encoded result(record.shape);
    std::copy_n(allocation.data() + record.offset, result.data.size(), result.data.data());
    std::copy_n(allocation.data() + record.offset + result.data.size(),
                result.scales.size(), result.scales.data());
    Encoded oracle(record.shape);
    oracle.fill(expected.packed().values());
    REQUIRE(oracle.data == result.data && oracle.scales == result.scales);
  };
  verify(Derivative::weight, dw);
  verify(Derivative::input, dx);
  verify(Derivative::row_bias, brow);
  verify(Derivative::column_gain, dcol);
  Buffer short_buffer = location(allocation);
  --short_buffer.bytes;
  REQUIRE(plan.bind(layer, dy.tensor(), short_buffer, planned) == Status::insufficient_storage);
  request.storage = {q::Format::f16};
  GradientPlan with_bias;
  REQUIRE(GradientPlan::make(layer, request, with_bias) == Status::ok);
  Layer gains_only = layer;
  gains_only.main.epilogue.rows.bias = {};
  GradientPlan no_bias;
  REQUIRE(GradientPlan::make(gains_only, request, no_bias) == Status::ok);
  REQUIRE(with_bias.size() == no_bias.size());
  std::vector<uint8_t> scratch(std::max(with_bias.bytes(), no_bias.bytes()));
  REQUIRE(no_bias.bind(gains_only, dy.tensor(), location(scratch), planned) == Status::ok);
  REQUIRE(planned.d_row_bias.format == q::Format::f32);
  REQUIRE(with_bias.bind(layer, dy.tensor(), location(scratch), planned) == Status::ok);
  REQUIRE(planned.d_row_bias.format == q::Format::f16);
  REQUIRE(no_bias.bind(layer, dy.tensor(), location(scratch), planned) == Status::invalid_shape);
  REQUIRE(with_bias.bind(gains_only, dy.tensor(), location(scratch), planned) == Status::invalid_shape);
  request.weights = false;
  request.adapters = false;
  request.affine = false;
  request.storage = {q::Format::e2m3, q::Scaling::mx};
  REQUIRE(GradientPlan::make(layer, request, plan) == Status::ok);
  allocation.assign(plan.bytes(), Pitched::guard);
  REQUIRE(plan.bind(layer, dy.tensor(), location(allocation), planned) == Status::ok);
  REQUIRE(planned.d_preactivation.absent() && planned.d_factor.absent()
          && planned.d_weight.absent() && planned.d_up.absent());
  REQUIRE(planned.d_projected.absent() != adapted);
  REQUIRE(layer.backward(planned, alternate) == Status::ok);
  verify(Derivative::input, dx);
  verify(Derivative::residual, dr);
  Gradients rejected = grad;
  rejected.d_input = x.output();
  HostRunner empty(1);
  REQUIRE(layer.backward(rejected, empty) == Status::overlap);
  rejected = grad;
  rejected.d_weight = dx.output();
  rejected.d_input = {};
  REQUIRE(layer.backward(rejected, empty) == Status::invalid_shape);
  REQUIRE(empty.completed() == 0 && empty.metrics().elements == 0);
  HostRunner stopped(0);
  REQUIRE(layer.forward(stopped) == Status::invalid_shape);
  REQUIRE(stopped.completed() == 0 && stopped.status() == Status::invalid_shape);
  grad.d_row_gain = {};
  grad.d_column_gain = {};
  REQUIRE(layer.backward(grad, runner) == Status::ok);
  reference.differentiate(adapted, reference.row_bias, brow);
  reference.differentiate(adapted, reference.col_bias, bcol);
  op.saved = {};
  REQUIRE(layer.check_backward(grad) == Status::invalid_argument);
}

} // namespace

int main() {
  integration(false);
  integration(true);
  return check::done("linear layer gradient");
}
