// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reference_gradient.hpp"
#include "aigpu_moe/sequence_loss.hpp"

namespace moe_test {

struct Sequences {
  std::vector<uint32_t> offsets;
  std::vector<float> weights;

  uint32_t count() const {
    return offsets.size() - 1;
  }

  m::Sequences view() {
    return {location(offsets), location(weights), count()};
  }

  m::Objective expected(const Problem& sample, const std::vector<double>& logits) const {
    m::Objective result{};
    auto spec = sample.spec;
    for (size_t i = 0; i < count(); ++i) {
      double weight = weights.empty() ? 1 : weights[i];
      std::vector<uint8_t> mask(spec.tokens);
      for (size_t j = offsets[i]; j < offsets[i + 1]; ++j) {
        mask[j] = sample.enabled.empty() || sample.enabled[j];
      }
      Reference reference(spec);
      reference.compute(logits, sample.correction, mask);
      if (reference.active && weight) {
        ++result.contributing;
        result.weight += weight;
        result.balance += weight * reference.balance;
        result.z_loss += weight * reference.z;
        result.entropy += weight * reference.entropy;
      }
    }
    if (result.weight) {
      result.balance /= result.weight;
      result.z_loss /= result.weight;
      result.entropy /= result.weight;
    }
    return result;
  }

  void compare(const Problem& sample, const m::Objective& result) const {
    auto expected_result = expected(sample, {sample.logits.begin(), sample.logits.end()});
    REQUIRE(result.check(sample.spec, count()) == Status::ok);
    REQUIRE(result.contributing == expected_result.contributing);
    NEAR(result.weight, expected_result.weight, 1e-10, 1e-10);
    NEAR(result.balance, expected_result.balance, 1e-10, 1e-10);
    NEAR(result.z_loss, expected_result.z_loss, 1e-10, 1e-10);
    NEAR(result.entropy, expected_result.entropy, 1e-10, 1e-10);
  }

  std::vector<float> pullback(const Problem& sample, m::Regularization penalty) const {
    std::vector<double> logits(sample.logits.begin(), sample.logits.end());
    std::vector<float> result;
    for (double& x : logits) {
      double old = x;
      x = old + 1e-5;
      double above = penalty.loss(expected(sample, logits));
      x = old - 1e-5;
      double below = penalty.loss(expected(sample, logits));
      x = old;
      result.push_back((above - below) / 2e-5);
    }
    return result;
  }
};

template <typename Runner, typename Factory>
void check_sequences(Runner& runner, Factory make, const Problem& sample, m::Tape tape,
                     const Sequences& reference, m::Sequences sequences, m::Local local) {
  Metrics metrics;
  REQUIRE(runner.run(m::Measure{tape, sequences, local}, metrics) == Status::ok);
  REQUIRE(runner.run(m::SequenceReduce{tape, local}, metrics) == Status::ok);
  auto dx = make(q::Shape{sample.spec.tokens, sample.spec.experts, rows, {}});
  m::Regularization penalty{.8f, .2f};
  m::RouterGradient operation{tape, {}, dx.output(), penalty, local};
  REQUIRE(runner.run(operation, metrics) == Status::ok);
  dx.expect(reference.pullback(sample, penalty), 2e-6, 1e-5);
}

} // namespace moe_test
