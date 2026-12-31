// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm_cache.hpp>

#include <iosfwd>
#include <string_view>

namespace aigpu::b2::drm {

namespace impl {
struct Image;
struct JournalState;
struct Patch;
struct Restored;
}

struct Binding {
  std::string name;
  Region region;
  std::uint64_t expected = 0;
};

/// Per-operation ceilings in addition to the format's fixed limits.
/// storage_bytes counts whole objects rounded up to pages, including holes.
struct ImageLimits {
  std::size_t storage_bytes = 96U << 20;
  std::size_t encoded_bytes = 128U << 20;
  std::size_t bindings = 1024;
};

/// One named view. An object index counts from zero in order of first
/// occurrence among the sorted names. Addresses include the view offset.
struct ViewInfo {
  std::string name;
  std::size_t object;
  std::size_t offset;
  std::size_t bytes;
  std::optional<std::uint64_t> address;
  Mode mode;
};

struct ObjectInfo {
  Domain domain;
  bool sealed;
  std::size_t logical_bytes;
  std::size_t storage_bytes;
  std::size_t pages;
};

struct ImagePage {
  Location location;
  Advice advice;
  std::size_t encoded_bytes;
};

/// Byte counts include padding except for logical_bytes. Encoded
/// counts exclude line masks and other archive and driver metadata.
struct ImageTotals {
  std::size_t bindings = 0;
  std::size_t mappings = 0;
  std::size_t objects = 0;
  std::size_t pages = 0;
  std::size_t logical_bytes = 0;
  std::size_t storage_bytes = 0;
  std::size_t virtual_bytes = 0;
  std::size_t system_bytes = 0;
  std::size_t local_bytes = 0;
  std::size_t managed_bytes = 0;
  std::size_t saved_bytes = 0;
  std::size_t saved_encoded_bytes = 0;
  std::size_t absent_bytes = 0;
  std::size_t encoded_bytes = 0;
  std::size_t retained_bytes = 0; // resident pages under RETAIN
};

/// Exact preserves the source page placements. System converts all
/// local reservations, resident pages and preferences to SYSTEM. Cold
/// saves every committed managed page while retaining its advice.
enum class StoragePolicy : std::uint8_t { exact, system, cold };

struct RestoreOptions {
  StoragePolicy storage = StoragePolicy::exact;
  /// Empty preserves the recorded addresses. Otherwise remap into
  /// the supplied window using the placement rules for each allocation.
  std::optional<Placement> relocate;
  FaultPolicy policy = FaultPolicy::manual;
  /// Compare every restored page with the expected bytes and metadata
  /// before publishing. Requires PAGE_IMAGE on the destination.
  bool readback = true;
};

/// A self-contained fresh context with named direct or mapped views.
/// The returned handles use ordinary Lease and Region shared ownership.
class Restored final {
public:
  Lease lease() const;
  Region at(std::string_view name) const;
  std::vector<Binding> bindings() const;

private:
  friend class Checkpoint;
  explicit Restored(std::shared_ptr<const impl::Restored> state);
  std::shared_ptr<const impl::Restored> state_;
};

class Delta;

/// An immutable, portable host copy of selected allocations and
/// aliases. Capturing acquires the lease lock. Arrange dependencies
/// before capture if enqueued commands must be reflected in the image.
class Checkpoint final {
public:
  /// Include at least one whole view of each backing allocation.
  /// Nonzero expectations guard object data versions, including aliases.
  static Checkpoint capture(const Lease& lease, std::vector<Binding> bindings,
                            ImageLimits limits = {});

  /// Synchronous no-fault observation of one live private range. Does
  /// not refresh access marks, LRU stamps or lease transfer counters.
  static std::vector<std::uint8_t> inspect(const Region& region, std::uint64_t expected = 0);

  static Checkpoint decode(const void* data, std::size_t bytes, ImageLimits limits = {});
  static Checkpoint load(std::istream& input, ImageLimits limits = {});
  std::vector<std::uint8_t> encode() const;
  void save(std::ostream& output) const;
  std::size_t size() const;

  /// CRC-32 of the canonical archive excluding its four-byte checksum.
  /// Detects accidental corruption only. No confidentiality or authenticity.
  std::uint32_t checksum() const;

  ImageTotals totals(StoragePolicy storage = StoragePolicy::exact) const;
  std::vector<ViewInfo> views() const;
  ViewInfo view(std::string_view name) const;
  ObjectInfo object(std::size_t index) const;
  ImagePage page(std::size_t object, std::size_t index) const;
  std::vector<std::uint8_t> read(std::string_view name) const;
  std::vector<std::uint8_t> read(std::string_view name, std::size_t offset, std::size_t bytes) const;

  /// A new lease is published only on success. Restoring any saved
  /// pages needs at least one page of resident staging within the lease.
  Restored restore(const File& file, const ag_placement& placement,
                   const RestoreOptions& options = {}) const;

  /// Compare two images of the same layout. This includes the binding
  /// table, virtual addresses, access rights and object descriptions.
  Delta since(const Checkpoint& base) const;
  Checkpoint apply(const Delta& changes, ImageLimits limits = {}) const;

private:
  friend struct impl::JournalState;
  explicit Checkpoint(std::shared_ptr<const impl::Image> state);
  std::shared_ptr<const impl::Image> state_;
};

struct DeltaTotals {
  std::size_t modified_pages = 0;
  std::size_t content_changed = 0;
  std::size_t placement_changed = 0;
  std::size_t advice_changed = 0;
  std::size_t encoded_bytes = 0;
};

/// A bounded incremental archive. A metadata-only change reuses the
/// base payload. Unmodified pages are shared across applied images.
class Delta final {
public:
  static Delta decode(const void* data, std::size_t bytes, ImageLimits limits = {});
  static Delta load(std::istream& input, ImageLimits limits = {});
  std::vector<std::uint8_t> encode() const;
  void save(std::ostream& output) const;
  std::size_t size() const;
  std::uint32_t base_checksum() const;
  std::uint32_t result_checksum() const;
  DeltaTotals totals() const;

private:
  friend class Checkpoint;
  explicit Delta(std::shared_ptr<const impl::Patch> state);
  std::shared_ptr<const impl::Patch> state_;
};

} // namespace aigpu::b2::drm
