// SPDX-License-Identifier: Apache-2.0
#include "workspace.hpp"

#include <numeric>
#include <set>

namespace aigpu::b2::native::impl {
namespace {

bool overlaps(const PlacementInfo& a, const PlacementInfo& b) {
  return a.first_stage <= b.last_stage && b.first_stage <= a.last_stage;
}

void validate_slots(Workspace& workspace, std::vector<Scratch> slots, std::size_t stages) {
  require(!slots.empty(), Code::invalid_argument, "empty native scratch table");
  require(slots.size() <= 1024, Code::out_of_range, "too many native scratch slots");
  std::set<std::string> names;
  for (auto& slot : slots) {
    require(!slot.name.empty() && slot.name.size() <= 256 && slot.name.find('\0') == std::string::npos,
            Code::invalid_argument, "invalid native scratch name");
    require(names.insert(slot.name).second, Code::invalid_argument, "duplicate native scratch name");
    require(power_of_two(slot.alignment) && slot.bytes > 0, Code::invalid_argument,
            "invalid native scratch layout");
    workspace.sum_bytes = checked_add(workspace.sum_bytes, slot.bytes);
    workspace.alignment = std::max(workspace.alignment, slot.alignment);
    workspace.placements.push_back({std::move(slot), 0, stages, 0});
  }
}

void liveness(Workspace& workspace, const std::vector<Stage>& stages) {
  for (std::size_t i = 0; i < stages.size(); ++i) {
    const auto& stage = stages[i];
    std::set<std::size_t> pointers;
    std::set<std::size_t> slots;
    for (const auto& arg : stage.scratch) {
      require(arg.slot < workspace.placements.size(), Code::out_of_range, "unknown scratch slot");
      require(arg.mode == Mode::read || arg.mode == Mode::write || arg.mode == Mode::read_write,
              Code::invalid_argument, "invalid scratch access mode");
      Access::check_address(stage.params, arg.offset);
      require(pointers.insert(arg.offset).second, Code::invalid_argument, "duplicate pointer field");
      require(slots.insert(arg.slot).second, Code::invalid_argument, "duplicate scratch binding");
      auto& slot = workspace.placements[arg.slot];
      if (slot.first_stage == stages.size()) {
        require(arg.mode == Mode::write, Code::invalid_argument, "scratch read before initialization");
        slot.first_stage = i;
      }
      slot.last_stage = i;
    }
  }

  std::vector<std::size_t> pressure(stages.size());
  for (const auto& slot : workspace.placements) {
    require(slot.first_stage < stages.size(), Code::invalid_argument, "unused scratch slot");
    for (auto i = slot.first_stage; i <= slot.last_stage; ++i) {
      pressure[i] += slot.slot.bytes;
    }
  }
  workspace.peak_live = *std::max_element(pressure.begin(), pressure.end());
}

enum class Order { chronological, size };

std::vector<std::size_t> indices(const Workspace& plan, Order order) {
  std::vector<std::size_t> sorted(plan.placements.size());
  std::iota(sorted.begin(), sorted.end(), 0);
  std::stable_sort(sorted.begin(), sorted.end(), [&](auto a, auto b) {
    const auto& first = plan.placements[a];
    const auto& second = plan.placements[b];
    if (order == Order::chronological && first.first_stage != second.first_stage) {
      return first.first_stage < second.first_stage;
    }
    if (first.slot.bytes != second.slot.bytes) {
      return first.slot.bytes > second.slot.bytes;
    }
    return first.slot.alignment > second.slot.alignment;
  });
  return sorted;
}

std::size_t first_fit(const PlacementInfo& requested,
                      const std::vector<const PlacementInfo*>& placed) {
  std::size_t start = 0;
  for (const auto* other : placed) {
    if (!overlaps(*other, requested)) {
      continue;
    }
    if (start <= other->offset && requested.slot.bytes <= other->offset - start) {
      break;
    }
    const auto end = other->offset + other->slot.bytes;
    if (end > start) {
      start = round_up(end, requested.slot.alignment);
    }
  }
  return start;
}

Workspace pack(Workspace workspace, Order order) {
  std::vector<const PlacementInfo*> placed;
  placed.reserve(workspace.placements.size());
  for (auto index : indices(workspace, order)) {
    auto& slot = workspace.placements[index];
    slot.offset = first_fit(slot, placed);
    workspace.bytes = std::max(workspace.bytes, checked_add(slot.offset, slot.slot.bytes));
    auto it = std::upper_bound(placed.begin(), placed.end(), slot.offset,
                               [](auto offset, auto* item) { return offset < item->offset; });
    placed.insert(it, &slot);
  }
  return workspace;
}

void verify(const Workspace& workspace) {
  require(workspace.peak_live <= workspace.bytes, Code::internal_error, "scratch pressure mismatch");
  for (std::size_t i = 0; i < workspace.placements.size(); ++i) {
    const auto& a = workspace.placements[i];
    require(a.offset % a.slot.alignment == 0 && a.offset <= workspace.bytes
            && a.slot.bytes <= workspace.bytes - a.offset,
            Code::internal_error, "invalid scratch placement");
    for (std::size_t j = 0; j < i; ++j) {
      const auto& b = workspace.placements[j];
      require(!overlaps(a, b) || a.offset >= b.offset + b.slot.bytes
              || b.offset >= a.offset + a.slot.bytes,
              Code::internal_error, "live scratch placements overlap");
    }
  }
}

} // namespace

Workspace plan_workspace(std::vector<Scratch> slots, const std::vector<Stage>& stages) {
  Workspace pending;
  validate_slots(pending, std::move(slots), stages.size());
  liveness(pending, stages);
  Workspace best;
  for (auto order : {Order::size, Order::chronological}) {
    try {
      auto candidate = pack(pending, order);
      if (!best.bytes || candidate.bytes < best.bytes) {
        best = std::move(candidate);
      }
      if (best.bytes == pending.peak_live) {
        break;
      }
    } catch (const Error& error) {
      if (error.code() != Code::out_of_range) {
        throw;
      }
      // The other packing order may avoid address overflow near SIZE_MAX.
    }
  }
  require(best.bytes != 0, Code::out_of_range, "scratch placement overflow");
  verify(best);
  return best;
}

} // namespace aigpu::b2::native::impl
