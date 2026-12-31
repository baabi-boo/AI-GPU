// SPDX-License-Identifier: Apache-2.0
#include "address.hpp"
#include "projection.hpp"
#include "../src/common.hpp"

namespace aigpu::ccl::resident::detail {
namespace {

using ccl::detail::add;
using ccl::detail::invariant;
using ccl::detail::multiply;
using ccl::detail::require;

struct Interval {
  std::size_t start;
  std::size_t end;
  std::size_t arena;
};

std::vector<Interval> ranges(const Projection& projection, bool input) {
  const auto& plan = projection.program.tensor().plan();
  const auto rank = projection.rank;
  std::vector<Interval> result;
  for (const auto& slot : plan.local(rank).slots) {
    const auto& segment = plan.segments()[slot.segment];
    const auto& block = segment.extent;
    const auto owner = input ? block.source : block.destination;
    if (owner != every_rank && owner != rank) {
      continue;
    }
    const auto first = input ? block.input_offset : block.output_offset;
    const auto bytes = multiply(block.elements, projection.scalar_bytes);
    invariant(first % projection.scalar_bytes == 0 && bytes > 0, "invalid tensor segment extent");
    invariant(slot.offset <= projection.storage.arena
              && segment.wire_bytes <= projection.storage.arena - slot.offset,
              "tensor segment escapes device arena");
    result.push_back({first, add(first, bytes), slot.offset});
  }
  std::sort(result.begin(), result.end(), [](const Interval& a, const Interval& b) {
    return a.start < b.start;
  });
  return result;
}

void append(Table& result, const Projection& projection, const Region& region,
            const Interval& interval, std::size_t first, std::size_t stride) {
  const auto column = (first - region.packed_offset) % region.row_bytes;
  const auto row = (first - region.packed_offset) / region.row_bytes;
  const auto origin = add(region.first_byte, multiply(row, stride));
  const auto width = projection.scalar_bytes;
  const auto element = first / width;
  const auto arena = add(interval.arena,
                         multiply((first - interval.start) / width, projection.wire_bytes));

  // Adjacent packet cuts in one tensor region often have consecutive
  // wire storage. Keep a single mapping when both address functions
  // continue across the cut.
  if (!result.empty()) {
    const auto& previous = result.back();
    const std::size_t delta = element - previous.first;
    const auto cursor = add(std::size_t(previous.column), multiply(delta, width));
    if (previous.row == region.row_bytes && previous.stride == stride
        && cursor % region.row_bytes == column
        && add(std::size_t(previous.origin), multiply(cursor / region.row_bytes, stride)) == origin
        && add(std::size_t(previous.arena), multiply(delta, projection.wire_bytes)) == arena) {
      return;
    }
  }
  require(result.size() < UINT32_MAX, Code::resource_limit, "too many resident tensor intervals");
  require(result.size() < projection.options.workspace_bytes / sizeof(abi::Mapping),
          Code::resource_limit, "resident mapping exceeds workspace limit");
  result.push_back({element, arena, origin, column, region.row_bytes, stride});
}

} // namespace

Table mappings(const Projection& projection, Side side) {
  const auto input = side == Side::input;
  const auto& layout = input ? projection.program.tensor().input(projection.rank)
                             : projection.program.tensor().output(projection.rank);
  Table result;
  auto region = layout.regions().begin();
  std::size_t cursor = 0;
  for (const auto& part : ranges(projection, input)) {
    invariant(part.start == cursor && part.end <= layout.bytes(), "resident tensor coverage gap");
    while (cursor < part.end) {
      invariant(region != layout.regions().end() && region->packed_offset <= cursor,
                "missing resident tensor region");
      const auto end = add(region->packed_offset, multiply(region->rows, region->row_bytes));
      invariant(cursor < end, "empty resident tensor region");
      append(result, projection, *region, part, cursor, layout.stride_bytes());
      cursor = std::min(part.end, end);
      if (cursor == end) {
        ++region;
      }
    }
  }
  invariant(cursor == layout.bytes() && region == layout.regions().end(),
            "incomplete resident tensor projection");
  return result;
}

Location locate(const Projection& projection, Side side, std::size_t index) {
  require(side == Side::input || side == Side::output, Code::invalid_argument,
          "unknown resident tensor side");
  const auto& table = side == Side::input ? projection.pack : projection.publish;
  const auto& storage = projection.storage;
  const auto bytes = side == Side::input ? storage.input : storage.output;
  require(index < bytes / projection.scalar_bytes, Code::invalid_shape,
          "resident element outside tensor");
  abi::Address result{};
  invariant(abi::locate(table.data(), static_cast<std::uint32_t>(table.size()), index,
                        projection.scalar_bytes, projection.wire_bytes, bytes,
                        storage.arena, result), "invalid resident address mapping");
  return {static_cast<std::size_t>(result.tensor), static_cast<std::size_t>(result.arena)};
}

} // namespace aigpu::ccl::resident::detail
