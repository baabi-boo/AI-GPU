// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/cross_entropy.hpp"
#include "tensor_fixture.hpp"

using namespace tensor_fixture;
using namespace aigpu::dnn;

namespace {

constexpr size_t m = 4;
constexpr size_t n = 7;
constexpr Layout rows = Layout::row_major;
constexpr Layout cols = Layout::column_major;
const q::Shape shape{m, n, rows, {q::Format::f32}};

struct Model {
  std::vector<float> x = signal(m * n, 1);
  std::vector<float> samples{0.5f, 2, 0, 1.5f};
  std::vector<float> coefficients{1.25f, 0.5f, 1.5f, 0, 2, 1, 0.25f};
  std::vector<uint32_t> labels{0, 2, 3, UINT32_MAX};
  std::vector<float> masses;
  static constexpr float smoothing = 0.125f;
  static constexpr float z_loss = 0.03125f;
  static constexpr float cap = 4;
  static constexpr float scale = 0.75f;

  explicit Model(bool dense) {
    if (dense) {
      masses.resize(m * n);
      for (size_t i = 0; i < masses.size(); ++i) {
        masses[i] = (i % 9) * 0.25f;
      }
    }
  }

  double loss(std::vector<float>* rows = nullptr, std::vector<float>* p = nullptr) const {
    double total = 0;
    for (size_t i = 0; i < m; ++i) {
      if (masses.empty() && labels[i] == UINT32_MAX) {
        continue;
      }
      double terms[n], weights[n];
      double denom = 0;
      double mass = 0;
      for (size_t j = 0; j < n; ++j) {
        size_t index = i * n + j;
        terms[j] = std::exp(cap * std::tanh(double(x[index]) * scale / cap));
        denom += terms[j];
        weights[j] = masses.empty() ? double(labels[i] == j) : masses[index];
        mass += weights[j];
      }
      double loss = z_loss * std::pow(std::log(denom), 2);
      for (size_t j = 0; j < n; ++j) {
        double probability = terms[j] / denom;
        double target = weights[j] / mass * (1.0 - smoothing) + double(smoothing) / n;
        loss -= target * coefficients[j] * std::log(probability);
        if (p) {
          p->at(i * n + j) = probability;
        }
      }
      total += samples[i] * loss;
      if (rows) {
        rows->at(i) = samples[i] * loss;
      }
    }
    return total;
  }

  void check() {
    Pitched raw(shape), output({m, 1, rows, {q::Format::f32}}), grad(shape), p(shape);
    Pitched dense({m, n, cols, {q::Format::f16}});
    raw.fill(x);
    std::vector<LossRecord> records(m);
    CrossEntropy op;
    op.logits.input = raw.tensor();
    op.logits.scale = scale;
    op.logits.cap = cap;
    op.targets.class_weights = location(coefficients);
    op.targets.sample_weights = location(samples);
    op.targets.z_loss = z_loss;
    op.targets.smoothing = smoothing;
    if (masses.empty()) {
      op.targets.classes = location(labels);
    } else {
      masses = dense.fill(masses);
      op.targets.mass = dense.tensor();
    }
    op.losses = output.output();
    op.d_input = grad.output();
    op.probabilities = p.output();
    op.evidence = location(records);
    Metrics metrics;
    REQUIRE(t::run_host(op, 9, metrics) == Status::ok);
    REQUIRE(metrics.elements == m + 2 * m * n);
    std::vector<float> expected(m), probabilities(m * n);
    double total = loss(&expected, &probabilities);
    output.expect(expected, 1e-6, 1e-6);
    p.expect(probabilities, 1e-7, 1e-6);
    auto gradients = grad.packed().values();
    for (size_t i = 0; i < x.size(); ++i) {
      float old = x[i];
      constexpr double h = 1.0 / 8192;
      x[i] = old + h;
      double upper = loss();
      x[i] = old - h;
      double lower = loss();
      x[i] = old;
      NEAR(gradients[i], (upper - lower) / (2 * h), 1e-6, 2e-6);
    }
    std::vector<LossSummary> aggregate(1);
    ReduceLoss reduce{location(records), location(aggregate), m, n};
    REQUIRE(t::run_host(reduce, 5, metrics) == Status::ok);
    const auto& report = aggregate[0];
    REQUIRE(report.ignored == (masses.empty() ? 1 : 0));
    REQUIRE(report.active + report.ignored == m);
    double denominator = masses.empty() ? 2.5 : 4;
    NEAR(report.loss(), total, 1e-12, 1e-12);
    NEAR(report.mean(), total / denominator, 1e-12, 1e-12);
    auto merged = report;
    REQUIRE(merged.merge(report) == Status::ok);
    REQUIRE(merged.active == 2 * report.active && merged.mean() == report.mean());
    MeanGradient average{grad.tensor(), p.output(), location(aggregate), -2};
    REQUIRE(t::run_host(average, 3, metrics) == Status::ok);
    for (auto& value : gradients) {
      value = value * -2 / denominator;
    }
    p.expect(gradients, 1e-7, 1e-6);
    records.at(1).row = 0;
    REQUIRE(t::run_host(reduce, 5, metrics) == Status::wrong_order);
    aggregate[0] = {};
    REQUIRE(t::run_host(average, 1, metrics) == Status::incomplete);
    coefficients[0] = -1;
    REQUIRE(t::run_host(op, 1, metrics) == Status::invalid_argument);
    coefficients[0] = 1;
    if (masses.empty()) {
      labels[1] = n;
      REQUIRE(t::run_host(op, 2, metrics) == Status::invalid_argument);
      std::fill(labels.begin(), labels.end(), UINT32_MAX);
      REQUIRE(t::run_host(op, 2, metrics) == Status::ok);
      grad.expect(std::vector<float>(m * n, 0));
      REQUIRE(t::run_host(reduce, 1, metrics) == Status::ok);
      REQUIRE(report.accuracy() == 0 && report.mean() == 0 && report.ignored == m);
    } else {
      std::fill(masses.begin(), masses.end(), 0);
      dense.fill(masses);
      REQUIRE(t::run_host(op, 1, metrics) == Status::invalid_argument);
      op.targets.classes = location(labels);
      REQUIRE(op.check() == Status::invalid_argument);
    }
  }
};

void confident_predictions() {
  Pitched x({2, 3, rows, {q::Format::f32}});
  x.fill({0, -40, -200, -81, 0, -80});
  Pitched output({2, 1, rows, {q::Format::f32}});
  Pitched dx(x.shape), dense(x.shape);
  std::vector<uint32_t> labels{0, 1};
  std::vector<float> weights{1e20f, 1e35f};
  CrossEntropy op;
  op.logits.input = x.tensor();
  op.targets.classes = location(labels);
  op.targets.sample_weights = location(weights);
  op.losses = output.output();
  op.d_input = dx.output();
  std::vector<LossRecord> reports(2);
  op.evidence = location(reports);
  auto verify = [&]() {
    Metrics metrics;
    REQUIRE(t::run_host(op, 1, metrics) == Status::ok);
    double a = std::exp(-40.0) * weights[0];
    double b = std::exp(-81.0) * weights[1];
    double c = std::exp(-80.0) * weights[1];
    NEAR(reports[0].entropy, a, 0, 1e-12);
    NEAR(reports[1].entropy, b + c, 0, 1e-12);
    output.expect({float(a), float(b + c)}, 0, 1e-6);
    dx.expect({float(-a), float(a), 0, float(b), float(-b - c), float(c)}, 0, 1e-6);
  };
  verify();
  dense.fill({2,0,0, 0,3,0});
  op.targets.classes = {};
  op.targets.mass = dense.tensor();
  verify();
}

void extreme_logits() {
  Pitched x({1, 3, rows, {q::Format::f32}});
  x.fill({100000, -100000, 100000});
  Pitched output({1, 1, rows, {q::Format::f32}});
  Pitched dx(x.shape);
  std::vector<uint32_t> label{1};
  CrossEntropy op;
  op.logits.input = x.tensor();
  op.targets.classes = location(label);
  op.losses = output.output();
  op.d_input = dx.output();
  Metrics metrics;
  REQUIRE(t::run_host(op, 1, metrics) == Status::ok);
  output.expect({static_cast<float>(200000 + std::log(2.0))});
  dx.expect({0.5, -1, 0.5});
  op.losses.data = dx.output().data;
  REQUIRE(op.check() == Status::overlap);
}

} // namespace

int main() {
  Model(false).check();
  Model(true).check();
  confident_predictions();
  extreme_logits();
  return check::done("fused cross entropy");
}
