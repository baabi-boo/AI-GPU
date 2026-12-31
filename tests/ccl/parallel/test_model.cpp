// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

namespace parallel {
namespace {

void shape_checks() {
  auto shape = training();
  auto topology = network(3);
  Strategy strategy;
  strategy.widths = {1, 1, 3};
  strategy.owner = 2;
  auto model = Model::compile(topology, shape, strategy);
  CHECK(model.config().hidden == 5);
  CHECK(model.ranks() == 3 && model.strategy().widths == strategy.widths);
  CHECK(model.reduction_elements() == 6 + 9 + 3 + 3 + 2);
  CHECK(model.replicated_bytes() == 4 * (9 + 3 + 3 + 2 + 6) + 6 + 3);
  CHECK(model.segments().size() == 5);
  CHECK(model.segments()[0].destination == mlp::result);
  CHECK(model.segments()[1].destination == AIGPU_FFN_X);
  CHECK(model.segments()[2].destination == AIGPU_FFN_GAIN);
  CHECK(model.segments()[3].destination == AIGPU_FFN_OFFSET);
  CHECK(model.segments()[4].destination == AIGPU_FFN_CHANNEL);
  std::size_t next = 0;
  for (const auto& segment : model.segments()) {
    CHECK(segment.first == next);
    CHECK(segment.elements == model.destination(1, segment.destination).elements());
    next += segment.elements;
  }
  CHECK(next == model.reduction_elements());
  const auto program = model.program();
  CHECK(program.tensor().request().shape == Shape{next});
  CHECK(program.tensor().request().overflow == Overflow::reject);
  program.tensor().plan().verify();
  for (Rank rank = 0; rank < model.ranks(); ++rank) {
    auto config = model.config(rank);
    CHECK(config.hidden == strategy.widths[rank]);
    const auto removed = rank == strategy.owner ? 0 : owner_only;
    CHECK(config.optional == (shape.optional & ~removed));
    CHECK(config.gradients == (shape.gradients & ~removed));
    CHECK(config.beta == (removed ? 0.f : shape.beta));
    auto share = model.share(rank);
    CHECK(share.begin == rank && share.width == config.hidden);
    CHECK(share.input_bytes + share.output_bytes + share.workspace_bytes == share.frame_bytes);
    CHECK(share.workspace_bytes % sizeof(double) == 0);
    CHECK(share.passes == 9);
    CHECK(model.source(rank, AIGPU_FFN_GATE).placement == Placement::rows);
    CHECK(model.source(rank, AIGPU_FFN_DOWN).placement == Placement::columns);
    CHECK(model.source(rank, AIGPU_FFN_DOWN_BIAS).placement == Placement::owner);
    CHECK(model.source(rank, mlp::upstream).placement == Placement::replicated);
    CHECK(model.source(rank, mlp::hidden_keep).placement == Placement::columns);
    CHECK(model.destination(rank, AIGPU_FFN_RESIDUAL).elements() == (removed ? 0 : 6));
  }

  shape.gradients = owner_only;
  shape.controls &= ~AIGPU_FFN_CHECKPOINT;
  model = Model::compile(topology, shape, strategy);
  CHECK(model.reduction_elements() == 6);
  CHECK(model.source(0, mlp::upstream).placement == Placement::owner);
  CHECK(model.source(0, mlp::upstream).elements() == 0);
  CHECK(model.source(2, mlp::upstream).elements() == 6);
  CHECK(model.share(0).passes == 3 && model.share(2).passes == 4);

  auto dense = Model::compile(topology, minimal());
  CHECK(dense.strategy().widths == Shape{2, 2, 1});
  CHECK(dense.source(0, mlp::upstream).placement == Placement::absent);
  CHECK(dense.destination(0, AIGPU_FFN_GATE).placement == Placement::absent);
  CHECK(dense.share(1).passes == 2);
  strategy = {};
  strategy.frame_bytes = dense.share(1).frame_bytes;
  Model::compile(topology, minimal(), strategy);
  --strategy.frame_bytes;
  FAILS(Code::resource_limit, Model::compile(topology, minimal(), strategy));
}

void mapping(const Model& model) {
  auto full = generate(model.config());
  auto shards = model.split(full);
  const auto restored = model.assemble(shards);
  CHECK(restored.operands == full.operands && restored.upstream == full.upstream);
  CHECK(restored.enabled == full.enabled && restored.hidden_keep == full.hidden_keep);
  CHECK(restored.output_keep == full.output_keep);
  for (Rank rank = 0; rank < model.ranks(); ++rank) {
    auto local = model.split(full, rank);
    const auto& shard = shards[rank];
    CHECK(shard.operands == local.operands && shard.upstream == local.upstream);
    CHECK(shard.hidden_keep == local.hidden_keep && shard.output_keep == local.output_keep);
    std::size_t bytes = 0;
    for (std::size_t i = 0; i < mlp::source_count; ++i) {
      auto field = model.source(rank, i);
      bytes += field.bytes();
      FAILS(Code::invalid_argument, field.global_index(field.elements()));
      for (std::size_t j = 0; j < field.elements(); ++j) {
        auto index = field.global_index(j);
        CHECK(index < field.global_elements());
        if (i < AIGPU_FFN_COUNT) {
          CHECK(local.operands[i][j] == full.operands[i][index]);
        } else if (i == mlp::hidden_keep) {
          CHECK(local.hidden_keep[j] == full.hidden_keep[index]);
        }
      }
    }
    CHECK(bytes == model.share(rank).input_bytes);
    bytes = 0;
    for (std::size_t i = 0; i < mlp::destination_count; ++i) {
      bytes += model.destination(rank, i).bytes();
    }
    CHECK(bytes == model.share(rank).output_bytes);
  }
}

void invalid() {
  auto topology = network(3);
  auto shape = minimal();
  shape.hidden = 2;
  FAILS(Code::invalid_shape, Model::compile(topology, shape));
  shape.hidden = 0;
  FAILS(Code::invalid_shape, Model::compile(topology, shape));
  shape.hidden = UINT32_MAX;
  shape.input = UINT32_MAX;
  FAILS(Code::overflow, Model::compile(topology, shape));
  shape = training();
  shape.normalization = 42;
  FAILS(Code::unsupported, Model::compile(topology, shape));
  shape = training();
  shape.alpha = NAN;
  FAILS(Code::non_finite, Model::compile(topology, shape));
  shape = training();
  shape.optional |= mandatory;
  FAILS(Code::invalid_argument, Model::compile(topology, shape));
  shape = minimal();
  Strategy strategy;
  for (const Shape& widths : {Shape{2, 2}, Shape{1, 2, 3}, Shape{0, 1, 4},
                              Shape{1, 1, 1}, Shape{SIZE_MAX, 1, 1}}) {
    strategy.widths = widths;
    FAILS(Code::invalid_shape, Model::compile(topology, shape, strategy));
  }
  strategy = {};
  strategy.owner = 3;
  FAILS(Code::invalid_rank, Model::compile(topology, shape, strategy));
  strategy = {};
  strategy.comparison_bytes = 0;
  FAILS(Code::invalid_argument, Model::compile(topology, shape, strategy));
  strategy.comparison_bytes = 65537;
  FAILS(Code::invalid_argument, Model::compile(topology, shape, strategy));
  strategy = {};
  strategy.frame_bytes = 0;
  FAILS(Code::invalid_argument, Model::compile(topology, shape, strategy));
  auto model = Model::compile(topology, shape);
  FAILS(Code::invalid_rank, model.share(3));
  FAILS(Code::invalid_rank, model.config(3));
  FAILS(Code::invalid_argument, model.source(1, mlp::source_count));
  FAILS(Code::invalid_argument, model.destination(1, mlp::destination_count));
  mlp::Field field{Placement::rows, SIZE_MAX, 3, 0, 0, 1, 3, 4};
  FAILS(Code::overflow, field.global_elements());
  FAILS(Code::overflow, field.global_index(0));
  field.local_rows = SIZE_MAX;
  FAILS(Code::overflow, field.elements());
  field.rows = 1;
  FAILS(Code::invalid_shape, field.elements());
  field.local_rows = 1;
  field.element_bytes = 0;
  FAILS(Code::invalid_shape, field.bytes());
  auto retained = std::move(model);
  FAILS(Code::invalid_argument, model.config());
  CHECK(retained.ranks() == 3);
}

void bad_tensors() {
  auto model = Model::compile(network(3), training());
  auto full = generate(model.config());
  FAILS(Code::resource_limit, model.reference(full, 1));
  FAILS(Code::invalid_argument, model.reference(full, 100000, 0));
  auto wrong = full;
  wrong.operands[AIGPU_FFN_UP].clear();
  FAILS(Code::invalid_shape, model.split(wrong));
  wrong = full;
  wrong.upstream.back() = INFINITY;
  FAILS(Code::non_finite, model.split(wrong, 2));
  wrong = full;
  wrong.output_keep.back() = 2;
  FAILS(Code::invalid_argument, model.split(wrong));
  full.operands[0][0] = 0;
  auto shards = model.split(full);
  shards[1].operands[0][0] = -0.f;
  FAILS(Code::corrupt_message, model.assemble(shards));
  shards[1].operands[0][0] = 0;
  shards[1].enabled.back() ^= 1;
  FAILS(Code::corrupt_message, model.assemble(shards));
  shards.pop_back();
  FAILS(Code::invalid_shape, model.assemble(shards));
  auto outputs = evaluate(model, full);
  outputs[2].result.back() += 1;
  FAILS(Code::corrupt_message, model.combine(outputs));
  outputs[2].result = outputs[0].result;
  outputs[0].gradients[1].back() = NAN;
  FAILS(Code::non_finite, model.combine(outputs));
  outputs.pop_back();
  FAILS(Code::invalid_shape, model.combine(outputs));
}

} // namespace
} // namespace parallel

int main() {
  using namespace parallel;
  shape_checks();
  invalid();
  bad_tensors();
  for (Rank ranks = 1; ranks <= 6; ++ranks) {
    for (Rank owner = 0; owner < ranks; ++owner) {
      Strategy strategy;
      strategy.owner = owner;
      for (auto shape : {minimal(), training()}) {
        shape.hidden = ranks * 2 + owner;
        mapping(Model::compile(network(ranks), shape, strategy));
      }
    }
  }
  return suite::done("MLP sharding");
}
