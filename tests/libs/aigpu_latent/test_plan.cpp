// SPDX-License-Identifier: Apache-2.0

#include "reference.hpp"

using namespace latent_test;

static void dimensions() {
  auto example = small(false);
  auto spec = example.spec;
  REQUIRE(spec.projection_rows() == 8 && spec.group_rows() == 4);
  REQUIRE(spec.projection_row(1, true, 1) == 7);
  REQUIRE(spec.compact().width == 5 && spec.compact().values == 3);
  REQUIRE(spec.storage().kv_heads == 1 && spec.storage().values == 2);
  auto bad = spec;
  bad.rotary = 4;
  REQUIRE(bad.check() == Status::invalid_shape);
  bad = spec;
  bad.rank = UINT32_MAX;
  REQUIRE(bad.check() == Status::overflow);
  bad = spec;
  bad.grid.values = UINT32_MAX;
  REQUIRE(bad.check() == Status::overflow);
  auto model = latent_test::Features(example);
  Rules rules = model.input().rules;
  Rules compact;
  REQUIRE(spec.absorb(rules, compact) == Status::ok);
  REQUIRE(compact.rotary.first_feature == 3 && compact.rotary.features == 2);
  ++rules.batch.grid.values;
  REQUIRE(spec.absorb(rules, compact) == Status::invalid_shape);
  rules = model.input().rules;
  rules.rotary.first_feature = 1;
  REQUIRE(spec.absorb(rules, compact) == Status::invalid_shape);
}

static void budgets(l::Mode mode, bool training, Policy strategy) {
  l::Contract spec{{2, 7, 19, 4, 2, 9, 6}, 13, 4};
  l::Encoding encoding{formats[11], formats[16], formats[2], formats[3]};
  l::Plan plan;
  l::HostMemory memory;
  REQUIRE(!plan.ready() && memory.allocate(plan) == Status::invalid_argument);
  Budget requested{123, strategy == Policy::direct ? 1u : 3u, SIZE_MAX, strategy, training, training};
  REQUIRE(l::Plan::choose(spec, requested, mode, encoding, plan) == Status::ok);
  REQUIRE(plan.ready() && plan.mode() == mode && plan.training() == training);
  REQUIRE(plan.contract().matches(spec.grid));
  REQUIRE(plan.work() > plan.projected_work() && plan.projected_work() > 0);
  REQUIRE(plan.bytes() == plan.tensor_bytes() + plan.attention().bytes());
  REQUIRE(memory.allocate(plan) == Status::ok);
  REQUIRE(bool(memory.split()) == (strategy == Policy::split));
  l::Segment segment;
  REQUIRE(plan.segment(l::Slot::count, segment) == Status::invalid_argument);
  size_t position = 0;
  for (size_t i = 0; i < static_cast<size_t>(l::Slot::count); ++i) {
    REQUIRE(plan.segment(static_cast<l::Slot>(i), segment) == Status::ok);
    bool enabled = training || (mode == l::Mode::expanded ? i >= 2 && i < 4 : i < 2);
    REQUIRE(segment.enabled() == enabled);
    if (enabled) {
      REQUIRE(segment.first == position);
      q::Capacity size;
      REQUIRE(q::storage_for(segment.shape, size) == Status::ok);
      REQUIRE(segment.data == size.data_bytes && segment.scales == size.scale_bytes);
      position += segment.data + segment.scales;
    }
  }
  REQUIRE(position == plan.tensor_bytes());
  l::Plan limited;
  requested.bytes = plan.bytes() - 1;
  REQUIRE(l::Plan::choose(spec, requested, mode, encoding, limited) == Status::insufficient_storage);
  REQUIRE(!limited.ready());
  ++requested.bytes;
  REQUIRE(l::Plan::choose(spec, requested, mode, encoding, limited) == Status::ok);
  std::vector<uint8_t> bytes(plan.tensor_bytes());
  auto region = location(bytes);
  auto tape = memory.views().tape.attention;
  l::Storage slots;
  REQUIRE(plan.bind(region, tape, slots) == Status::ok);
  --region.bytes;
  REQUIRE(plan.bind(region, tape, slots) == Status::insufficient_storage);
  ++region.bytes;
  tape.state = region;
  REQUIRE(plan.bind(region, tape, slots) == (training ? Status::overlap : Status::invalid_argument));
  auto moved = std::move(memory);
  REQUIRE(!memory.split());
  REQUIRE(memory.views().tape.memory.absorbed.absent());
  REQUIRE(bool(moved.split()) == (strategy == Policy::split));
}

static void select() {
  Budget budget{128, 8, SIZE_MAX, Policy::automatic};
  for (uint32_t queries : {1, 64}) {
    for (uint32_t rank : {4, 512}) {
      l::Contract spec{{2, queries, 4096, 32, 8, 96, 64}, rank, 32};
      l::Plan automatic;
      l::Plan compact;
      l::Plan expanded;
      REQUIRE(l::Plan::choose(spec, budget, l::Mode::automatic, {}, automatic) == Status::ok);
      REQUIRE(l::Plan::choose(spec, budget, l::Mode::absorbed, {}, compact) == Status::ok);
      REQUIRE(l::Plan::choose(spec, budget, l::Mode::expanded, {}, expanded) == Status::ok);
      REQUIRE(automatic.work() == std::min(expanded.work(), compact.work()));
      REQUIRE(compact.tensor_bytes() < expanded.tensor_bytes());
      auto tight = budget;
      tight.bytes = compact.tensor_bytes();
      REQUIRE(l::Plan::choose(spec, tight, l::Mode::automatic, {}, automatic) == Status::ok);
      REQUIRE(automatic.mode() == l::Mode::absorbed && automatic.attention().parts() == 1);
      tight.training = true;
      REQUIRE(l::Plan::choose(spec, tight, l::Mode::expanded, {}, automatic) == Status::unsupported);
      REQUIRE(automatic.mode() == l::Mode::absorbed);
    }
  }
  auto example = small(true);
  l::Plan plan;
  budget.training = true;
  REQUIRE(l::Plan::choose(example.spec, budget, l::Mode::automatic, {}, plan) == Status::ok);
  REQUIRE(plan.mode() == l::Mode::absorbed);
  budget.workers = 0;
  REQUIRE(l::Plan::choose(example.spec, budget, l::Mode::automatic, {}, plan) == Status::invalid_argument);
}

int main() {
  dimensions();
  select();
  for (Policy policy : {Policy::direct, Policy::split}) {
    budgets(l::Mode::absorbed, false, policy);
    budgets(l::Mode::absorbed, true, policy);
    budgets(l::Mode::expanded, false, policy);
  }
  return check::done("latent layout and budgets");
}
