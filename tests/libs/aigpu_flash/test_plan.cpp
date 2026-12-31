// SPDX-License-Identifier: Apache-2.0

#include "aigpu_flash/pattern.hpp"
#include "aigpu_flash/plan.hpp"
#include "reference_host.hpp"

using namespace reference;

static void partitions() {
  Geometry grid{1, 1, 67, 2, 1, 8, 9};
  Plan plan;
  HostStorage storage;
  REQUIRE(!plan.ready() && !storage.split());
  REQUIRE(storage.allocate(plan) == Status::invalid_argument);
  REQUIRE(Plan::choose(grid, {}, plan) == Status::ok);
  REQUIRE(plan.ready() && plan.parts() == 1 && plan.workspace_parts() == 0);
  REQUIRE(plan.estimate().longest_range == grid.keys && plan.bytes() == 0);
  REQUIRE(storage.allocate(plan) == Status::ok && !storage.split());
  REQUIRE(storage.tape().state.absent() && storage.tape().corrections.absent());
  TrainingStorage::Size tape;
  Partitions::Size work;
  REQUIRE(TrainingStorage::capacity(grid, true, tape) == Status::ok);
  REQUIRE(Partitions::capacity(grid, 7, work) == Status::ok);
  Budget budget{14, 7, tape.total + work.total, Policy::automatic, true, true};
  REQUIRE(Plan::choose(grid, budget, plan) == Status::ok);
  REQUIRE(plan.parts() == 7 && plan.workspace_parts() == 7);
  REQUIRE(plan.bytes() == budget.bytes && plan.tape().total == tape.total);
  REQUIRE(plan.estimate().tasks == 14 && plan.estimate().merge_tasks == 2);
  REQUIRE(plan.estimate().longest_range == 10 && plan.estimate().combine > 0);
  REQUIRE(storage.allocate(plan) == Status::ok && storage.split());
  REQUIRE(storage.plan().grid().width == 8);
  REQUIRE(storage.split()->check(grid) == Status::ok);
  REQUIRE(storage.tape().state.bytes == tape.state);
  REQUIRE(storage.tape().contributions.bytes == tape.contributions);
  Data data(grid);
  auto attention = data.prepare(false);
  Host runner{plan.budget().workers};
  Training session;
  auto report = session.record(runner, attention.input, attention.output, storage.tape(),
                               storage.split());
  REQUIRE(report.success() && report.launches == 2);
  data.output.expect(data.compute().output, 1e-6, 1e-6);
  Pitched dq(matrix(data.q_rows, grid.width));
  Leaves outputs{};
  outputs.queries = dq.output();
  REQUIRE(session.backward(runner, data.upstream.tensor(), outputs).success());
  dq.expect(data.derivatives(data.q_data), 1e-5, 2e-5);

  budget.policy = Policy::split;
  budget.bytes--;
  REQUIRE(Plan::choose(grid, budget, plan) == Status::insufficient_storage);
  REQUIRE(plan.parts() == 7 && plan.bytes() == tape.total + work.total);
  budget.policy = Policy::automatic;
  REQUIRE(Plan::choose(grid, budget, plan) == Status::ok);
  REQUIRE(plan.parts() == 6 && plan.bytes() < budget.bytes);
  budget.bytes = tape.total;
  REQUIRE(Plan::choose(grid, budget, plan) == Status::ok && plan.parts() == 1);
  budget.bytes--;
  REQUIRE(Plan::choose(grid, budget, plan) == Status::insufficient_storage);
  budget.training = false;
  REQUIRE(Plan::choose(grid, budget, plan) == Status::invalid_argument);
  budget.parameters = false;
  budget.policy = Policy::direct;
  REQUIRE(Plan::choose(grid, budget, plan) == Status::invalid_argument);
  budget.policy = Policy::split;
  budget.parts = 68;
  REQUIRE(Plan::choose(grid, budget, plan) == Status::invalid_shape);
  budget = {UINT32_MAX, UINT32_MAX, SIZE_MAX, Policy::automatic};
  Geometry big{1, 1, UINT32_MAX, 1, 1, 1, 1};
  REQUIRE(Plan::choose(big, budget, plan) == Status::ok);
  REQUIRE(plan.parts() > 1 && plan.parts() < UINT32_MAX);
  REQUIRE(plan.estimate().total() < 1e8);
}

static void block_runs() {
  Geometry grid{1, 7, 23, 2, 1, 3, 4};
  Blocking tile{3, 2};
  Pattern pattern;
  BlockPattern encoded;
  REQUIRE(pattern.bind({}, {}, encoded) == Status::incomplete);
  REQUIRE(pattern.view().check(grid) != Status::ok);
  std::vector<BlockRun> runs{{2, 11, 1}, {0, 1, 2}, {0, 0, 1}, {2, 9, 3}, {0, 2, 4}, {0, 2, 1}};
  Span<const BlockRun> source{runs.data(), runs.size()};
  REQUIRE(Pattern::build(grid, tile, source, pattern) == Status::ok);
  REQUIRE(pattern.offsets() == std::vector<uint32_t>({0, 6, 6, 9}));
  REQUIRE(pattern.columns() == std::vector<uint32_t>({0, 1, 2, 3, 4, 5, 9, 10, 11}));
  REQUIRE(pattern.bytes() == (9 + 4) * 4);
  auto view = pattern.view();
  REQUIRE(view.validate(grid) == Status::ok);
  REQUIRE(pattern.bind(view.offsets, view.columns, encoded) == Status::ok);
  REQUIRE(encoded.validate(grid) == Status::ok);
  REQUIRE(pattern.bind(view.offsets, view.offsets, encoded) != Status::ok);
  REQUIRE(Pattern::build(grid, tile, source, pattern, {51}) == Status::insufficient_storage);
  REQUIRE(Pattern::build(grid, tile, source, pattern, {52, 5}) == Status::insufficient_storage);
  REQUIRE(Pattern::build(grid, tile, source, pattern, {52, 6, 1}) == Status::insufficient_storage);
  REQUIRE(pattern.bytes() == 52);
  for (BlockRun invalid : {BlockRun{0, 0, 0}, {3, 0, 1}, {0, 11, 2}, {0, 5, UINT32_MAX}}) {
    runs[0] = invalid;
    REQUIRE(Pattern::build(grid, tile, source, pattern) == Status::invalid_shape);
  }
  REQUIRE(Pattern::build(grid, tile, {}, pattern) == Status::ok);
  REQUIRE(pattern.columns().empty() && !pattern.view().absent());
  REQUIRE(pattern.view().validate(grid) == Status::ok);
  REQUIRE(Pattern::build(grid, {}, {}, pattern) == Status::invalid_argument);
}

static void compress(Order order) {
  Geometry grid{3, 5, 29, 4, 2, 3, 4, order};
  Data data(grid);
  data.bounds = {{5, 29, 9, 2}, {3, 14, 11, 4}, {0, 1, 0, 0}};
  for (size_t i = 0; i < data.eligible.size(); ++i) {
    data.eligible[i] = i % 7 < 2;
  }
  auto operation = data.prepare();
  auto& rules = operation.input.rules;
  rules.mask.window = Window::causal(3, 1);
  Mask original = rules.mask;
  Pattern owner;
  Host host{5};
  REQUIRE(forward(host, operation).success());
  auto expected = data.output.data;
  for (auto scope : {BlockScope::shared, BlockScope::batch, BlockScope::head,
                     BlockScope::batch_head}) {
    Blocking blocking{2, 4, scope};
    size_t rows = blocking.row_count(grid);
    size_t columns = blocking.column_count(grid);
    REQUIRE(Pattern::compress(rules.batch, original, blocking, owner) == Status::ok);
    REQUIRE(owner.columns().size() < rows * columns);
    std::vector<uint8_t> needed(rows * columns);
    for (size_t i = 0; i < grid.query_rows(); ++i) {
      Query query;
      REQUIRE(rules.batch.query(i, query) == Status::ok);
      Visibility view;
      REQUIRE(original.select(grid, query, view) == Status::ok);
      for (size_t k = 0; k < grid.keys; ++k) {
        if (view.includes(k)) {
          needed[blocking.row(grid, query.index) * columns + k / 4] = 1;
        }
      }
    }
    for (size_t row = 0; row < rows; ++row) {
      auto first = owner.columns().begin() + owner.offsets()[row];
      auto last = owner.columns().begin() + owner.offsets()[row + 1];
      for (size_t c = 0; c < columns; ++c) {
        REQUIRE(std::binary_search(first, last, c) == (needed[row * columns + c] != 0));
      }
    }
    rules.mask.blocks = owner.view();
    REQUIRE(forward(host, operation).success());
    REQUIRE(data.output.data == expected);
    REQUIRE(Pattern::compress(rules.batch, rules.mask, blocking, owner) == Status::invalid_argument);
    for (PatternLimits limits : {PatternLimits{4}, {2048, 3}, {2048, 4096, 1}}) {
      REQUIRE(Pattern::compress(rules.batch, original, blocking, owner, limits)
              == Status::insufficient_storage);
    }
    REQUIRE(owner.view().validate(grid) == Status::ok);
  }
}

int main() {
  partitions();
  block_runs();
  compress(Order::token_major);
  compress(Order::head_major);
  return check::done("attention plans and mask synthesis");
}
