// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../cache.hpp"
#include <aigpu/checkpoint.h>
#include <aigpu/drm_checkpoint.hpp>

namespace aigpu::b2::drm::impl {

using Bytes = std::vector<std::uint8_t>;

constexpr std::size_t block_size = DRM_AIGPU_PAGE_BYTES;
constexpr std::size_t max_object = 16U << 20;
constexpr std::size_t max_pages = ImageLimits{}.storage_bytes / block_size;
constexpr std::size_t max_name = 63;
constexpr std::size_t header_size = 32;
constexpr std::size_t checksum_size = 4;
constexpr std::size_t object_size = 8;
constexpr std::size_t mapping_size = 16;
constexpr std::size_t view_size = 16;
constexpr std::size_t payload_size = 20;
constexpr std::size_t page_size = 4 + payload_size;
constexpr std::size_t change_size = 12;

inline void syntax(bool condition, const char* reason) {
  require(condition, Code::malformed_data, reason);
}

inline void check_counts(std::size_t bindings, std::size_t pages, std::size_t bytes, ImageLimits limits) {
  require(pages <= std::min(max_pages, limits.storage_bytes / block_size),
          Code::out_of_range, "DRM checkpoint storage limit exceeded");
  require(bindings <= std::min(ImageLimits{}.bindings, limits.bindings),
          Code::out_of_range, "DRM checkpoint binding limit exceeded");
  require(bytes <= std::min(ImageLimits{}.encoded_bytes, limits.encoded_bytes),
          Code::out_of_range, "DRM checkpoint archive limit exceeded");
}

struct Packed {
  std::uint64_t literal;
  std::uint64_t repeated;
  Bytes data;
};

using Content = std::shared_ptr<const Packed>;

struct Block {
  Location location;
  Advice advice;
  Content content;
};

struct ImageObject {
  Domain domain;
  bool sealed;
  std::size_t bytes;
  std::size_t first;

  std::size_t pages() const {
    return (bytes + block_size - 1) / block_size;
  }

  std::size_t storage() const {
    return pages() * block_size;
  }
};

struct Mount {
  std::size_t object;
  Mode mode;
  std::uint64_t address;
};

struct View {
  std::string name;
  std::size_t object;
  std::size_t mapping; // one-based, zero for direct
  std::size_t offset;
  std::size_t bytes;
};

struct Image {
  std::vector<ImageObject> objects;
  std::vector<Mount> mappings;
  std::vector<View> views;
  std::vector<Block> blocks;

  const ImageObject& object(std::size_t index) const;
  const View& find(std::string_view name) const;
  ViewInfo info(const View& view) const;
  void validate_layout() const;
  void validate_pages() const;
  std::size_t extent() const;
};

struct Restored {
  Lease lease;
  std::vector<Binding> bindings;
};

struct Change {
  std::size_t page;
  std::optional<Location> location;
  std::optional<Advice> advice;
  Content content;
};

struct Patch {
  std::uint32_t base;
  std::uint32_t result;
  std::size_t pages;
  std::vector<Change> changes;

  DeltaTotals totals() const;
  std::size_t extent() const;
};

bool compatible(const Image& a, const Image& b);
bool same(const Advice& a, const Advice& b);
bool same(const Content& a, const Content& b);
bool valid_name(std::string_view name);
Content pack(const drm_aigpu_block& block);
std::array<std::uint8_t, block_size> expand(const Packed& content);

Location placement(Location source, Domain domain, StoragePolicy policy);
Advice preference(Advice source, StoragePolicy policy);
ImageTotals summarize(const Image& image, StoragePolicy policy);

template <typename T>
const T& lookup(const std::vector<T>& entries, std::string_view name) {
  auto it = std::lower_bound(entries.begin(), entries.end(), name,
                             [](const T& view, std::string_view key) { return view.name < key; });
  require(it != entries.end() && it->name == name, Code::invalid_argument,
          "unknown DRM checkpoint binding");
  return *it;
}

} // namespace aigpu::b2::drm::impl
