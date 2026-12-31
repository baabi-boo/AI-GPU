// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/runtime.hpp>

namespace aigpu::b2 {

namespace detail {
class ManagedState;
}

struct ManagedOptions {
  std::size_t page_size = 4096;
  std::size_t resident_limit = 16 * 1024 * 1024;
};

enum class Location : std::uint8_t { backing, pool };
enum class Preference : std::uint8_t { automatic, backing, pool };

struct Advice {
  Preference preferred = Preference::automatic;
  bool read_mostly = false;
  std::size_t read_ahead = 0;
};

struct PageInfo {
  std::size_t offset;
  std::size_t bytes;
  Location location;
  bool dirty;
  Advice advice;
  std::uint64_t last_access;
};

struct ManagedStats {
  std::size_t pages = 0;
  std::size_t resident_pages = 0;
  std::size_t dirty_pages = 0;
  std::size_t peak_resident_pages = 0;
  std::uint64_t page_ins = 0;
  std::uint64_t writebacks = 0;
  std::uint64_t evictions = 0;
  std::uint64_t demand_misses = 0;
  std::uint64_t demand_hits = 0;
  std::uint64_t read_ahead_pages = 0;
  std::uint64_t host_mappings = 0;
  bool mapped = false;
};

/// Direct host mapping. It excludes managed commands until released.
class HostMapping final {
public:
  HostMapping() noexcept = default;
  HostMapping(const HostMapping&) = delete;
  HostMapping& operator=(const HostMapping&) = delete;
  HostMapping(HostMapping&& other) noexcept;
  HostMapping& operator=(HostMapping&& other) noexcept;
  ~HostMapping();

  std::size_t size() const noexcept;
  const std::uint8_t* read() const &;
  const std::uint8_t* read() const && = delete;
  std::uint8_t* write() &;
  void close() noexcept;

private:
  friend class ManagedBuffer;
  HostMapping(std::shared_ptr<detail::ManagedState> state, std::size_t offset,
              std::size_t size, Mode mode);

  std::shared_ptr<detail::ManagedState> state_;
  std::uint8_t* data_ = nullptr;
  std::size_t size_ = 0;
  Mode mode_ = Mode::read;
};

using ManagedFunction = std::function<void(Arguments& memory, Arguments& buffers)>;

/// Demand-paged storage with an anonymous host mapping and a bounded context-pool cache.
class ManagedBuffer final {
public:
  ManagedBuffer() noexcept = default;
  static ManagedBuffer allocate(const Stream& stream, std::size_t bytes,
                                const ManagedOptions& options = {});

  ManagedBuffer slice(std::size_t offset, std::size_t size) const;
  std::size_t offset() const noexcept;
  std::size_t size() const noexcept;
  bool overlaps(const ManagedBuffer& other) const noexcept;

  /// Statistics are allocation-wide. Page information covers all pages touched by the view.
  ManagedStats stats() const;
  std::vector<PageInfo> pages() const;

  /// The caller synchronizes preceding commands before acquiring a mapping.
  HostMapping map(Mode mode) const;

  /// Prefetch, advise and flush operate on whole pages intersecting the view.
  Command prefetch(Location target) const;
  Command advise(Advice advice) const;
  Command flush() const;

  /// The managed view appears as argument zero of the first argument list.
  Command access(std::string label, Mode mode, std::vector<Use> buffers,
                 ManagedFunction function) const;
  Command copy_from(Buffer source) const;
  Command copy_to(Buffer destination) const;
  Command fill(std::uint8_t value) const;

private:
  ManagedBuffer(std::shared_ptr<detail::ManagedState> state, std::size_t offset,
                std::size_t size);
  detail::ManagedState& checked() const;

  std::shared_ptr<detail::ManagedState> state_;
  std::size_t offset_ = 0;
  std::size_t size_ = 0;
};

} // namespace aigpu::b2
