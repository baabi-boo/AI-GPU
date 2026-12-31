// SPDX-License-Identifier: Apache-2.0

#include "reference_fold.hpp"

using namespace latent_test;

static void execute(Order order, bool paged) {
  auto example = small(paged);
  example.spec.grid.order = order;
  example.reference.shape.order = order;
  example.configure_mask();
  latent_test::Features tensors(example);
  auto input = tensors.input();
  Host runner{5};
  l::Plan plan;
  l::HostMemory memory;
  REQUIRE(l::Plan::choose(example.spec, {5, 1, SIZE_MAX}, l::Mode::absorbed, {}, plan) == Status::ok);
  REQUIRE(memory.allocate(plan) == Status::ok);
  check_fold(runner, [](q::Shape shape) { return Pitched(shape); }, example, input.rules,
             input.cache, memory.views().tape.memory);
}

static void costs() {
  l::Contract spec{{1, 2, 16, 8, 2, 12, 7}, 2, 4};
  l::Basis basis{spec, 6, 9};
  l::FoldCost estimate;
  REQUIRE(l::FoldCost::describe(basis, {}, {}, estimate) == Status::ok);
  REQUIRE(estimate.query_bytes == 8 * 6 * 6 * 4 && estimate.output_bytes == 9 * 8 * 2 * 4);
  REQUIRE(estimate.setup == 8 * 2 * (8 * 6 + 7 * 9));
  REQUIRE(estimate.separate == 8 * (12 * 6 + 2 * 15 + 7 * 9));
  REQUIRE(estimate.folded == 8 * (6 * 6 + 2 * 9));
  REQUIRE(!estimate.saves_work(1, SIZE_MAX));
  REQUIRE(!estimate.saves_work(32, estimate.bytes() - 1));
  REQUIRE(estimate.saves_work(32, estimate.bytes()));
  basis.spec.rank = 64;
  basis.output_width = 32;
  REQUIRE(l::FoldCost::describe(basis, formats[16], formats[11], estimate) == Status::ok);
  REQUIRE(!estimate.saves_work(10000, SIZE_MAX));
  basis.query_width = 0;
  REQUIRE(basis.check() == Status::invalid_shape);
  basis.query_width = 1;
  basis.spec.rank = UINT32_MAX / 2;
  REQUIRE(basis.check() == Status::overflow);
}

int main() {
  costs();
  execute(Order::head_major, true);
  execute(Order::token_major, false);
  return check::done("latent parameter folding");
}
