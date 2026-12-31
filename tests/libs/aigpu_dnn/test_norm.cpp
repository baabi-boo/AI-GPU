// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/cooperative.hpp"
#include "tensor_fixture.hpp"

using namespace tensor_fixture;
using namespace aigpu::dnn;

namespace {

constexpr Layout by_row = Layout::row_major;
constexpr Layout by_column = Layout::column_major;

struct Model {
  static constexpr size_t rows = 3;
  static constexpr size_t cols = 7;
  static constexpr size_t cells = rows * cols;
  static constexpr float alpha = 0.5f;
  static constexpr float beta = -0.125f;
  static constexpr float eps = 0.0625f;
  Normalize operation;
  std::vector<float> x = signal(cells, 1);
  std::vector<float> residual = signal(cells, 2);
  std::vector<float> gate = signal(cells, 3);
  std::vector<float> gain = signal(cols, 4);
  std::vector<float> bias = signal(cols, 5);
  std::vector<float> before = signal(cols, 6);
  std::vector<float> upstream = signal(cells, 7);
  std::vector<float> extra = signal(cells, 8);
  std::vector<Segment> segments{{1, 5}, {0, 7}, {0, 0}};

  double loss(std::vector<float>* result = nullptr, std::vector<float>* raw = nullptr) const {
    double total = 0;
    const auto& norm = operation.norm;
    for (size_t row = 0; row < rows; ++row) {
      size_t offset = 0;
      for (size_t group = 0; group < norm.groups; ++group) {
        size_t end = offset + cols / norm.groups + (group < cols % norm.groups);
        std::vector<double> values;
        std::vector<size_t> active;
        double center = 0;
        for (size_t j = offset; j < end; ++j) {
          if (j < segments[row].first || j >= segments[row].first + segments[row].count) {
            continue;
          }
          size_t i = row * cols + j;
          double value = alpha * x[i] + beta * residual[i] + before[j];
          values.push_back(value);
          active.push_back(i);
          center += value;
        }
        offset = end;
        if (values.empty()) {
          continue;
        }
        center = norm.kind == Normalization::rms ? 0 : center / values.size();
        double variance = 0;
        for (double value : values) {
          variance += std::pow(value - center, 2.0) / values.size();
        }
        for (size_t j = 0; j < values.size(); ++j) {
          size_t i = active[j];
          double z = (values[j] - center) / std::sqrt(variance + eps);
          double g = gain[i % cols] + (norm.gain == Gain::unit_offset ? 1 : 0);
          double y = (z * g + bias[i % cols]) * gate[i];
          total += y * upstream[i] + extra[i] * values[j];
          if (result) {
            (*result)[i] = static_cast<float>(y);
            (*raw)[i] = static_cast<float>(values[j]);
          }
        }
      }
    }
    return total;
  }

  void differentiate(std::vector<float>& parameters, const std::vector<float>& observed) {
    REQUIRE(parameters.size() == observed.size());
    constexpr float h = 1.0f / 32768;
    for (size_t i = 0; i < parameters.size(); ++i) {
      float original = parameters[i];
      parameters[i] = original + h;
      double upper = loss();
      parameters[i] = original - h;
      double lower = loss();
      parameters[i] = original;
      NEAR(observed[i], (upper - lower) / (2 * h), 3e-5, 1e-5);
    }
  }

  void check(Normalization kind, Gain mode, uint32_t groups) {
    q::Shape shape{rows, cols, by_row, {q::Format::f32}};
    Pitched input({rows, cols, by_column, {q::Format::f16}});
    Pitched r(shape), g(shape), y(shape), saved(shape), dy(shape), add(shape);
    x = input.fill(x);
    r.fill(residual);
    g.fill(gate);
    dy.fill(upstream);
    add.fill(extra);
    auto& norm = operation.norm;
    norm.input = input.tensor();
    norm.residual = r.tensor();
    norm.gate = g.tensor();
    norm.domain.segments = location(segments);
    norm.affine = {location(gain), location(bias)};
    norm.pre_bias = location(before);
    norm.alpha = alpha;
    norm.beta = beta;
    norm.epsilon = eps;
    norm.groups = groups;
    norm.kind = kind;
    norm.gain = mode;
    std::vector<NormRecord> states(rows * groups);
    size_t bytes;
    REQUIRE(norm.state_bytes(bytes) == Status::ok && bytes == states.size() * sizeof(NormRecord));
    operation.state = location(states);
    operation.output = y.output();
    operation.pre_norm = saved.output();
    Metrics metrics;
    REQUIRE(t::run_host(operation, 8, metrics) == Status::ok);
    REQUIRE(metrics.elements == 2 * cells);
    std::vector<float> result(cells), raw(cells);
    loss(&result, &raw);
    y.expect(result, 1e-6, 2e-6);
    saved.expect(raw);
    Pitched dx(shape), dr(shape), dg(shape), du(shape);
    NormDerivative source{norm, dy.tensor(), operation.state};
    NormalizeBackward back{source, add.tensor(), dx.output(), dr.output(), dg.output(), du.output()};
    REQUIRE(t::run_host(back, 3, metrics) == Status::ok);
    REQUIRE(metrics.elements == 4 * cells);
    differentiate(x, dx.packed().values());
    differentiate(residual, dr.packed().values());
    differentiate(gate, dg.packed().values());
    auto sums = du.packed().values();
    std::vector<float> derivative(cols);
    for (size_t i = 0; i < sums.size(); ++i) {
      derivative[i % cols] += sums[i];
    }
    differentiate(before, derivative);
    Pitched dw({1, cols, by_column, {q::Format::f32}});
    Pitched db(dw.shape);
    NormParameters parameters{source, dw.output(), db.output()};
    REQUIRE(t::run_host(parameters, 5, metrics) == Status::ok);
    differentiate(gain, dw.packed().values());
    differentiate(bias, db.packed().values());
    auto original = dx.data;
    WarpNormalizeBackward team{back, 8};
    REQUIRE(team.check() == (groups == 1 ? Status::ok : Status::unsupported));
    if (groups == 1) {
      auto d_residual = dr.packed().values();
      auto d_gate = dg.packed().values();
      auto d_input = dx.packed().values();
      for (uint32_t lanes : {1u, 2u, 4u, 8u, 16u, 32u}) {
        team.width = lanes;
        REQUIRE(t::run_host(team, lanes * 2, metrics) == Status::ok);
        REQUIRE(metrics.elements == 4 * cells);
        dx.expect(d_input, 1e-6, 1e-6);
        dr.expect(d_residual, 1e-6, 1e-6);
        dg.expect(d_gate, 1e-6, 1e-6);
        du.expect(sums, 1e-6, 1e-6);
      }
      team.operation.source.state = {};
      REQUIRE(team.check() == Status::unsupported);
      team.operation = back;
    }
    back.source.state = {};
    REQUIRE(t::run_host(back, 9, metrics) == Status::ok);
    REQUIRE(dx.data == original);
    back.source.state = location(states);
    states[0].row = 1;
    REQUIRE(t::run_host(back, 9, metrics) == Status::wrong_order);
    if (groups == 1) {
      REQUIRE(t::run_host(team, team.width, metrics) == Status::wrong_order);
    }
    states[0].row = 0;
    states[0].inverse = NAN;
    REQUIRE(t::run_host(back, 1, metrics) == Status::malformed);
    back.d_input = back.d_sum;
    REQUIRE(back.check() == Status::overlap);
    WarpNormalize warp{operation, 8};
    REQUIRE(warp.check() == (groups == 1 ? Status::ok : Status::unsupported));
    if (groups == 1) {
      REQUIRE(t::run_host(warp, 16, metrics) == Status::ok);
      y.expect(result, 1e-6, 2e-6);
    }
  }
};

void packed() {
  constexpr size_t width = 67;
  std::vector<float> base = signal(2 * width);
  std::fill_n(base.begin(), width, 5.25f);
  for (auto spec : formats) {
    Pitched input({2, width, by_row, {q::Format::f16}});
    auto values = input.fill(base);
    Pitched result({2, width, by_row, spec});
    Normalize op;
    op.norm.input = input.tensor();
    op.output = result.output();
    for (uint32_t groups : {1, 2, 7, 67}) {
      op.norm.groups = groups;
      Metrics metrics;
      REQUIRE(t::run_host(op, 3, metrics) == Status::ok);
      std::vector<float> expected(values.size());
      for (size_t row = 0; row < 2; ++row) {
        size_t k = row * width;
        for (size_t group = 0; group < groups; ++group) {
          size_t count = width / groups + (group < width % groups);
          double mean = 0;
          double squares = 0;
          for (size_t j = k; j < k + count; ++j) {
            mean += values[j];
            squares += static_cast<double>(values[j]) * values[j];
            REQUIRE(op.norm.group_at(j - row * width) == group);
          }
          mean /= count;
          double inverse = 1 / std::sqrt(squares / count - mean * mean + op.norm.epsilon);
          for (size_t j = k; j < k + count; ++j) {
            expected[j] = static_cast<float>((values[j] - mean) * inverse);
          }
          k += count;
        }
      }
      Encoded encoded(result.shape);
      encoded.fill(expected);
      result.expect(encoded.values(), 1e-6, 1e-6);
      if (groups == 1) {
        for (uint32_t size : {1, 2, 4, 8, 16, 32}) {
          REQUIRE(t::run_host(WarpNormalize{op, size}, size * 2, metrics) == Status::ok);
          result.expect(encoded.values(), 1e-6, 1e-6);
        }
      }
    }
    op.norm.groups = 0;
    REQUIRE(op.check() == Status::invalid_shape);
    op.norm.groups = 1;
    op.norm.epsilon = -1;
    REQUIRE(op.check() == Status::invalid_argument);
  }
}

} // namespace

int main() {
  for (Normalization kind : {Normalization::layer, Normalization::rms}) {
    for (Gain gain : {Gain::direct, Gain::unit_offset}) {
      for (uint32_t groups : {1, 2, 4}) {
        Model{}.check(kind, gain, groups);
      }
    }
  }
  packed();
  return check::done("fused normalization");
}
