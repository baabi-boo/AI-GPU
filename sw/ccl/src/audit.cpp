// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

namespace aigpu::ccl::detail {
namespace {

void check_partition(const Program& program) {
  const auto& request = program.layout.request();
  const auto width = element_bytes(request.type);
  const auto payload_width = wire_width(request);
  std::size_t cursor = 0;
  for (std::size_t i = 0; i < program.layout.blocks().size(); ++i) {
    const auto& expected = program.layout.blocks()[i];
    std::size_t consumed = 0;
    std::size_t stripe = 0;
    while (cursor < program.segments.size() && program.segments[cursor].block == i) {
      const auto& segment = program.segments[cursor++];
      const auto& extent = segment.extent;
      invariant(extent.elements && extent.elements <= expected.elements - consumed,
                "invalid collective subdivision");
      invariant(extent.source == expected.source && extent.destination == expected.destination,
                "wrong collective owner");
      invariant(segment.stripe == stripe++, "out-of-order collective partition");
      const auto offset = multiply(consumed, width);
      invariant(extent.input_offset == add(expected.input_offset, offset)
                && extent.output_offset == add(expected.output_offset, offset),
                "noncontiguous segment");
      invariant(segment.wire_bytes == multiply(payload_width, extent.elements)
                && segment.wire_bytes <= program.options.packet_bytes,
                "incorrect segment wire size");
      consumed += extent.elements;
    }
    invariant(consumed == expected.elements, "incomplete collective partition");
  }
  invariant(cursor == program.segments.size(), "orphan collective segment");
}

void check_rounds(const Program& program) {
  std::size_t cursor = 0;
  std::uint64_t payload = 0;
  std::uint64_t duration = 0;
  for (std::size_t index = 0; index < program.rounds.size(); ++index) {
    const auto& round = program.rounds[index];
    invariant(round.first == cursor && round.count
              && round.count <= program.transfers.size() - cursor, "invalid round extent");
    std::uint64_t bytes = 0;
    for (std::size_t i = 0; i < round.count; ++i) {
      const auto& transfer = program.transfers[cursor++];
      invariant(transfer.round == index && transfer.segment < program.segments.size(),
                "invalid transfer coordinates");
      invariant(transfer.source < program.layout.ranks()
                && transfer.destination < program.layout.ranks()
                && transfer.source != transfer.destination, "invalid transfer endpoints");
      invariant(transfer.action == Action::copy || transfer.action == Action::combine,
                "invalid message action");
      bytes = add<std::uint64_t>(bytes, program.segments[transfer.segment].wire_bytes);
    }
    invariant(round.payload_bytes == bytes && round.estimated_ns, "incorrect round measurement");
    payload = add(payload, bytes);
    duration = add(duration, round.estimated_ns);
  }
  const auto& estimate = program.estimate;
  invariant(cursor == program.transfers.size() && cursor == estimate.transfers,
            "unassigned collective transfer");
  invariant(estimate.rounds == program.rounds.size() && estimate.segments == program.segments.size()
            && estimate.payload_bytes == payload && estimate.estimated_ns == duration,
            "inconsistent collective estimate");
}

void check_local(const Program& program, const LocalPlan& local) {
  const auto& extent = program.layout.at(local.rank);
  std::size_t input = 0;
  std::size_t output = 0;
  std::size_t offset = 0;
  const auto width = element_bytes(program.layout.request().type);
  std::size_t previous = 0;
  for (const auto& slot : local.slots) {
    invariant(slot.segment < program.segments.size() && slot.segment >= previous
              && slot.offset == offset, "invalid rank-local packet storage");
    previous = slot.segment + 1;
    const auto& segment = program.segments[slot.segment];
    const auto& block = segment.extent;
    offset = add(offset, segment.wire_bytes);
    const auto bytes = multiply(width, block.elements);
    if (includes(block.source, local.rank)) {
      invariant(input == block.input_offset, "rank input gap or overlap");
      input = add(input, bytes);
    }
    if (includes(block.destination, local.rank)) {
      invariant(output == block.output_offset, "rank output gap or overlap");
      output = add(output, bytes);
    }
  }
  invariant(input == extent.input_bytes && output == extent.output_bytes, "incomplete rank layout");
  invariant(add(offset, output) == local.stats.workspace_bytes, "incorrect rank staging budget");

  RankStats observed;
  previous = 0;
  for (const auto event : local.events) {
    invariant(event < program.transfers.size() && event >= previous, "invalid local event order");
    previous = event + 1;
    const auto& transfer = program.transfers[event];
    const auto bytes = program.segments[transfer.segment].wire_bytes;
    local.slot(transfer.segment);
    if (local.rank == transfer.source) {
      ++observed.sends;
      observed.sent_bytes = add<std::uint64_t>(observed.sent_bytes, bytes);
    } else {
      invariant(transfer.destination == local.rank, "event assigned to nonparticipant");
      ++observed.receives;
      observed.received_bytes = add<std::uint64_t>(observed.received_bytes, bytes);
      observed.combines += transfer.action == Action::combine;
    }
  }
  invariant(observed.sends == local.stats.sends && observed.receives == local.stats.receives
            && observed.sent_bytes == local.stats.sent_bytes
            && observed.received_bytes == local.stats.received_bytes
            && observed.combines == local.stats.combines, "incorrect rank traffic report");
}

using Contributors = std::bitset<max_ranks>;

void check_flow(const Program& program, std::size_t index, std::size_t first,
                const std::vector<std::size_t>& next) {
  const auto& block = program.segments[index].extent;
  const auto ranks = program.layout.ranks();
  Contributors expected;
  std::array<Contributors, max_ranks> contents;
  std::array<std::size_t, max_ranks> read;
  std::array<std::size_t, max_ranks> written;
  for (Rank rank = 0; rank < ranks; ++rank) {
    read[rank] = SIZE_MAX;
    written[rank] = SIZE_MAX;
    if (includes(block.source, rank)) {
      contents[rank].set(rank);
      expected.set(rank);
    }
  }
  for (std::size_t cursor = first; cursor != SIZE_MAX; cursor = next[cursor]) {
    const auto& transfer = program.transfers[cursor];
    const auto source = transfer.source;
    const auto destination = transfer.destination;
    const auto& packet = contents[source];
    auto& resident = contents[destination];
    invariant(written[source] != transfer.round && read[destination] != transfer.round,
              "intra-round dependency");
    read[source] = transfer.round;
    written[destination] = transfer.round;
    invariant(packet.any(), "transmission from an uninitialized relay");
    if (transfer.action == Action::combine) {
      invariant(block.source == every_rank && resident.any(), "combine without local contribution");
      invariant((resident & packet).none(), "rank contribution reduced more than once");
      resident |= packet;
    } else {
      invariant(packet == expected && resident != expected, "premature or redundant delivery");
      resident = packet;
    }
  }
  for (Rank rank = 0; rank < ranks; ++rank) {
    if (includes(block.destination, rank)) {
      invariant(contents[rank] == expected, "collective missing source contribution");
    }
  }
}

} // namespace

void audit(const Program& program) {
  check_partition(program);
  check_rounds(program);
  const auto ranks = program.layout.ranks();
  invariant(program.local.size() == ranks, "missing rank projection");
  std::size_t sends = 0;
  std::size_t receives = 0;
  std::size_t workspace = 0;
  for (Rank rank = 0; rank < ranks; ++rank) {
    const auto& local = program.local[rank];
    invariant(local.rank == rank, "misplaced rank projection");
    check_local(program, local);
    sends = add(sends, local.stats.sends);
    receives = add(receives, local.stats.receives);
    workspace = add(workspace, local.stats.workspace_bytes);
  }
  invariant(sends == program.transfers.size() && receives == sends,
            "unmatched rank transmissions");
  invariant(workspace == program.estimate.workspace_bytes, "incorrect collective workspace");

  // Traverse each segment's events in global order. Reverse insertion into
  // singly linked lists bounds the symbolic state to one segment at a time.
  std::vector<std::size_t> first(program.segments.size(), SIZE_MAX);
  std::vector<std::size_t> next(program.transfers.size());
  for (std::size_t i = next.size(); i > 0; --i) {
    const auto segment = program.transfers[i - 1].segment;
    next[i - 1] = first[segment];
    first[segment] = i - 1;
  }
  for (std::size_t i = 0; i < first.size(); ++i) {
    check_flow(program, i, first[i], next);
  }
}

} // namespace aigpu::ccl::detail
