// SPDX-License-Identifier: Apache-2.0
#include "vmm_internal.hpp"

namespace aigpu::b2::detail {

void MappingSet::check_hole(std::size_t begin, std::size_t end) const {
  auto it = entries_.lower_bound(begin);
  require(it == entries_.end() || it->first >= end, Code::busy, "mapping overlaps existing run");
  require(it == entries_.begin() || std::prev(it)->second.end <= begin,
          Code::busy, "mapping starts inside existing run");
}

void MappingSet::map(std::size_t begin, Buffer physical, Permission permission) {
  const auto end = begin + physical.size();
  check_hole(begin, end);
  entries_.emplace(begin, Mapping{end, std::move(physical), permission});
  bytes_ += end - begin;
}

void MappingSet::split(std::size_t address) {
  auto it = entries_.lower_bound(address);
  if (it == entries_.begin() || (it != entries_.end() && it->first == address)) {
    return;
  }
  --it;
  auto& entry = it->second;
  if (address >= entry.end) {
    return;
  }
  const auto offset = address - it->first;
  auto left = entry.physical.slice(0, offset);
  auto right = entry.physical.slice(offset, entry.end - address);
  entries_.emplace(address, Mapping{entry.end, std::move(right), entry.permission});
  entry.end = address;
  entry.physical = std::move(left);
}

void MappingSet::isolate(std::size_t begin, std::size_t end) {
  split(begin);
  split(end);
  auto it = entries_.find(begin);
  std::size_t address = begin;
  while (address < end) {
    require(it != entries_.end() && it->first == address, Code::unmapped, "unmapped edit range");
    address = it->second.end;
    ++it;
  }
}

void MappingSet::unmap(std::size_t begin, std::size_t end) {
  isolate(begin, end);
  entries_.erase(entries_.find(begin), entries_.lower_bound(end));
  bytes_ -= end - begin;
}

void MappingSet::protect(std::size_t begin, std::size_t end, Permission permission) {
  isolate(begin, end);
  auto last = entries_.lower_bound(end);
  for (auto it = entries_.find(begin); it != last; ++it) {
    it->second.permission = permission;
  }
}

void MappingSet::coalesce() {
  auto it = entries_.begin();
  while (it != entries_.end()) {
    const auto next = std::next(it);
    if (next == entries_.end()) {
      break;
    }
    auto& left = it->second;
    const auto& right = next->second;
    if (left.end == next->first && left.permission == right.permission
        && Access::owner(left.physical) == Access::owner(right.physical)
        && left.physical.offset() + left.physical.size() == right.physical.offset()) {
      auto whole = Access::buffer(Access::owner(left.physical));
      left.physical = whole.slice(left.physical.offset(), right.end - it->first);
      left.end = right.end;
      entries_.erase(next);
    } else {
      it = next;
    }
  }
}

void MappingSet::swap(MappingSet& other) noexcept {
  entries_.swap(other.entries_);
  std::swap(bytes_, other.bytes_);
}

std::size_t MappingSet::bytes() const noexcept {
  return bytes_;
}

std::size_t MappingSet::count() const noexcept {
  return entries_.size();
}

void AddressState::validate(const MappingEdit& edit) const {
  validate(edit.range);
  check_length(edit.range.size());
  require(edit.range.address() % options.page_size == 0,
          Code::invalid_argument, "unaligned virtual mapping");
  const auto permission = edit.permission;
  require(permission == Permission::none || permission == Permission::read
          || permission == Permission::write || permission == Permission::read_write,
          Code::invalid_argument, "invalid virtual permission");
  if (edit.action == MappingAction::map) {
    require(edit.physical.size() > 0, Code::invalid_handle, "missing physical backing");
    require(VmAccess::domain(edit.physical) == domain,
            Code::wrong_context, "foreign physical memory");
    require(edit.physical.size() == edit.range.size()
            && edit.physical.offset() % options.page_size == 0,
            Code::invalid_argument, "mapping backing size or alignment");
    return;
  }
  require(edit.physical.size() == 0, Code::invalid_argument, "unexpected physical backing");
  require(edit.action == MappingAction::commit || edit.action == MappingAction::protect
          || edit.action == MappingAction::unmap,
          Code::invalid_argument, "invalid mapping operation");
  require(edit.action != MappingAction::unmap || permission == Permission::none,
          Code::invalid_argument, "unmap cannot set permissions");
}

void AddressState::apply(MappingSet& mappings, const MappingEdit& change) const {
  const auto begin = change.range.address();
  const auto end = begin + change.range.size();
  switch (change.action) {
  case MappingAction::map:
    mappings.map(begin, VmAccess::buffer(change.physical), change.permission);
    break;
  case MappingAction::commit: {
    mappings.check_hole(begin, end);
    // This work was already admitted, so a concurrent context close must let it drain.
    auto physical = Access::buffer(domain->pool->allocate(change.range.size()));
    mappings.map(begin, std::move(physical), change.permission);
    break;
  }
  case MappingAction::unmap:
    mappings.unmap(begin, end);
    break;
  case MappingAction::protect:
    mappings.protect(begin, end, change.permission);
    break;
  }
}

void AddressState::edit(const std::vector<MappingEdit>& changes) {
  std::lock_guard<std::mutex> lock(mutex_);
  std::map<std::size_t, MappingSet> snapshots;
  for (const auto& change : changes) {
    const auto current = lookup(change.range);
    require(current != reservations_.end(), Code::retired, "released mapping target");
    auto staged = snapshots.try_emplace(current->first, current->second.mappings);
    apply(staged.first->second, change);
  }

  auto count = stats_.mappings;
  auto bytes = stats_.mapped_bytes;
  for (auto& staged : snapshots) {
    auto& prior = reservations_.find(staged.first)->second.mappings;
    staged.second.coalesce();
    count = count - prior.count() + staged.second.count();
    bytes = bytes - prior.bytes() + staged.second.bytes();
  }
  require(count <= options.mapping_limit, Code::out_of_memory, "mapping run limit reached");
  for (auto& staged : snapshots) {
    reservations_.find(staged.first)->second.mappings.swap(staged.second);
  }
  stats_.mappings = count;
  stats_.mapped_bytes = bytes;
  stats_.peak_mapped_bytes = std::max(stats_.peak_mapped_bytes, bytes);
  ++stats_.successful_edits;
}

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

MappingEdit MappingEdit::map(VirtualRange range, PhysicalMemory memory, Permission permission) {
  return {MappingAction::map, std::move(range), permission, std::move(memory)};
}

MappingEdit MappingEdit::commit(VirtualRange range, Permission permission) {
  return {MappingAction::commit, std::move(range), permission, {}};
}

MappingEdit MappingEdit::unmap(VirtualRange range) {
  return {MappingAction::unmap, std::move(range), Permission::none, {}};
}

MappingEdit MappingEdit::protect(VirtualRange range, Permission permission) {
  return {MappingAction::protect, std::move(range), permission, {}};
}

Command VirtualSpace::edit(std::vector<MappingEdit> changes) const {
  auto& state = checked();
  detail::require(!changes.empty() && changes.size() <= 4096,
                  Code::invalid_argument, "expected 1 to 4096 mapping changes");
  for (const auto& change : changes) {
    state.validate(change);
  }
  return detail::Access::controlled(Kind::vm_edit, "edit mappings", {},
                                    [state = state_, changes = std::move(changes)](Arguments&) {
    state->edit(changes);
  }, {state.domain, true});
}

Command VirtualSpace::map(VirtualRange range, PhysicalMemory memory, Permission permission) const {
  return edit({MappingEdit::map(std::move(range), std::move(memory), permission)});
}

Command VirtualSpace::commit(VirtualRange range, Permission permission) const {
  return edit({MappingEdit::commit(std::move(range), permission)});
}

Command VirtualSpace::unmap(VirtualRange range) const {
  return edit({MappingEdit::unmap(std::move(range))});
}

Command VirtualSpace::protect(VirtualRange range, Permission permission) const {
  return edit({MappingEdit::protect(std::move(range), permission)});
}

} // namespace aigpu::b2
