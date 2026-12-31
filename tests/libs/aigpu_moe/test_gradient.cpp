// SPDX-License-Identifier: Apache-2.0

#include "reference_sequence.hpp"

using namespace moe_test;

static Pitched make(q::Shape shape) {
  return Pitched(shape);
}

static void derivatives() {
  m::HostStorage storage;
  m::Host runner{19};
  for (Scoring scoring : {Scoring::sigmoid, Scoring::softmax}) {
    for (Normalize norm : {Normalize::off, Normalize::selected, Normalize::accepted}) {
      for (Priority priority : {Priority::token, Priority::probability, Priority::choice}) {
        Problem sample({7, 8, 3, 2, 1, 2, 3, 1.4f, scoring, Grouping::maximum, norm, priority}, 2);
        sample.enabled = {0, 1, 1, 1, 1, 1, 0};
        auto tape = sample.solve(storage).tape;
        check_gradient(runner, make, sample, tape, {});
        check_gradient(runner, make, sample, tape, {.3f, .07f});
        check_gradient(runner, make, sample, tape, {.9f, 0}, true);
        check_gradient(runner, make, sample, tape, {0, .1f}, true);
      }
    }
  }
  auto biased = example();
  auto tape = biased.solve(storage).tape;
  check_gradient(runner, make, biased, tape, {.2f, .03f});
  check_feedback(runner, make, biased, tape);
  biased.enabled.assign(biased.spec.tokens, 0);
  tape = biased.solve(storage).tape;
  check_gradient(runner, make, biased, tape, {.3f, .9f});
  check_feedback(runner, make, biased, tape);
}

static void tails() {
  Problem sample({1, 2, 2});
  sample.logits = {0, -40};
  m::HostStorage storage;
  m::Host runner;
  auto tape = sample.solve(storage).tape;
  Pitched gradient({1, 2, rows, {}}), result({1, 2, rows, {}});
  gradient.fill({1e20f, 0});
  Metrics metrics;
  m::RouterGradient op{tape, gradient.tensor(), result.output(), {}};
  REQUIRE(runner.run(op, metrics) == Status::ok);
  float derivative = 1e20 * std::exp(-40.);
  result.expect({derivative, -derivative}, 1e-4);
  m::Regularization penalty{0, 1e20f};
  m::RouterGradient z_only{tape, {}, result.output(), penalty};
  REQUIRE(runner.run(z_only, metrics) == Status::ok);
  double tail = std::exp(-40.);
  double z = std::log1p(tail);
  double peak = 2 * double(penalty.z) * z / (1 + tail);
  auto dx = result.packed().values();
  NEAR(dx[0], peak, 0, 2e-7);
  NEAR(dx[1], peak * tail, 0, 2e-7);
  auto summary = tape.map.summary.as<const m::Summary>()[0];
  NEAR(penalty.loss(summary), double(penalty.z) * z * z, 0, 1e-12);
  sample.spec.scoring = Scoring::sigmoid;
  sample.spec.normalize = Normalize::off;
  sample.logits = {40, -40};
  op.tape = sample.solve(storage).tape;
  gradient.fill({1e20f, 1e20f});
  REQUIRE(runner.run(op, metrics) == Status::ok);
  result.expect({derivative, derivative}, 1e-4);
  op.upstream = {};
  REQUIRE(op.check() == Status::invalid_argument);
  op.regularization = {-.1f, 0};
  REQUIRE(op.check() == Status::invalid_argument);
  op.regularization = {0, INFINITY};
  REQUIRE(op.check() == Status::nonfinite);
}

static void bias_update() {
  auto sample = example();
  m::HostStorage storage;
  auto tape = sample.solve(storage).tape;
  auto spec = sample.spec;
  Pitched bias({1, spec.experts, columns, {}});
  Pitched next({1, spec.experts, columns, {}});
  bias.fill(sample.correction);
  m::Feedback op{tape, bias.tensor(), {}, next.output(), {}, {}};
  m::Host runner{3};
  Metrics metrics;
  REQUIRE(runner.run(op, metrics) == Status::ok);
  auto reference = sample.reference();
  auto expected = sample.correction;
  for (size_t i = 0; i < spec.experts; ++i) {
    auto scaled = reference.loads[i] * spec.experts;
    auto total = reference.active * spec.top;
    expected[i] += scaled == total ? 0 : scaled > total ? -.001f : .001f;
  }
  next.expect(expected, 1e-7);
  op.control.momentum = .8f;
  REQUIRE(op.check() == Status::invalid_argument);
  op.next_history = next.output();
  REQUIRE(op.check() == Status::overlap);
  op.control.momentum = 1;
  REQUIRE(op.check() == Status::invalid_argument);
  op.control.rate = INFINITY;
  REQUIRE(op.check() == Status::nonfinite);
}

static void local_objectives() {
  m::Host runner{5};
  m::HostStorage storage;
  for (auto sample : {example(), Problem(Spec{6, 7, 3, 1, 1, 2})}) {
    auto tape = sample.solve(storage).tape;
    for (auto batches : {Sequences{{0, 1, 2, 2, 4, 6}, {1, 2, 1, 0, 3}},
                         Sequences{{0, 2, 3, 5, 6}, {}},
                         Sequences{{0, 4, 6}, {0, 0}}}) {
      m::Local local;
      size_t bytes;
      REQUIRE(m::Local::capacity(sample.spec, batches.count(), bytes) == Status::ok);
      std::vector<uint64_t> memory(bytes / 8);
      REQUIRE(m::Local::bind(tape, batches.count(), location(memory), local) == Status::ok);
      check_sequences(runner, make, sample, tape, batches, batches.view(), local);
      batches.compare(sample, local.objective.as<const m::Objective>()[0]);
      auto& item = local.summaries.as<m::SequenceSummary>()[0];
      ++item.epoch;
      Metrics metrics;
      REQUIRE(runner.run(m::SequenceReduce{tape, local}, metrics) == Status::wrong_order);
      batches.offsets[1] = 7;
      REQUIRE(runner.run(m::Measure{tape, batches.view(), local}, metrics) == Status::malformed);
      auto short_storage = location(memory);
      --short_storage.bytes;
      REQUIRE(m::Local::bind(tape, batches.count(), short_storage, local)
              == Status::insufficient_storage);
    }
  }
}

int main() {
  local_objectives();
  derivatives();
  tails();
  bias_update();
  return check::done("gating derivatives and load feedback");
}
