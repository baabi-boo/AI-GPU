// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/runtime.hpp>

namespace aigpu::b2 {

namespace detail {
class AddressState;
struct Domain;
struct VmAccess;
}

struct SpaceOptions {
  std::size_t base = 65536;
  std::size_t bytes = 1024 * 1024 * 1024;
  std::size_t page_size = 4096;
  std::size_t reservation_limit = 65536;
  std::size_t mapping_limit = 1048576;
  std::size_t fault_capacity = 64;
};

struct ReserveOptions {
  std::size_t alignment = 0;
  std::size_t leading_guard_pages = 0;
  std::size_t trailing_guard_pages = 0;

  /// Zero requests first-fit placement. A nonzero address must be exactly available.
  std::size_t address = 0;
};

enum class Permission : std::uint8_t {
  none,
  read,
  write,
  read_write
};

/// The address is an opaque runtime coordinate, never a dereferenceable host pointer.
class VirtualRange final {
public:
  VirtualRange() noexcept = default;
  VirtualRange slice(std::size_t offset, std::size_t size) const;
  std::uint64_t reservation_id() const noexcept;
  std::size_t address() const noexcept;
  std::size_t size() const noexcept;
  bool active() const;
  bool overlaps(const VirtualRange& other) const noexcept;

private:
  friend struct detail::VmAccess;
  VirtualRange(std::shared_ptr<detail::AddressState> state, std::uint64_t reservation,
               std::size_t base, std::size_t address, std::size_t length);

  std::shared_ptr<detail::AddressState> state_;
  std::uint64_t reservation_ = 0;
  std::size_t base_ = 0;
  std::size_t address_ = 0;
  std::size_t length_ = 0;
};

/// Opaque pool storage. Mappings retain their own references to the backing.
class PhysicalMemory final {
public:
  PhysicalMemory() noexcept = default;
  PhysicalMemory slice(std::size_t offset, std::size_t size) const;
  std::uint64_t allocation_id() const noexcept;
  std::size_t offset() const noexcept;
  std::size_t size() const noexcept;

private:
  friend struct detail::VmAccess;
  PhysicalMemory(std::shared_ptr<const detail::Domain> domain, Buffer buffer);

  std::shared_ptr<const detail::Domain> domain_;
  Buffer buffer_;
};

enum class MappingAction : std::uint8_t { map, commit, unmap, protect };

struct MappingEdit {
  MappingAction action;
  VirtualRange range;
  Permission permission;
  PhysicalMemory physical;

  static MappingEdit map(VirtualRange range, PhysicalMemory memory,
                         Permission permission = Permission::read_write);
  static MappingEdit commit(VirtualRange range, Permission permission = Permission::read_write);
  static MappingEdit unmap(VirtualRange range);
  static MappingEdit protect(VirtualRange range, Permission permission);
};

/// An unmapped run has allocation_id == 0. Mapped runs can have Permission::none.
struct MappingInfo {
  std::size_t address;
  std::size_t bytes;
  std::uint64_t allocation_id;
  std::size_t physical_offset;
  Permission permission;
};

struct SpaceStats {
  std::size_t reservations = 0;
  std::size_t reserved_bytes = 0;
  std::size_t guard_bytes = 0;
  std::size_t mappings = 0;
  std::size_t mapped_bytes = 0;
  std::size_t peak_reserved_bytes = 0;
  std::size_t peak_mapped_bytes = 0;
  std::uint64_t successful_edits = 0;
  std::uint64_t faults = 0;
  std::uint64_t dropped_faults = 0;
};

/// Faults refer to the first failing address of a data access.
struct AddressFault {
  std::uint64_t sequence;
  std::uint64_t reservation_id;
  std::size_t address;
  std::size_t argument;
  Mode mode;
  Code cause;
};

struct VirtualUse {
  VirtualRange range;
  Mode mode = Mode::read;
};

using VirtualFunction = std::function<void(Arguments& memory, Arguments& buffers)>;

enum class ReleaseMode : std::uint8_t { require_unmapped, discard_mappings };

/// A sparse, stream-ordered, host-backed address space bound to one runtime context.
class VirtualSpace final {
public:
  explicit VirtualSpace(const Stream& stream, const SpaceOptions& options = {});

  SpaceOptions options() const;
  SpaceStats stats() const;
  std::vector<AddressFault> take_faults() const;

  /// Reserve page-aligned address space without allocating the data storage.
  VirtualRange reserve(std::size_t bytes, const ReserveOptions& options = {}) const;
  PhysicalMemory allocate(std::size_t bytes) const;
  std::vector<MappingInfo> inspect(const VirtualRange& range) const;

  /// Apply the ordered edits together or leave all previous mappings unchanged.
  Command edit(std::vector<MappingEdit> changes) const;
  Command map(VirtualRange range, PhysicalMemory memory,
              Permission permission = Permission::read_write) const;
  Command commit(VirtualRange range, Permission permission = Permission::read_write) const;
  Command unmap(VirtualRange range) const;
  Command protect(VirtualRange range, Permission permission) const;
  Command release(VirtualRange reservation, ReleaseMode mode = ReleaseMode::require_unmapped) const;

  /// Resolve every virtual segment at execution and commit writes only on success.
  Command access(std::string label, std::vector<VirtualUse> memory,
                 std::vector<Use> buffers, VirtualFunction function) const;
  Command fill(VirtualRange destination, std::uint8_t value) const;
  Command copy(VirtualRange destination, VirtualRange source) const;
  Command copy(VirtualRange destination, Buffer source) const;
  Command copy(Buffer destination, VirtualRange source) const;

private:
  detail::AddressState& checked() const;
  std::shared_ptr<detail::AddressState> state_;
};

} // namespace aigpu::b2
