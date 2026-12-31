// SPDX-License-Identifier: Apache-2.0

#include "reference.hpp"

using namespace latent_test;

static void compare(Example example, q::Specification code = {}, q::Specification weights = {}) {
  example.configure_mask();
  latent_test::Features tensors(example, code, weights);
  auto input = tensors.input();
  auto oracle = example.compute();
  auto geometry = example.spec.grid;
  Host runner{11};
  for (l::Mode mode : {l::Mode::absorbed, l::Mode::expanded}) {
    for (uint32_t parts : {1u, 3u}) {
      l::Plan plan;
      Budget budget{11, parts, SIZE_MAX, parts > 1 ? Policy::split : Policy::direct};
      REQUIRE(l::Plan::choose(example.spec, budget, mode, {}, plan) == Status::ok);
      REQUIRE(plan.mode() == mode && plan.attention().parts() == parts);
      l::HostMemory memory;
      REQUIRE(memory.allocate(plan) == Status::ok);
      auto views = memory.views();
      std::vector<Record> records(geometry.query_rows());
      auto output = tensors.output.output();
      l::Result result = mode == l::Mode::absorbed
                       ? views.absorbed(input, output, location(records)).run(runner, memory.split())
                       : views.expanded(input, output, location(records)).run(runner, memory.split());
      if (!result.success()) {
        std::fprintf(stderr, "forward phase %u failed: %s\n",
                     unsigned(result.phase), describe(result.status));
      }
      REQUIRE(result.success());
      size_t launches = (parts > 1 ? 2 : 1) + (mode == l::Mode::absorbed ? 2 : 1);
      REQUIRE(result.launches == launches);
      tensors.output.expect(oracle.output, 2e-6, 2e-5);
      for (size_t r = 0; r < records.size(); ++r) {
        REQUIRE(records[r].generation == 73 && records[r].row == r);
        if (records[r].weights.count) {
          NEAR(records[r].weights.entropy(), oracle.entropy[r], 1e-6, 1e-6);
          NEAR(records[r].weights.log_partition(), oracle.log_partition[r], 1e-6, 1e-6);
        }
      }
    }
  }
}

static void sizes() {
  for (Order order : {Order::token_major, Order::head_major}) {
    Example example({{2, 3, 7, 4, 1, 11, 35, order}, 33, 4});
    example.reference.angles(7, 4, 12, Pairing::interleaved);
    example.reference.bounds = {{3, 7, 5, 2}, {2, 0, 4, 0}};
    compare(example, formats[11], formats[3]);
    example.pages(4, 3, {2, 0}, {{2, 0, 2}, {}});
    compare(example, formats[16], formats[12]);
  }
  Example empty({{1, 2, 3, 2, 2, 3, 2}, 1, 1});
  empty.reference.bounds = {{2, 0, 1, 1}};
  compare(empty);
}

static void invalid() {
  auto example = small(true);
  latent_test::Features tensors(example);
  l::HostMemory memory;
  l::Plan plan;
  REQUIRE(l::Plan::choose(example.spec, {8, 2, SIZE_MAX, Policy::split},
                          l::Mode::absorbed, {}, plan) == Status::ok);
  REQUIRE(memory.allocate(plan) == Status::ok);
  auto input = tensors.input();
  auto operation = memory.views().absorbed(input, tensors.output.output());
  Host runner{5};
  auto fail = [&](Status status) {
    auto report = operation.run(runner, memory.split());
    REQUIRE(!report.success() && report.status == status && report.launches == 0);
  };
  auto valid = operation;
  operation.input.rules.rotary.first_feature = 1;
  fail(Status::invalid_shape);
  operation = valid;
  operation.input.cache.table.epoch = 0;
  fail(Status::invalid_argument);
  operation = valid;
  operation.input.projection.rows -= 1;
  REQUIRE(operation.run(runner, memory.split()).status != Status::ok);
  operation = valid;
  operation.memory.hidden.data = operation.memory.absorbed.data;
  fail(Status::overlap);
  operation = valid;
  operation.output.data = memory.split()->numerators;
  fail(Status::overlap);
  operation = valid;
  example.leases[1].generation = 1;
  auto report = operation.run(runner, memory.split());
  REQUIRE(report.status == Status::wrong_order && report.phase == l::Phase::attention);
  REQUIRE(report.launches == 1);
  example.leases[1].generation = 2;
  REQUIRE(operation.run(runner, memory.split()).success());
}

int main() {
  compare(small(false));
  compare(small(true));
  sizes();
  invalid();
  return check::done("absorbed and expanded latent attention");
}
