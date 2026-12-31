// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"
#include <aigpu_dnn/ffn/runner.hpp>

namespace aigpu::ccl::mlp {
namespace detail {
namespace {

Code translate(Status status) {
  switch (status) {
  case Status::invalid_shape:
  case Status::invalid_layout:
    return Code::invalid_shape;
  case Status::invalid_argument:
  case Status::misaligned:
  case Status::overlap:
    return Code::invalid_argument;
  case Status::unsupported:
    return Code::unsupported;
  case Status::insufficient_storage:
    return Code::resource_limit;
  case Status::overflow:
    return Code::overflow;
  case Status::nonfinite:
    return Code::non_finite;
  case Status::malformed:
  case Status::incomplete:
    return Code::corrupt_message;
  case Status::wrong_order:
    return Code::invalid_order;
  case Status::rejected:
  case Status::ok:
    return Code::internal_error;
  }
  return Code::internal_error;
}

ffn::Plan layout(Config shape) {
  ffn::Model model;
  model.config = shape;
  ffn::Plan plan;
  check(ffn::Plan::describe(model, plan), "FFN shape");
  return plan;
}

void validate_strategy(Strategy& strategy, Rank ranks, const Config& shape) {
  check_rank(strategy.owner, ranks);
  require(strategy.comparison_bytes && strategy.comparison_bytes <= 65536,
          Code::invalid_argument, "MLP comparison chunks must be 1 through 65536 bytes");
  require(strategy.frame_bytes && strategy.frame_bytes <= PTRDIFF_MAX, Code::invalid_argument,
          "invalid per-rank FFN frame budget");
  require(ranks <= shape.hidden, Code::invalid_shape, "fewer hidden channels than ranks");
  auto& widths = strategy.widths;
  if (widths.empty()) {
    widths.assign(ranks, shape.hidden / ranks);
    for (Rank i = 0; i < shape.hidden % ranks; ++i) {
      ++widths[i];
    }
  }
  require(widths.size() == ranks, Code::invalid_shape, "MLP width list must cover every rank");
  std::size_t remaining = shape.hidden;
  for (auto width : widths) {
    require(width && width <= remaining, Code::invalid_shape, "invalid hidden partition width");
    remaining -= width;
  }
  require(!remaining, Code::invalid_shape, "hidden partitions do not cover the projection");
}

struct PassCounter {
  std::size_t count = 0;
  std::size_t elements = 0;

  template <typename Operation>
  blas::device::Outcome run(const Operation& op) {
    invariant(op.tasks() > 0, "empty FFN pass");
    elements = add(elements, op.elements());
    ++count;
    return {};
  }
};

Share measure(const ffn::Plan& plan, std::size_t begin) {
  PassCounter counter;
  auto status = ffn::execute(counter, ffn::Data{plan.model()});
  invariant(status.success(), "FFN pass enumeration failed");
  invariant(multiply(counter.elements, sizeof(float)) == plan.staging(),
            "FFN pass coverage does not match output layout");
  const auto input = plan.capacity() - plan.workspace() - plan.staging();
  return {begin, plan.model().config.hidden, input, plan.staging(),
          plan.workspace(), plan.capacity(), counter.count};
}

Partition partition(const ffn::Model& global, const Strategy& strategy,
                    Rank rank, std::size_t begin) {
  Config config = global.config;
  config.hidden = static_cast<std::uint32_t>(strategy.widths[rank]);
  bool owner = rank == strategy.owner;
  if (!owner) {
    config.optional &= ~single_owner;
    config.gradients &= ~single_owner;
    config.beta = 0;
  }
  auto plan = layout(config);
  require(plan.capacity() <= strategy.frame_bytes, Code::resource_limit,
          "local FFN input, output and scratch exceed frame budget");
  return describe(global, plan, measure(plan, begin), owner);
}

std::size_t replicated(const Partition& partition) {
  std::size_t bytes = 0;
  for (const auto& field : partition.sources) {
    if (field.placement == Placement::replicated) {
      bytes = add(bytes, field.bytes());
    }
  }
  return bytes;
}

} // namespace

void check(Status status, const char* action) {
  if (status != Status::ok) {
    throw Error(translate(status), std::string(action) + ": " + kernels::describe(status));
  }
}

const Partition& Schedule::at(Rank rank) const {
  check_rank(rank, static_cast<Rank>(partitions.size()));
  return partitions[rank];
}

} // namespace detail

Model Model::compile(Topology topology, Config full, Strategy strategy) {
  static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);
  const std::uint32_t one = 1;
  detail::require(*reinterpret_cast<const unsigned char*>(&one) == 1, Code::unsupported,
                  "MLP collectives require little-endian FP32");
  const auto ranks = topology.size();
  ccl::detail::rank_count(ranks);
  auto global = detail::layout(full);
  detail::validate_strategy(strategy, ranks, full);
  std::vector<detail::Partition> shards;
  shards.reserve(ranks);
  for (Rank rank = 0, begin = 0; rank < ranks; ++rank) {
    shards.push_back(detail::partition(global.model(), strategy, rank, begin));
    begin += static_cast<std::uint32_t>(strategy.widths[rank]);
  }
  auto replicas = detail::replicated(shards.front());
  auto reduction = detail::plan_reduction(topology, shards.front(), strategy.collective);
  for (const auto& shard : shards) {
    detail::invariant(detail::replicated(shard) == replicas,
                      "rank-dependent replicated FFN input count");
    for (const auto& segment : reduction.segments) {
      const auto& field = shard.destinations[segment.destination];
      detail::invariant(field.placement == Placement::replicated
                        && field.elements() == segment.elements,
                        "rank-dependent replicated FFN output extent");
    }
  }
  detail::Schedule schedule{std::move(strategy), global, std::move(shards),
                            replicas, std::move(reduction)};
  return Model(std::make_shared<const detail::Schedule>(std::move(schedule)));
}

Model::Model(std::shared_ptr<const detail::Schedule> schedule)
    : schedule_(std::move(schedule)) {
}

const detail::Schedule& Model::checked() const {
  detail::require(bool(schedule_), Code::invalid_argument, "empty sharded MLP model");
  return *schedule_;
}

Rank Model::ranks() const {
  return static_cast<Rank>(checked().partitions.size());
}

Strategy Model::strategy() const {
  return checked().strategy;
}

Config Model::config() const {
  return checked().full.model().config;
}

Config Model::config(Rank rank) const {
  return checked().at(rank).plan.model().config;
}

Share Model::share(Rank rank) const {
  return checked().at(rank).share;
}

Field Model::source(Rank rank, std::size_t operand) const {
  detail::require(operand < source_count, Code::invalid_argument, "unknown FFN source");
  return checked().at(rank).sources[operand];
}

Field Model::destination(Rank rank, std::size_t operand) const {
  detail::require(operand < destination_count, Code::invalid_argument, "unknown FFN destination");
  return checked().at(rank).destinations[operand];
}

std::vector<Segment> Model::segments() const {
  return checked().reduction.segments;
}

std::size_t Model::replicated_bytes() const {
  return checked().replicated;
}

std::size_t Model::reduction_elements() const {
  return checked().reduction.elements;
}

transport::Program Model::program() const {
  return checked().reduction.program;
}

} // namespace aigpu::ccl::mlp
