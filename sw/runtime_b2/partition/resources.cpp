// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::partition {

bool Masks::empty() const noexcept {
  return !(clusters | cache_ways | channels | queues);
}

bool Masks::contains(Masks other) const noexcept {
  return other.without(*this).empty();
}

bool Masks::overlaps(Masks other) const noexcept {
  return (clusters & other.clusters) || (cache_ways & other.cache_ways)
      || (channels & other.channels) || (queues & other.queues);
}

Masks Masks::united(Masks other) const noexcept {
  return {clusters | other.clusters, cache_ways | other.cache_ways,
          channels | other.channels, queues | other.queues};
}

Masks Masks::without(Masks other) const noexcept {
  return {clusters & ~other.clusters, cache_ways & ~other.cache_ways,
          channels & ~other.channels, queues & ~other.queues};
}

Units Units::count(Masks resources) noexcept {
  const auto bits = [](std::uint64_t mask) {
    return static_cast<std::uint32_t>(__builtin_popcountll(mask));
  };
  return {bits(resources.clusters), bits(resources.cache_ways),
          bits(resources.channels), bits(resources.queues)};
}

Budget Budget::unlimited() noexcept {
  return {SIZE_MAX, SIZE_MAX, SIZE_MAX, SIZE_MAX, SIZE_MAX, SIZE_MAX, SIZE_MAX, SIZE_MAX};
}

bool Budget::allows(const Budget& usage) const noexcept {
  return contexts >= usage.contexts && workers >= usage.workers
      && memory_bytes >= usage.memory_bytes && staging_bytes >= usage.staging_bytes
      && queue_slots >= usage.queue_slots && dependencies >= usage.dependencies
      && trace_slots >= usage.trace_slots && bandwidth_units >= usage.bandwidth_units;
}

Budget Assignment::charge() const {
  const auto& options = execution;
  return {1, options.workers, options.memory_limit,
          detail::checked_multiply(options.workers, options.staging_limit),
          options.queue_capacity, options.dependency_budget, options.trace_capacity,
          bandwidth_units};
}

namespace impl {

Budget add(const Budget& left, const Budget& right) {
  return {checked_add(left.contexts, right.contexts), checked_add(left.workers, right.workers),
          checked_add(left.memory_bytes, right.memory_bytes),
          checked_add(left.staging_bytes, right.staging_bytes),
          checked_add(left.queue_slots, right.queue_slots),
          checked_add(left.dependencies, right.dependencies),
          checked_add(left.trace_slots, right.trace_slots),
          checked_add(left.bandwidth_units, right.bandwidth_units)};
}

} // namespace impl
} // namespace aigpu::b2::partition
