// SPDX-License-Identifier: Apache-2.0

#include "reference.hpp"
#include "aigpu_moe/gradient.hpp"

using namespace moe_test;

static void constraints() {
  auto sample = example();
  auto spec = sample.spec;
  auto bad = spec;
  bad.groups = 3;
  REQUIRE(bad.check() == Status::invalid_shape);
  bad = spec;
  bad.top = 5;
  REQUIRE(bad.check() == Status::invalid_shape);
  bad = spec;
  bad.scoring = Scoring::softmax;
  REQUIRE(bad.check() == Status::invalid_argument);
  bad = spec;
  bad.priority = static_cast<Priority>(7);
  REQUIRE(bad.check() == Status::unsupported);
  bad = spec;
  bad.alignment = UINT32_MAX;
  REQUIRE(bad.check() == Status::overflow);
  bad = spec;
  bad.epoch = 0;
  REQUIRE(bad.check() == Status::invalid_argument);
  bad = spec;
  bad.scale = NAN;
  REQUIRE(bad.check() == Status::nonfinite);
  bad = spec;
  bad.tokens = UINT32_MAX;
  REQUIRE(bad.check() == Status::overflow);
  uint32_t capacity;
  REQUIRE(m::capacity_factor(spec, 5, 4, 1, capacity) == Status::ok);
  REQUIRE(capacity == 3);
  REQUIRE(m::capacity_factor(spec, 1, 0, 1, capacity) == Status::invalid_argument);
  REQUIRE(m::capacity_factor(spec, UINT32_MAX, 1, 0, capacity) == Status::ok);
  REQUIRE(capacity == spec.tokens);
  REQUIRE(m::capacity_factor(spec, 1, UINT32_MAX, 2, capacity) == Status::ok);
  REQUIRE(capacity == 2);
  REQUIRE(m::capacity_factor(spec, 1, UINT32_MAX, 9, capacity) == Status::invalid_argument);
}

static void plans() {
  m::Plan plan;
  m::HostStorage owner;
  auto sample = example();
  auto spec = sample.spec;
  REQUIRE(owner.allocate(plan) == Status::invalid_argument);
  REQUIRE(m::Plan::build({UINT32_MAX, UINT32_MAX, 1}, SIZE_MAX, plan) == Status::overflow);
  REQUIRE(!plan.ready());
  REQUIRE(m::Plan::build(spec, SIZE_MAX, plan) == Status::ok);
  m::Size size = plan.size();
  REQUIRE(size.total == size.map + size.tape + size.scratch);
  REQUIRE(size.total % 8 == 0);
  REQUIRE(m::Plan::build(spec, size.total - 1, plan) == Status::insufficient_storage);
  REQUIRE(plan.ready() && plan.size().total == size.total);
  REQUIRE(owner.allocate(plan) == Status::ok);
  auto storage = std::move(owner);
  REQUIRE(storage.size().total == plan.size().total);
  REQUIRE(owner.allocation().absent() && owner.workspace().tape.bids.absent());
  m::Map map;
  m::Tape tape;
  m::Workspace workspace;
  Buffer region = storage.allocation();
  ++region.address;
  REQUIRE(plan.bind(region, map) == Status::misaligned);
  --region.address;
  --region.bytes;
  REQUIRE(plan.bind(region, workspace) == Status::insufficient_storage);
  region.bytes = size.map + size.tape;
  REQUIRE(plan.bind(region, tape) == Status::ok);
  --region.bytes;
  REQUIRE(plan.bind(region, tape) == Status::insufficient_storage);
  region.bytes = size.map;
  REQUIRE(plan.bind(region, map) == Status::ok);
  --region.bytes;
  REQUIRE(plan.bind(region, map) == Status::insufficient_storage);
  auto layout = storage.workspace();
  REQUIRE(layout.check() == Status::ok);
  auto duplicate = layout;
  duplicate.orders = layout.tape.bids;
  REQUIRE(duplicate.check() == Status::overlap);
  duplicate = layout;
  duplicate.tape.map.ranges = layout.tape.map.assignments;
  REQUIRE(duplicate.check() == Status::overlap);
  duplicate = layout;
  duplicate.tape.loads = layout.tape.map.assignments;
  REQUIRE(duplicate.check() == Status::overlap);
  auto inputs = sample.inputs();
  bool active = false;
  REQUIRE(inputs.active(spec.tokens, active) == Status::invalid_argument);
  --inputs.enabled.bytes;
  REQUIRE(inputs.active(0, active) == Status::insufficient_storage);
  inputs.enabled = {};
  REQUIRE(inputs.active(spec.tokens, active) == Status::invalid_argument);
  REQUIRE(inputs.active(spec.tokens - 1, active) == Status::ok && active);
  inputs.logits.data = layout.tape.bids;
  m::Host runner;
  auto report = m::Routing{inputs, layout}.run(runner);
  REQUIRE(report.status == Status::overlap && !report.launches);
  inputs = sample.inputs();
  inputs.correction = {};
  REQUIRE(m::Routing{inputs, layout}.run(runner).status == Status::invalid_shape);
}

static void integrity() {
  m::HostStorage storage;
  auto sample = example();
  auto workspace = sample.solve(storage);
  auto map = workspace.tape.map;
  m::Host host{3};
  Metrics metrics;
  auto verify = [&] { return host.run(m::Audit{map}, metrics); };
  REQUIRE(verify() == Status::ok);
  ++map.spec.epoch;
  REQUIRE(verify() == Status::wrong_order);
  --map.spec.epoch;
  auto& summary = map.summary.as<m::Summary>()[0];
  REQUIRE(summary.peak > 1 && summary.dropped() > 0);
  --summary.peak;
  REQUIRE(verify() == Status::malformed);
  ++summary.peak;
  --summary.accepted;
  REQUIRE(verify() != Status::ok);
  ++summary.accepted;
  auto& range = map.ranges.as<m::Range>()[0];
  ++range.first;
  REQUIRE(verify() == Status::malformed);
  --range.first;
  auto& row = map.rows.as<m::Row>()[0];
  auto copy = row;
  row.token = map.spec.tokens;
  REQUIRE(verify() == Status::malformed);
  row = copy;
  row.rank = map.spec.top;
  REQUIRE(verify() == Status::malformed);
  row = copy;
  auto& forward = map.assignments.as<m::Assignment>()[map.spec.slot(row.token, row.rank)];
  forward.weight = INFINITY;
  REQUIRE(verify() == Status::malformed);
  forward.weight = 0;
  ++forward.row;
  REQUIRE(verify() == Status::malformed);
  --forward.row;
  REQUIRE(verify() == Status::ok);

  sample.solve(storage);
  workspace = storage.workspace();
  workspace.candidates.as<m::Candidate>()[0].index = UINT32_MAX;
  REQUIRE(host.run(m::Assign{workspace}, metrics) == Status::malformed);
  workspace = sample.solve(storage);
  auto expert = workspace.tape.map.rows.as<const m::Row>()[0].expert;
  workspace.orders.as<uint32_t>()[expert * sample.spec.tokens] = UINT32_MAX;
  REQUIRE(host.run(m::Reverse{workspace}, metrics) == Status::malformed);
  workspace = sample.solve(storage);
  auto& demand = workspace.tape.loads.as<m::Load>()[0];
  demand.requested = sample.spec.tokens + 1;
  REQUIRE(host.run(m::Prefix{workspace.tape}, metrics) == Status::malformed);
  workspace = sample.solve(storage);
  ++workspace.tape.states.as<m::Token>()[0].epoch;
  REQUIRE(host.run(m::Admit{workspace}, metrics) == Status::wrong_order);
}

int main() {
  constraints();
  plans();
  integrity();
  return check::done("routing storage bounds and reciprocal index validation");
}
