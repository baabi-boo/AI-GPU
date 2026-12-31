// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

namespace aigpu::ccl::detail {

Builder::Builder(Program& program)
    : program_(program)
    , ranks_(program.layout.ranks())
    , width_(element_bytes(program.layout.request().type))
    , wire_width_(wire_width(program.layout.request()))
    , positions_(ranks_) {
  for (Rank position = 0; position < ranks_; ++position) {
    positions_[program.order[position]] = position;
  }
}

void Builder::build() {
  split();
  generate();
  group_rounds();
  project();
  measure(program_);
  audit(program_);
}

void Builder::split() {
  const auto& layout = program_.layout;
  const auto& options = program_.options;
  const auto limit = options.packet_bytes / wire_width_;
  std::size_t parallelism = 1;
  switch (program_.algorithm) {
  case Algorithm::ring:
    // Ring AllReduce first assigns an output range to each rank. The
    // variable reduce-scatter and all-gather already have rank partitions.
    if (layout.request().operation == Operation::all_reduce) {
      parallelism = ranks_;
    }
    break;
  case Algorithm::double_tree:
    parallelism = 2;
    break;
  case Algorithm::hierarchical:
    for (const auto& group : program_.routes.topology().groups()) {
      parallelism = std::max(parallelism, group.members.size());
    }
    break;
  case Algorithm::pairwise:
    break;
  default:
    throw Error(Code::internal_error, "missing concrete collective algorithm");
  }
  for (std::size_t index = 0; index < layout.blocks().size(); ++index) {
    const auto& block = layout.blocks()[index];
    if (!block.elements) {
      continue;
    }
    require(limit > 0, Code::resource_limit, "message budget smaller than one wire element");
    const auto minimum = divide_up(block.elements, limit);
    const auto pieces = std::max(minimum, std::min(block.elements, parallelism));
    require(pieces <= options.segment_limit - program_.segments.size(),
            Code::resource_limit, "collective exceeds the segment budget");
    stripe(block, index, pieces);
  }
}

void Builder::stripe(const Block& block, std::size_t index, std::size_t pieces) {
  const auto elements = block.elements / pieces;
  const auto extra = block.elements % pieces;
  auto input = block.input_offset;
  auto output = block.output_offset;
  for (std::size_t ordinal = 0; ordinal < pieces; ++ordinal) {
    const auto count = elements + (ordinal < extra);
    const auto payload = multiply(count, wire_width_);
    const Block part{block.source, block.destination, input, output, count};
    program_.segments.push_back({part, index, ordinal, payload});
    const auto bytes = multiply(count, width_);
    input = add(input, bytes);
    output = add(output, bytes);
  }
}

void Builder::emit(std::size_t round, std::size_t segment, Rank source, Rank destination,
                   Action action) {
  require(program_.transfers.size() < program_.options.transfer_limit,
          Code::resource_limit, "collective exceeds the transfer budget");
  invariant(source < ranks_ && destination < ranks_ && source != destination, "invalid transfer");
  program_.transfers.push_back({round, segment, source, destination, action});
}

void Builder::generate() {
  for (std::size_t index = 0; index < program_.segments.size(); ++index) {
    switch (program_.algorithm) {
    case Algorithm::ring:
      ring(index);
      break;
    case Algorithm::double_tree:
    case Algorithm::hierarchical:
      tree(index);
      break;
    case Algorithm::pairwise:
      pairwise(index);
      break;
    default:
      throw Error(Code::internal_error, "unknown algorithm");
    }
  }
}

void Builder::group_rounds() {
  auto& transfers = program_.transfers;
  // Each segment is independent. Stable sorting preserves sibling order
  // in reductions, even when the tree height varies across segments.
  std::stable_sort(transfers.begin(), transfers.end(), [](const Transfer& a, const Transfer& b) {
    return a.round < b.round;
  });
  for (std::size_t first = 0; first < transfers.size();) {
    const auto original = transfers[first].round;
    std::size_t end = first;
    while (end < transfers.size() && transfers[end].round == original) {
      transfers[end].round = program_.rounds.size();
      ++end;
    }
    program_.rounds.push_back({first, end - first, 0, 0});
    first = end;
  }
}

void Builder::project() {
  const auto& limits = program_.options;
  program_.local.resize(ranks_);
  std::vector<std::bitset<max_ranks>> participants(program_.segments.size());
  for (std::size_t i = 0; i < participants.size(); ++i) {
    const auto& block = program_.segments[i].extent;
    for (Rank rank = 0; rank < ranks_; ++rank) {
      if (includes(block.source, rank) || includes(block.destination, rank)) {
        participants[i].set(rank);
      }
    }
  }
  for (std::size_t i = 0; i < program_.transfers.size(); ++i) {
    const auto& transfer = program_.transfers[i];
    participants[transfer.segment].set(transfer.source);
    participants[transfer.segment].set(transfer.destination);
    auto& sender = program_.local[transfer.source];
    auto& receiver = program_.local[transfer.destination];
    sender.events.push_back(i);
    receiver.events.push_back(i);
    const auto bytes = program_.segments[transfer.segment].wire_bytes;
    ++sender.stats.sends;
    ++receiver.stats.receives;
    if (transfer.action == Action::combine) {
      ++receiver.stats.combines;
    }
    sender.stats.sent_bytes = add<std::uint64_t>(sender.stats.sent_bytes, bytes);
    receiver.stats.received_bytes = add<std::uint64_t>(receiver.stats.received_bytes, bytes);
  }
  auto& estimate = program_.estimate;
  for (Rank rank = 0; rank < ranks_; ++rank) {
    auto& local = program_.local[rank];
    local.rank = rank;
    std::size_t cursor = 0;
    for (std::size_t i = 0; i < participants.size(); ++i) {
      if (participants[i].test(rank)) {
        local.slots.push_back({i, cursor});
        cursor = add(cursor, program_.segments[i].wire_bytes);
      }
    }
    const auto workspace = addressable(add(cursor, program_.layout.at(rank).output_bytes));
    require(workspace <= limits.rank_bytes, Code::resource_limit,
            "rank staging exceeds its per-rank byte budget");
    require(workspace <= limits.total_bytes - estimate.workspace_bytes, Code::resource_limit,
            "collective staging exceeds its global byte budget");
    estimate.workspace_bytes += workspace;
    estimate.largest_workspace_bytes = std::max(estimate.largest_workspace_bytes, workspace);
    local.stats.workspace_bytes = workspace;
  }
}

} // namespace aigpu::ccl::detail
