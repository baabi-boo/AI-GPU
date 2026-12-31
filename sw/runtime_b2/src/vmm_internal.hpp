// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/vmm.hpp>
#include "internal.hpp"

#include <iterator>
#include <map>
#include <mutex>

namespace aigpu::b2::detail {

struct VmAccess {
  static VirtualRange range(std::shared_ptr<AddressState> state, std::uint64_t id,
                            std::size_t address, std::size_t length) {
    return VirtualRange(std::move(state), id, address, address, length);
  }

  static const std::shared_ptr<AddressState>& state(const VirtualRange& range) noexcept {
    return range.state_;
  }

  static std::size_t base(const VirtualRange& range) noexcept {
    return range.base_;
  }

  static PhysicalMemory memory(std::shared_ptr<const Domain> domain, Buffer buffer) {
    return PhysicalMemory(std::move(domain), std::move(buffer));
  }

  static const std::shared_ptr<const Domain>& domain(const PhysicalMemory& memory) noexcept {
    return memory.domain_;
  }

  static const Buffer& buffer(const PhysicalMemory& memory) noexcept {
    return memory.buffer_;
  }
};

struct Mapping {
  std::size_t end;
  Buffer physical;
  Permission permission;
};

/// Non-overlapping runs keyed by the first virtual address, with exclusive ends.
class MappingSet final {
public:
  void check_hole(std::size_t begin, std::size_t end) const;
  void map(std::size_t begin, Buffer physical, Permission permission);
  void unmap(std::size_t begin, std::size_t end);
  void protect(std::size_t begin, std::size_t end, Permission permission);
  void coalesce();
  void swap(MappingSet& other) noexcept;
  std::size_t bytes() const noexcept;
  std::size_t count() const noexcept;

  /// Visitors see all runs and holes, clipped to the requested interval.
  template <typename Visitor>
  void visit(std::size_t begin, std::size_t end, Visitor visitor) const {
    auto it = entries_.upper_bound(begin);
    if (it != entries_.begin() && std::prev(it)->second.end > begin) {
      --it;
    }
    std::size_t cursor = begin;
    while (cursor < end) {
      if (it == entries_.end() || cursor < it->first) {
        const auto last = it == entries_.end() ? end : std::min(end, it->first);
        visitor(cursor, last - cursor, Buffer{}, Permission::none);
        cursor = last;
      } else {
        const auto last = std::min(end, it->second.end);
        auto memory = it->second.physical.slice(cursor - it->first, last - cursor);
        visitor(cursor, last - cursor, std::move(memory), it->second.permission);
        cursor = last;
        ++it;
      }
    }
  }

private:
  using Entries = std::map<std::size_t, Mapping>;
  void split(std::size_t address);
  void isolate(std::size_t begin, std::size_t end);

  Entries entries_;
  std::size_t bytes_ = 0;
};

struct Reservation {
  std::uint64_t id;
  std::size_t lower;
  std::size_t upper;
  std::size_t bytes;
  MappingSet mappings;
};

struct Segment {
  std::size_t argument;
  std::size_t offset;
  Buffer physical;
  Mode mode;
};

class AddressState final : public std::enable_shared_from_this<AddressState> {
public:
  AddressState(const Stream& stream, const SpaceOptions& options);

  SpaceStats stats() const;
  std::vector<AddressFault> take_faults();

  VirtualRange reserve(std::size_t bytes, const ReserveOptions& request);
  PhysicalMemory allocate(std::size_t bytes) const;
  bool active(const VirtualRange& range) const;
  std::vector<MappingInfo> inspect(const VirtualRange& range) const;

  void validate(const VirtualRange& range) const;
  void validate(const MappingEdit& edit) const;
  void validate_release(const VirtualRange& range) const;

  void edit(const std::vector<MappingEdit>& changes);
  void release(const VirtualRange& range, ReleaseMode mode);
  std::vector<Segment> resolve(const std::vector<VirtualUse>& uses);

  const SpaceOptions options;
  const std::shared_ptr<const Domain> domain;

private:
  using Reservations = std::map<std::size_t, Reservation>;

  Reservations::const_iterator lookup(const VirtualRange& range) const;
  std::size_t locate(std::size_t bytes, std::size_t alignment, std::size_t leading,
                     std::size_t trailing, std::size_t fixed) const;
  void check_length(std::size_t bytes) const;
  void apply(MappingSet& mappings, const MappingEdit& change) const;
  [[noreturn]] void fault(const VirtualUse& use, std::size_t address,
                          std::size_t argument, Code cause);

  const Stream stream_;
  mutable std::mutex mutex_;
  Reservations reservations_;
  std::uint64_t last_reservation_ = 0;
  SpaceStats stats_;
  std::vector<AddressFault> faults_;
  std::size_t fault_head_ = 0;
  std::size_t fault_count_ = 0;
};

} // namespace aigpu::b2::detail
