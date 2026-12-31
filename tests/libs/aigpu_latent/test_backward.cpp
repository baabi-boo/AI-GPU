// SPDX-License-Identifier: Apache-2.0

#include "reference.hpp"

using namespace latent_test;

static void gradients(bool pages, uint32_t parts) {
  auto example = small(pages);
  latent_test::Features tensors(example);
  auto input = tensors.input();
  auto& model = example.reference;
  const auto& spec = example.spec;
  const auto& grid = spec.grid;
  Host host{7};
  l::Plan plan;
  Budget budget{7, parts, SIZE_MAX, parts == 1 ? Policy::direct : Policy::split, true, true};
  REQUIRE(l::Plan::choose(spec, budget, l::Mode::absorbed, {}, plan) == Status::ok);
  l::HostMemory storage;
  REQUIRE(storage.allocate(plan) == Status::ok);
  auto memory = storage.views();
  l::ReversePlan index;
  if (pages) {
    Batch batch{spec.storage(), input.rules.batch.limits};
    REQUIRE(l::ReversePlan::build(batch, input.cache.table, SIZE_MAX, index) == Status::ok);
    REQUIRE(index.index().count == 3);
  }
  constexpr Layout column = Layout::column_major;
  Pitched dy({model.q_rows, grid.values, column, {}});
  Pitched dz({model.q_rows, 1, rows, {}}), dh({model.q_rows, 1, rows, {}});
  Pitched dq({model.q_rows, grid.width, column, {}});
  Pitched dw({spec.projection_rows(), spec.rank, column, {}});
  Pitched dl({example.rows_stored(), spec.rank, rows, {}});
  Pitched dp({example.rows_stored(), spec.rotary, rows, {}});
  Pitched db({model.q_rows, grid.keys, rows, {}});
  Pitched heads({grid.heads, 2, rows, {}}), shared({1, 2, rows, {}});
  dy.fill(model.dy);
  dz.fill(model.dz);
  dh.fill(model.dh);
  l::Upstream incoming{dy.tensor(), dz.tensor(), dh.tensor()};
  l::Gradients requested{dq.output(), dw.output(), {dl.output(), dp.output()},
                         db.output(), heads.output(), shared.output()};
  l::Training train;
  auto report = train.backward(host, incoming, requested, memory.scratch, index.index());
  REQUIRE(report.status == Status::incomplete);
  report = train.record(host, input, tensors.output.output(), memory.tape, storage.split());
  REQUIRE(report.success() && report.launches == (parts == 1 ? 4 : 5));
  REQUIRE(train.ready() && train.generation() == 73);
  tensors.output.expect(example.compute().output, 2e-6, 2e-6);
  report = train.backward(host, incoming, requested, memory.scratch, index.index());
  if (!report.success()) {
    std::fprintf(stderr, "gradient phase %u, inner %u failed: %s\n",
                 unsigned(report.phase), unsigned(report.attention_step), describe(report.status));
  }
  REQUIRE(report.success() && report.launches == 10);
  dq.expect(example.derivatives(model.q_data), 4e-5, 4e-4);
  dw.expect(example.derivatives(example.weights), 4e-5, 4e-4);
  dl.expect(example.derivatives(example.latent), 4e-5, 4e-4);
  dp.expect(example.derivatives(example.positions), 4e-5, 4e-4);
  db.expect(example.derivatives(model.bias), 4e-5, 4e-4);
  example.expand();
  heads.expect(model.head_gradients(), 4e-5, 4e-4);
  shared.expect(model.shared_gradients(), 4e-5, 4e-4);

  l::Gradients only;
  only.cache = requested.cache;
  auto scratch = memory.scratch;
  scratch.memory.absorbed = {};
  report = train.backward(host, incoming, only, scratch, index.index());
  REQUIRE(report.success() && report.launches == 4);
  dl.expect(example.derivatives(example.latent), 4e-5, 4e-4);
  if (pages) {
    auto stale = index.index();
    ++stale.epoch;
    report = train.backward(host, incoming, only, scratch, stale);
    REQUIRE(report.status == Status::wrong_order && !report.launches);
  }
  only = {};
  only.projection = requested.projection;
  scratch = memory.scratch;
  scratch.logical = {};
  report = train.backward(host, incoming, only, scratch);
  REQUIRE(report.success() && report.launches == 4);
  dw.expect(example.derivatives(example.weights), 4e-5, 4e-4);
  only = {};
  only.shared = shared.output();
  scratch.memory.absorbed = {};
  report = train.backward(host, incoming, only, scratch);
  REQUIRE(report.success() && report.launches == 4);
  example.expand();
  shared.expect(model.shared_gradients(), 4e-5, 4e-4);
  only = {};
  REQUIRE(train.backward(host, incoming, only, scratch).status == Status::invalid_argument);
  auto bad = requested;
  bad.queries = tensors.queries.output();
  report = train.backward(host, incoming, bad, memory.scratch, index.index());
  REQUIRE(report.status == Status::overlap && report.launches == 0);
  bad = requested;
  bad.cache.values = {};
  report = train.backward(host, incoming, bad, memory.scratch, index.index());
  REQUIRE(!report.success() && report.launches == 0);
  auto tape = memory.tape;
  tape.memory.hidden = memory.scratch.memory.hidden;
  tape.attention.corrections = tape.attention.state;
  report = train.record(host, input, tensors.output.output(), tape);
  REQUIRE(!report.success() && !train.ready() && report.launches == 0);
}

static void reverse_map() {
  auto example = small(true);
  Batch batch{example.spec.storage(), location(example.reference.bounds)};
  auto table = example.table();
  l::ReversePlan::Size size;
  REQUIRE(l::ReversePlan::describe(batch, table, size) == Status::ok);
  REQUIRE(size.offsets == 20 && size.links == 24 && size.total == 44);
  l::ReversePlan plan;
  REQUIRE(l::ReversePlan::build(batch, table, size.total - 1, plan) == Status::insufficient_storage);
  REQUIRE(l::ReversePlan::build(batch, table, size.total, plan) == Status::ok);
  auto index = plan.index();
  REQUIRE(index.validate(batch, table) == Status::ok);
  std::vector<size_t> order;
  REQUIRE(index.visit(batch, table, 2, [&](size_t row) {
    order.push_back(row);
    return Status::ok;
  }) == Status::ok);
  REQUIRE(order == std::vector<size_t>({1, 3}));
  auto reject = [](size_t) { return Status::rejected; };
  REQUIRE(l::ReverseIndex{}.visit(batch, table, 2, reject) == Status::wrong_order);
  auto invalid = index;
  ++invalid.epoch;
  REQUIRE(invalid.visit(batch, table, 2, reject) == Status::wrong_order);
  invalid = index;
  --invalid.offsets.bytes;
  REQUIRE(invalid.visit(batch, table, 2, reject) == Status::insufficient_storage);
  invalid = index;
  --invalid.links.bytes;
  REQUIRE(invalid.visit(batch, table, 2, reject) == Status::insufficient_storage);
  REQUIRE(index.visit(batch, table, table.pool.slots(), reject) == Status::invalid_argument);
  REQUIRE(index.visit(batch, table, 2, reject) == Status::rejected);
  std::vector<uint32_t> offsets{0, 0, 2, 2, 3};
  std::vector<l::Reference> links{{0, 1}, {1, 0}, {0, 0}};
  index.offsets = location(offsets);
  index.links = location(links);
  REQUIRE(index.validate(batch, table) == Status::ok);
  offsets[2] = 1;
  REQUIRE(index.validate(batch, table) == Status::incomplete);
  offsets[2] = 2;
  links[1] = links[0];
  REQUIRE(index.validate(batch, table) == Status::incomplete);
  links[1] = {1, 0};
  offsets[4] = 4;
  REQUIRE(index.validate(batch, table) == Status::malformed);
  index = plan.index();
  index.links.bytes -= 1;
  REQUIRE(index.validate(batch, table) == Status::insufficient_storage);
  for (auto& entry : example.entries) {
    entry = {};
  }
  for (auto& length : example.reference.bounds) {
    length.keys = 0;
  }
  example.offsets[0] = 0;
  REQUIRE(l::ReversePlan::build(batch, table, size.total, plan) == Status::ok);
  REQUIRE(plan.index().count == 0 && plan.index().links.absent());
  REQUIRE(plan.index().validate(batch, table) == Status::ok);
  REQUIRE(plan.index().visit(batch, table, 2, reject) == Status::ok);
}

int main() {
  gradients(false, 1);
  gradients(true, 2);
  reverse_map();
  return check::done("latent attention pullbacks");
}
