// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/runtime.hpp>
#include <aigpu/health.h>
#include <aigpu/queue.h>

#include <optional>

namespace aigpu::b2::drm {

namespace impl {
struct Access;
struct DeviceState;
struct FileState;
struct LeaseState;
struct Object;
struct Mapping;
struct MonitorState;
}

class File;
class Lease;
class Region;

/// Partial progress on a chunked operation, in bytes. A virtual
/// transfer's guard is its VM revision. A direct guard is a data version.
struct Progress {
  std::uint64_t completed = 0;
  std::uint64_t guard = 0;
};

class DriverError final : public Error {
public:
  DriverError(int status, const char* operation, Progress progress = {});
  int status() const noexcept;
  Progress progress() const noexcept;

private:
  int status_;
  Progress progress_;
};

/// An explicitly synthetic PCI endpoint. Each file retains the device.
/// No kernel device is opened by this library.
class MockDevice final {
public:
  MockDevice() = default;
  static MockDevice probe(const ag_pci_image& image, std::uint32_t vectors,
                          std::optional<drm_aigpu_limits> limits = {});
  static MockDevice create(const drm_aigpu_resources& resources, std::uint32_t vectors,
                           std::optional<drm_aigpu_limits> limits = {});

  File open(std::uint32_t uid, bool administrator = false) const;
  void publish(const drm_aigpu_sample& sample) const;
  void audit() const;
  void unplug() const;

private:
  explicit MockDevice(std::shared_ptr<impl::DeviceState> state);
  std::shared_ptr<impl::DeviceState> state_;
};

enum class Control : std::uint8_t { drain, reset, resume };

/// Automatic service of demand misses. Prefer policies try the other
/// domain only if the first domain exceeds its lease quota.
/// Working-set service handles a complete transfer with the cached
/// rules selected through PageCache, initially without eviction.
enum class FaultPolicy : std::uint8_t {
  manual, system, local, prefer_system, prefer_local, working_set
};

/// Includes failed cleanup after unplug or loss of a context. Closing
/// the underlying file remains the final owner of driver resources.
struct Cleanup {
  std::uint64_t leases = 0;
  std::uint64_t objects = 0;
  std::uint64_t mappings = 0;
  std::uint64_t queues = 0;
  std::uint64_t errors = 0;
  int last_error = 0;
};

class File final {
public:
  File() = default;

  /// Connect an existing C transport. The token must keep opaque and
  /// the function pointer alive. The transport must be thread safe and
  /// nonthrowing. Grant this wrapper exclusive control of its contexts.
  static File connect(ag_endpoint endpoint, std::shared_ptr<void> lifetime);

  ag_snapshot snapshot() const;
  ag_event_batch events(std::uint64_t after = 0) const;
  void acknowledge(std::uint64_t cursor) const;
  std::uint64_t configure(std::uint64_t revision,
                          const std::vector<drm_aigpu_slice_spec>& slices) const;
  drm_aigpu_slice control(std::uint64_t revision, std::uint32_t slot, Control action) const;
  drm_aigpu_health health() const;
  std::uint64_t recover(const drm_aigpu_health& snapshot, drm_aigpu_quarantine clear) const;

  Lease reserve(const ag_placement& placement, FaultPolicy policy = FaultPolicy::manual) const;
  Cleanup cleanup() const;

private:
  friend class MockDevice;
  friend struct impl::Access;
  explicit File(std::shared_ptr<impl::FileState> state);
  std::shared_ptr<impl::FileState> state_;
};

struct MonitorResult {
  ag_summary summary;
  std::uint64_t cursor;
  std::uint32_t consumed;
  std::optional<std::uint32_t> average_uw;
};

/// Copies share a single cursor. Each poll consumes a bounded prefix
/// of the source journal without acknowledging file events.
class Monitor final {
public:
  explicit Monitor(File file, std::uint64_t max_interval_ns = 0);
  MonitorResult poll(std::uint32_t budget = DRM_AIGPU_HEALTH_DEPTH) const;
  MonitorResult snapshot() const;

private:
  std::shared_ptr<impl::MonitorState> state_;
};

enum class Domain : std::uint8_t { system, local, managed };

struct Placement {
  std::uint64_t begin = DRM_AIGPU_VA_BEGIN;
  std::uint64_t end = DRM_AIGPU_VA_END;
  std::uint64_t alignment = DRM_AIGPU_PAGE_BYTES;
  std::uint64_t before = 0;
  std::uint64_t after = 0;
  bool high = false;
};

/// Counters for operations issued by this lease. Device traffic and
/// aggregate private memory use are available separately via memory().
struct Statistics {
  std::uint64_t host_read_bytes = 0;
  std::uint64_t host_written_bytes = 0;
  std::uint64_t resolved_system = 0;
  std::uint64_t resolved_local = 0;
  std::uint64_t fallbacks = 0;
  std::uint64_t programs = 0;
  std::uint64_t failures = 0;
  std::uint64_t sweeps = 0;
  std::uint64_t attempts = 0;
  std::uint64_t retired = 0;
};

/// One private driver context and its queue lanes. Synchronous work
/// through the same lease is serialized, including complete programs.
class Lease final {
public:
  Lease() = default;
  drm_aigpu_context info() const;
  drm_aigpu_memory memory() const;
  ag_vm_snapshot mappings() const;
  Statistics statistics() const;
  FaultPolicy policy() const;
  void set_policy(FaultPolicy policy) const;
  std::optional<drm_aigpu_fault> fault() const;
  void resolve(const drm_aigpu_fault& fault, Domain where) const;
  void cancel(const drm_aigpu_fault& fault) const;

  /// Round storage up to whole pages. The returned logical byte range
  /// excludes padding, including when viewed through a mapping.
  Region allocate(std::size_t bytes, Domain where) const;
  bool owns(const Region& region) const noexcept;

private:
  friend class File;
  friend struct impl::Access;
  explicit Lease(std::shared_ptr<impl::LeaseState> state);
  std::shared_ptr<impl::LeaseState> state_;
};

/// A logical range and an optional pinned virtual mapping. Slices and
/// commands retain both the allocation and any mapping they reference.
class Region final {
public:
  Region() = default;
  std::size_t size() const noexcept;
  std::size_t offset() const noexcept;
  bool mapped() const noexcept;
  bool overlaps(const Region& other) const noexcept;
  bool contains(const Region& other) const noexcept;
  Region slice(std::size_t offset, std::size_t bytes) const;
  drm_aigpu_bo info() const;

  /// Map a complete allocation as read or read_write. Mappings may alias the same
  /// allocation. protect() changes the full mapping and seal() is permanent.
  Region map(Mode access = Mode::read_write, const Placement& options = {}) const;
  std::uint64_t address() const;
  Mode mode() const;
  void protect(Mode access) const;
  void seal() const;

  /// Use zero for the latest version. A nonzero expectation guards the
  /// underlying object's data even when the actual I/O is virtual.
  std::vector<std::uint8_t> read(std::uint64_t expected = 0) const;
  void write(const void* source, std::size_t bytes, std::uint64_t expected = 0) const;
  void fill(const void* pattern, std::size_t width, std::uint64_t expected = 0) const;

  /// Managed ranges must start at a page boundary and end at a page
  /// boundary or the logical end. The latter includes final-page padding.
  std::vector<ag_page_status> pages(bool clear_marks = false) const;
  void prefetch(Domain where) const;
  void discard(std::uint64_t expected = 0) const;

private:
  friend class Lease;
  friend struct impl::Access;
  Region(std::shared_ptr<impl::Object> object, std::shared_ptr<impl::Mapping> mapping,
         std::size_t offset, std::size_t size);

  std::shared_ptr<impl::Object> object_;
  std::shared_ptr<impl::Mapping> mapping_;
  std::size_t offset_ = 0;
  std::size_t size_ = 0;
};

} // namespace aigpu::b2::drm
