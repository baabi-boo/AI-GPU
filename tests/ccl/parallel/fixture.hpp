// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../check.hpp"
#include <aigpu/ccl/mlp.hpp>

#include <algorithm>
#include <future>

namespace parallel {

using namespace aigpu::ccl;
using namespace std::chrono_literals;
using mlp::Config;
using mlp::Floats;
using mlp::Inputs;
using mlp::Model;
using mlp::Outputs;
using mlp::Placement;
using mlp::Strategy;
using transport::Communicator;
using suite::network;

constexpr std::uint32_t bit(std::size_t operand) {
  return 1u << operand;
}

constexpr auto mandatory = bit(AIGPU_FFN_X) | bit(AIGPU_FFN_GATE) | bit(AIGPU_FFN_DOWN);
constexpr auto owner_only = bit(AIGPU_FFN_DOWN_BIAS) | bit(AIGPU_FFN_RESIDUAL);
constexpr auto all = (1u << AIGPU_FFN_COUNT) - 1;

inline Config minimal() {
  Config shape{};
  shape.rows = 3;
  shape.input = 3;
  shape.hidden = 5;
  shape.output = 2;
  shape.alpha = 1;
  return shape;
}

inline Config training() {
  auto shape = minimal();
  shape.optional = all ^ mandatory;
  shape.gradients = all;
  shape.activation = AIGPU_FFN_SILU;
  shape.normalization = AIGPU_FFN_LAYER;
  shape.controls = AIGPU_FFN_HIDDEN_KEEP | AIGPU_FFN_OUTPUT_KEEP | AIGPU_FFN_ENABLED
                 | AIGPU_FFN_UNIT_OFFSET | AIGPU_FFN_CHECKPOINT;
  shape.epsilon = .15f;
  shape.alpha = -.625f;
  shape.beta = .25f;
  shape.silu_scale = 1.5f;
  shape.up_shift = .0625f;
  shape.hidden_multiplier = 1.25f;
  shape.output_multiplier = 1.5f;
  return shape;
}

inline Inputs generate(const Config& shape, std::uint32_t seed = 42) {
  auto values = [&](std::size_t elements) {
    Floats array(elements);
    for (auto& item : array) {
      seed = seed * 1664525u + 1013904223u;
      item = (int(seed % 127) - 63) / 128.f;
    }
    return array;
  };
  const auto d = shape.input;
  const auto h = shape.hidden;
  const auto t = shape.rows;
  const auto o = shape.output;
  std::size_t sizes[] = {t * d, h * d, h * d, o * h, h, h, o, d, d, t * o, o};
  Inputs input;
  for (std::size_t i = 0; i < AIGPU_FFN_COUNT; ++i) {
    if (bit(i) & (shape.optional | mandatory)) {
      input.operands[i] = values(sizes[i]);
    }
  }
  if (shape.gradients) {
    input.upstream = values(t * o);
  }
  if (shape.controls & AIGPU_FFN_HIDDEN_KEEP) {
    for (std::size_t i = 0; i < t * h; ++i) {
      input.hidden_keep.push_back(i % 5 != 2);
    }
  }
  if (shape.controls & AIGPU_FFN_OUTPUT_KEEP) {
    for (std::size_t i = 0; i < t * o; ++i) {
      input.output_keep.push_back(i % 4 != 1);
    }
  }
  if (shape.controls & AIGPU_FFN_ENABLED) {
    for (std::size_t i = 0; i < t; ++i) {
      input.enabled.push_back(i % 3 != 1);
    }
  }
  return input;
}

inline void close(double actual, double expected, double limit = 2e-6) {
  if (std::abs(actual - expected) > limit * (1 + std::abs(expected))) {
    std::fprintf(stderr, "mismatch %.13g vs %.13g limit %.5g\n", actual, expected, limit);
  }
  CHECK(std::isfinite(actual) && std::isfinite(expected));
  CHECK(std::abs(actual - expected) <= limit * (1 + std::abs(expected)));
}

inline void close(const Floats& actual, const Floats& expected) {
  CHECK(actual.size() == expected.size());
  for (std::size_t i = 0; i < actual.size(); ++i) {
    close(actual[i], expected[i]);
  }
}

inline void close(const Outputs& actual, const Outputs& expected) {
  close(actual.result, expected.result);
  for (std::size_t i = 0; i < AIGPU_FFN_COUNT; ++i) {
    close(actual.gradients[i], expected.gradients[i]);
  }
}

inline void report(const Model& model, Rank rank, std::uint64_t tag,
                   std::uint64_t before, const mlp::Report& report) {
  const auto plan = model.program();
  const auto estimate = plan.tensor().plan().estimate();
  const auto chunk = model.strategy().comparison_bytes;
  std::size_t expected = 1;
  for (std::size_t i = 0; i < mlp::source_count; ++i) {
    const auto field = model.source(rank, i);
    if (field.placement == Placement::replicated) {
      expected += (field.bytes() + chunk - 1) / chunk;
    }
  }
  const auto& agreement = report.agreement;
  CHECK(agreement.manifest_bytes >= sizeof(Config));
  CHECK(agreement.rounds == expected);
  CHECK(agreement.replicated_bytes == model.replicated_bytes());
  CHECK(!agreement.traffic.sent_payload && !agreement.traffic.received_payload);
  if (model.ranks() > 1) {
    CHECK(agreement.traffic.sent_bytes && agreement.traffic.received_bytes);
  }
  CHECK(report.reduction.tag == tag);
  CHECK(report.reduction.sequence == before + expected + 1);
  CHECK(report.global.transfers == estimate.transfers);
  CHECK(report.global.payload_bytes == estimate.payload_bytes);
  CHECK(report.global.combined_elements == (model.ranks() - 1) * model.reduction_elements());
  CHECK(!report.global.saturated_elements);
  CHECK(report.elapsed_ns >= report.reduction.elapsed_ns);
}

inline std::vector<Outputs> evaluate(const Model& model, const Inputs& inputs) {
  const auto shards = model.split(inputs);
  const auto group = Communicator::local(model.ranks(), 225);
  std::vector<std::future<Outputs>> jobs;
  for (Rank rank = 0; rank < model.ranks(); ++rank) {
    jobs.push_back(std::async(std::launch::async, [&, rank] {
      auto result = model.host(group[rank], shards[rank], {378, 45s}, rank + 1);
      report(model, rank, 378, 0, result.report);
      return std::move(result.tensors);
    }));
  }
  std::vector<Outputs> outputs;
  for (auto& job : jobs) {
    outputs.push_back(job.get());
  }
  return outputs;
}

} // namespace parallel
