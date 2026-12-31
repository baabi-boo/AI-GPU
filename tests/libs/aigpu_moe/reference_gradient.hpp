// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reference.hpp"
#include "aigpu_moe/feedback.hpp"
#include "aigpu_moe/gradient.hpp"

namespace moe_test {

inline std::vector<float> derivative(const Problem& sample, const std::vector<float>& dy,
                                     m::Regularization penalty) {
  auto reference = sample.reference();
  auto loss = [&](const std::vector<double>& logits) {
    Reference value(sample.spec);
    value.compute(logits, sample.correction, sample.enabled);
    REQUIRE(value.positions == reference.positions && value.choices == reference.choices);
    double sum = value.balance * penalty.balance + value.z * penalty.z;
    for (size_t i = 0; i < dy.size(); ++i) {
      sum += value.weights[i] * dy[i];
    }
    return sum;
  };
  std::vector<double> x(sample.logits.begin(), sample.logits.end());
  std::vector<float> expected;
  double h = 1e-5;
  for (double& v : x) {
    double base = v;
    v = base + h;
    double above = loss(x);
    v = base - h;
    double below = loss(x);
    v = base;
    expected.push_back((above - below) / (2 * h));
  }
  return expected;
}

template <typename Runner, typename Factory>
void check_gradient(Runner& runner, Factory make, const Problem& sample, m::Tape tape,
                    m::Regularization penalty, bool auxiliary_only = false) {
  auto spec = sample.spec;
  auto dw = make(q::Shape{spec.tokens, spec.top, columns, {q::Format::f16}});
  auto dx = make(q::Shape{spec.tokens, spec.experts, rows, {}});
  std::vector<float> upstream;
  Tensor weights;
  if (!auxiliary_only) {
    upstream = dw.fill(signal(spec.assignments(), 83));
    weights = dw.tensor();
  }
  m::RouterGradient operation{tape, weights, dx.output(), penalty};
  Metrics metrics;
  REQUIRE(runner.run(operation, metrics) == Status::ok);
  REQUIRE(metrics.elements == spec.scores());
  dx.expect(derivative(sample, upstream, penalty), 5e-6, 1e-4);
}

template <typename Runner, typename Factory>
void check_feedback(Runner& runner, Factory make, const Problem& sample, m::Tape tape) {
  auto spec = sample.spec;
  auto shape = q::Shape{1, spec.experts, rows, {}};
  auto bias = make(shape);
  auto history = make(shape);
  auto next = make(shape);
  auto state = make(shape);
  auto previous = history.fill(signal(spec.experts, 4));
  bias.fill(sample.correction);
  m::Control control{.02f, .05f, .3f, .6f, m::Response::proportional};
  m::Feedback op{tape, bias.tensor(), history.tensor(), next.output(), state.output(), control};
  Metrics metrics;
  REQUIRE(runner.run(op, metrics) == Status::ok);
  REQUIRE(metrics.elements == 2 * spec.experts);
  auto ref = sample.reference();
  std::vector<float> adjusted;
  std::vector<float> means;
  for (size_t i = 0; i < spec.experts; ++i) {
    double error = previous[i];
    double value = sample.correction[i];
    if (ref.active) {
      double observed = 1 - double(ref.loads[i]) * spec.experts / (ref.active * spec.top);
      error = observed + control.momentum * (previous[i] - observed);
      value += std::abs(error) > control.band ? control.rate * error : 0;
      value = std::clamp(value, -double(control.limit), double(control.limit));
    }
    means.push_back(error);
    adjusted.push_back(value);
  }
  next.expect(adjusted, 1e-7, 1e-6);
  state.expect(means, 1e-7, 1e-6);
}

} // namespace moe_test
