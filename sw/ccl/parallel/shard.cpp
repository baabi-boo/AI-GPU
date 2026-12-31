// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cmath>
#include <cstring>

namespace aigpu::ccl::mlp {
namespace detail {
namespace {

/// Keep all copies typed. A vector exposed as floats is never
/// constructed by casting a possibly unaligned byte allocation.
template <typename Data, typename Function>
decltype(auto) visit(Data& inputs, std::size_t index, Function&& function) {
  switch (index) {
  case upstream:
    return function(inputs.upstream);
  case hidden_keep:
    return function(inputs.hidden_keep);
  case output_keep:
    return function(inputs.output_keep);
  case enabled:
    return function(inputs.enabled);
  default:
    invariant(index < AIGPU_FFN_COUNT, "unknown FFN input");
    return function(inputs.operands[index]);
  }
}

template <typename T>
void validate_array(const std::vector<T>& array, std::size_t expected) {
  require(array.size() == expected, Code::invalid_shape, "incorrect FFN array size");
  if constexpr (std::is_same_v<T, float>) {
    require(std::all_of(array.begin(), array.end(), [](float value) {
      return std::isfinite(value);
    }), Code::non_finite, "FFN tensor contains a nonfinite number");
  } else {
    static_assert(std::is_same_v<T, std::uint8_t>);
    require(std::all_of(array.begin(), array.end(), [](std::uint8_t value) {
      return value <= 1;
    }), Code::invalid_argument, "FFN mask must contain only zero and one");
  }
}

/// Coalesce a whole projection when cutting along its row axis.
template <typename Function>
void ranges(const Field& field, Function&& apply) {
  if (!field.elements()) {
    return;
  }
  if (field.local_columns == field.columns) {
    apply(field.global_index(0), 0, field.elements());
    return;
  }
  for (std::size_t i = 0; i < field.local_rows; ++i) {
    const auto local = i * field.local_columns;
    apply(field.global_index(local), local, field.local_columns);
  }
}

template <typename T>
void scatter(const std::vector<T>& full, std::vector<T>& local, const Field& field) {
  local.resize(field.elements());
  ranges(field, [&](std::size_t global_index, std::size_t local_index, std::size_t length) {
    std::memcpy(local.data() + local_index, full.data() + global_index, length * sizeof(T));
  });
}

template <typename T>
void gather(const std::vector<T>& local, std::vector<T>& full, const Field& field, Rank rank) {
  validate_array(local, field.elements());
  if (!rank) {
    full.resize(field.global_elements());
  }
  if (rank && field.placement == Placement::replicated) {
    require(std::memcmp(full.data(), local.data(), field.bytes()) == 0,
            Code::corrupt_message, "FFN replica differs across ranks");
    return;
  }
  ranges(field, [&](std::size_t global_index, std::size_t local_index, std::size_t length) {
    std::memcpy(full.data() + global_index, local.data() + local_index, length * sizeof(T));
  });
}

Inputs extract(const Inputs& full, const Partition& partition) {
  Inputs shard;
  for (std::size_t i = 0; i < AIGPU_FFN_COUNT; ++i) {
    scatter(full.operands[i], shard.operands[i], partition.sources[i]);
  }
  scatter(full.upstream, shard.upstream, partition.sources[upstream]);
  scatter(full.hidden_keep, shard.hidden_keep, partition.sources[hidden_keep]);
  scatter(full.output_keep, shard.output_keep, partition.sources[output_keep]);
  scatter(full.enabled, shard.enabled, partition.sources[enabled]);
  return shard;
}

void merge(const Inputs& shard, Inputs& full, const Partition& partition, Rank rank) {
  for (std::size_t i = 0; i < AIGPU_FFN_COUNT; ++i) {
    gather(shard.operands[i], full.operands[i], partition.sources[i], rank);
  }
  gather(shard.upstream, full.upstream, partition.sources[upstream], rank);
  gather(shard.hidden_keep, full.hidden_keep, partition.sources[hidden_keep], rank);
  gather(shard.output_keep, full.output_keep, partition.sources[output_keep], rank);
  gather(shard.enabled, full.enabled, partition.sources[enabled], rank);
}

} // namespace

Input source(const Inputs& inputs, std::size_t operand) {
  return visit(inputs, operand, [](const auto& array) {
    return Input{array.data(), multiply(array.size(), sizeof(*array.data()))};
  });
}

Floats& destination(Outputs& outputs, std::size_t operand) {
  invariant(operand <= result, "unknown FFN destination");
  return operand == result ? outputs.result : outputs.gradients[operand];
}

void validate(const ffn::Plan& plan, const Inputs& inputs) {
  const auto model = plan.model();
  for (std::size_t i = 0; i < source_count; ++i) {
    visit(inputs, i, [&](const auto& array) {
      validate_array(array, model.count(source_slot(i)));
    });
  }
}

} // namespace detail

Inputs Model::split(const Inputs& full, Rank rank) const {
  const auto& schedule = checked();
  const auto& partition = schedule.at(rank);
  detail::validate(schedule.full, full);
  return detail::extract(full, partition);
}

std::vector<Inputs> Model::split(const Inputs& full) const {
  const auto& schedule = checked();
  detail::validate(schedule.full, full);
  std::vector<Inputs> shards;
  shards.reserve(schedule.partitions.size());
  for (const auto& partition : schedule.partitions) {
    shards.push_back(detail::extract(full, partition));
  }
  return shards;
}

Inputs Model::assemble(const std::vector<Inputs>& shards) const {
  const auto& schedule = checked();
  detail::require(shards.size() == ranks(), Code::invalid_shape, "missing FFN input shard");
  Inputs full;
  for (Rank rank = 0; rank < shards.size(); ++rank) {
    detail::merge(shards[rank], full, schedule.at(rank), rank);
  }
  return full;
}

Outputs Model::combine(const std::vector<Outputs>& shards) const {
  const auto& schedule = checked();
  detail::require(shards.size() == ranks(), Code::invalid_shape, "missing FFN output shard");
  Outputs full;
  for (Rank rank = 0; rank < shards.size(); ++rank) {
    const auto& partition = schedule.at(rank);
    const auto& shard = shards[rank];
    for (std::size_t i = 0; i < AIGPU_FFN_COUNT; ++i) {
      detail::gather(shard.gradients[i], full.gradients[i], partition.destinations[i], rank);
    }
    detail::gather(shard.result, full.result, partition.destinations[result], rank);
  }
  return full;
}

} // namespace aigpu::ccl::mlp
