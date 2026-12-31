// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

namespace aigpu::ccl::detail {

Rank Builder::successor(Rank rank) const {
  return program_.order[(positions_[rank] + 1) % ranks_];
}

std::size_t Builder::distance(Rank source, Rank destination) const {
  return (positions_[destination] + ranks_ - positions_[source]) % ranks_;
}

void Builder::ring(std::size_t index) {
  const auto& segment = program_.segments[index];
  const auto& block = segment.extent;
  std::size_t round = 0;
  Rank current = block.source;
  if (block.source == every_rank) {
    const auto owner = block.destination == every_rank
                     ? program_.order[segment.stripe % ranks_] : block.destination;
    current = successor(owner);
    while (current != owner) {
      const auto next = successor(current);
      emit(round++, index, current, next, Action::combine);
      current = next;
    }
    if (block.destination != every_rank) {
      return;
    }
  }
  const auto hops = block.destination == every_rank ? ranks_ - 1 : distance(current, block.destination);
  for (std::size_t step = 0; step < hops; ++step) {
    const auto next = successor(current);
    emit(round++, index, current, next, Action::copy);
    current = next;
  }
}

void Builder::pairwise(std::size_t index) {
  const auto& segment = program_.segments[index];
  const auto& block = segment.extent;
  Rank owner = block.source;
  std::size_t start = 0;
  if (owner == every_rank) {
    owner = block.destination == every_rank
          ? program_.order[segment.stripe % ranks_] : block.destination;
    for (Rank source = 0; source < ranks_; ++source) {
      if (source != owner) {
        emit(distance(source, owner) - 1, index, source, owner, Action::combine);
      }
    }
    start = ranks_ - 1;
  }
  if (block.destination == every_rank) {
    for (Rank destination = 0; destination < ranks_; ++destination) {
      if (destination != owner) {
        emit(start + distance(owner, destination) - 1, index, owner, destination, Action::copy);
      }
    }
  } else if (block.destination != owner) {
    emit(distance(owner, block.destination) - 1, index, owner, block.destination, Action::copy);
  }
}

} // namespace aigpu::ccl::detail
