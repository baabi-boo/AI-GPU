// SPDX-License-Identifier: Apache-2.0
#include "reference.hpp"

#include <limits>

namespace {

using namespace expert_test;

void capacity() {
  Model model(example(), {7, 65, 13}, true);
  e::Plan plan;
  e::Allocation allocation;
  REQUIRE(!plan.ready() && !plan.bytes() && !plan.forward_bytes());
  REQUIRE(plan.slot(e::Slot::gate, allocation) == Status::invalid_argument);
  e::Memory memory;
  REQUIRE(plan.bind({}, memory) == Status::invalid_argument);
  e::HostMemory owner;
  REQUIRE(owner.allocate(plan) == Status::invalid_argument);
  REQUIRE(!owner.bytes() && owner.views().forward.hidden.product.absent());
  const auto spec = model.route.spec;
  auto geometry = model.geometry();
  for (auto mode : {e::Mode::fused, e::Mode::packed, e::Mode::training}) {
    for (auto type : formats) {
      e::Encoding types{type, formats[1], formats[15]};
      plan = model.plan(mode, types);
      auto extent = plan.bytes();
      REQUIRE(plan.ready() && plan.mode() == mode);
      REQUIRE(extent && extent >= plan.forward_bytes());
      REQUIRE((plan.forward_bytes() < extent) == (mode == e::Mode::training));
      REQUIRE(e::Plan::build(spec, geometry, mode, types, extent - 1, plan)
              == Status::insufficient_storage);
      REQUIRE(extent == plan.bytes());
      REQUIRE(e::Plan::build(spec, geometry, mode, types, extent, plan) == Status::ok);
      size_t size = 0;
      size_t active = 0;
      for (unsigned i = 0; i < unsigned(e::Slot::count); ++i) {
        REQUIRE(plan.slot(e::Slot(i), allocation) == Status::ok);
        if (allocation.present()) {
          REQUIRE(allocation.begin == size);
          if (i >= unsigned(e::Slot::down_gradient)) {
            REQUIRE(allocation.shape.spec.format == q::Format::f32);
          }
          size += allocation.values + allocation.scales;
          ++active;
        }
      }
      REQUIRE(plan.slot(e::Slot::count, allocation) == Status::invalid_argument);
      REQUIRE(size == extent);
      REQUIRE(active == (mode == e::Mode::training ? 8 : mode == e::Mode::packed ? 2 : 1));
      std::vector<uint8_t> bytes(extent);
      auto short_view = location(bytes);
      --short_view.bytes;
      REQUIRE(plan.bind(short_view, memory) == Status::insufficient_storage);
      REQUIRE(plan.bind(location(bytes), memory) == Status::ok);
      REQUIRE(memory.forward.hidden.check(spec.rows(), 65) == Status::ok);
      REQUIRE(memory.forward.packed.absent() == (mode == e::Mode::fused));
      REQUIRE(memory.forward.recorded() == (mode == e::Mode::training));
      REQUIRE(memory.reverse.down.absent() == (mode != e::Mode::training));
      REQUIRE(owner.allocate(plan) == Status::ok);
      e::HostMemory moved(std::move(owner));
      REQUIRE(!owner.bytes() && moved.bytes() == extent);
      owner = std::move(moved);
    }
  }
  REQUIRE(e::Plan::build(spec, geometry, e::Mode(12), {}, SIZE_MAX, plan)
          == Status::invalid_argument);
  geometry.widths.hidden = UINT32_MAX;
  REQUIRE(geometry.check(spec) == Status::overflow);
  geometry.widths = {1, 0, 2};
  REQUIRE(geometry.check(spec) == Status::invalid_shape);
  geometry = model.geometry();
  geometry.reserved = 1;
  REQUIRE(geometry.check(spec) == Status::invalid_argument);
  geometry = model.geometry();
  geometry.activation.clip = std::numeric_limits<float>::quiet_NaN();
  REQUIRE(geometry.check(spec) == Status::nonfinite);
}

void preflight() {
  Model model(example(), {2, 3, 2}, true);
  m::HostStorage dispatch;
  auto map = model.route.solve(dispatch).tape.map;
  e::HostMemory storage;
  REQUIRE(storage.allocate(model.plan(e::Mode::training)) == Status::ok);
  auto memory = storage.views();
  Pitched out({map.spec.tokens, 2, rows, {}});
  auto job = model.setup(map, memory, out.output());
  REQUIRE(job.check() == Status::ok);
  REQUIRE(job.network.overlaps(model.x.tensor()));
  auto changed = job;
  changed.storage.hidden.gate = {};
  REQUIRE(changed.check() == Status::invalid_argument);
  changed = job;
  changed.storage.hidden.up = changed.storage.hidden.product;
  REQUIRE(changed.check() == Status::overlap);
  changed = job;
  changed.result.output = model.x.table.output();
  REQUIRE(changed.check() == Status::overlap);
  changed = job;
  changed.network.source = e::Source(2);
  REQUIRE(changed.check() == Status::unsupported);
  auto project = job.project();
  project.alpha = 2;
  REQUIRE(project.check() == Status::invalid_argument);
  project = job.project();
  project.destination = e::Destination(2);
  REQUIRE(project.check() == Status::unsupported);
  project = job.project();
  project.output = memory.forward.hidden.product;
  REQUIRE(project.check() == Status::invalid_shape);
  auto expand = job.expand();
  ++expand.map.spec.epoch;
  Metrics metrics;
  REQUIRE(t::run_host(expand, 3, metrics) == Status::wrong_order);

  auto parameters = job.network.parameters;
  parameters.up = parameters.gate;
  auto widths = job.network.geometry.widths;
  REQUIRE(parameters.check(map.spec, widths) == Status::ok);
  e::Projection projection;
  REQUIRE(e::Projection::open(parameters.up, 0, projection) == Status::invalid_shape);
  REQUIRE(e::Projection::open(parameters.up, map.spec.experts, projection) == Status::ok);
  float value;
  REQUIRE(projection.start(0, widths.hidden, value) == Status::invalid_argument);
  REQUIRE(projection.read(map.spec.experts, 0, 0, value) == Status::invalid_argument);

  auto records = map.rows.as<m::Row>();
  size_t index = 0;
  while (index < records.size && records[index].padding()) {
    ++index;
  }
  REQUIRE(index < records.size);
  auto original = records[index];
  records[index].token = m::none;
  m::Host runner{3};
  auto failed = job.run(runner);
  REQUIRE(failed.status == Status::malformed && failed.step == e::Step::expand);
  REQUIRE(failed.launches == 1);
  REQUIRE(std::all_of(out.data.begin(), out.data.end(), [](uint8_t b) { return b == Pitched::guard; }));
  records[index] = original;
  check_report(job.run(runner), 3);
}

} // namespace

int main() {
  capacity();
  preflight();
  return check::done("gated experts workspace and preflight");
}
