// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::drm {
namespace impl {

Location placement(Location source, Domain domain, StoragePolicy policy) {
  if (policy == StoragePolicy::system && source == Location::local) {
    return Location::system;
  }
  if (policy == StoragePolicy::cold && domain == Domain::managed && source != Location::absent) {
    return Location::saved;
  }
  return source;
}

Advice preference(Advice source, StoragePolicy policy) {
  if (policy == StoragePolicy::system && source.preferred == Domain::local) {
    source.preferred = Domain::system;
  }
  return source;
}

ImageTotals summarize(const Image& image, StoragePolicy policy) {
  require(policy == StoragePolicy::exact || policy == StoragePolicy::system
              || policy == StoragePolicy::cold,
          Code::invalid_argument, "invalid DRM checkpoint storage policy");
  ImageTotals totals;
  totals.bindings = image.views.size();
  totals.objects = image.objects.size();
  totals.mappings = image.mappings.size();
  totals.pages = image.blocks.size();
  totals.storage_bytes = totals.pages * block_size;
  for (const auto& mount : image.mappings) {
    totals.virtual_bytes += image.objects[mount.object].storage();
  }
  for (const auto& object : image.objects) {
    totals.logical_bytes += object.bytes;
    if (object.domain == Domain::managed) {
      totals.managed_bytes += object.storage();
    }
    for (std::size_t i = 0; i < object.pages(); ++i) {
      const auto& block = image.blocks[object.first + i];
      totals.encoded_bytes += block.content->data.size();
      auto where = placement(block.location, object.domain, policy);
      if (block.advice.retain && (where == Location::local || where == Location::system)) {
        totals.retained_bytes += block_size;
      }
      switch (where) {
      case Location::absent:
        totals.absent_bytes += block_size;
        break;
      case Location::saved:
        totals.saved_bytes += block_size;
        totals.saved_encoded_bytes += block.content->data.size();
        break;
      case Location::system:
        totals.system_bytes += block_size;
        break;
      case Location::local:
        totals.local_bytes += block_size;
        break;
      }
    }
  }
  return totals;
}

static Bytes read(const Image& image, const View& view, std::size_t offset, std::size_t bytes) {
  detail::check_range(view.bytes, offset, bytes);
  const auto& object = image.objects[view.object];
  offset += view.offset;
  Bytes result(bytes);
  auto out = result.begin();
  while (bytes) {
    auto index = object.first + offset / block_size;
    auto start = offset % block_size;
    auto count = std::min(bytes, block_size - start);
    const auto& content = *image.blocks[index].content;
    if (!content.data.empty()) {
      auto page = expand(content);
      std::copy_n(page.begin() + start, count, out);
    }
    offset += count;
    bytes -= count;
    out += count;
  }
  return result;
}

} // namespace impl

using impl::valid;

Checkpoint::Checkpoint(std::shared_ptr<const impl::Image> state)
  : state_(std::move(state)) {
}

ImageTotals Checkpoint::totals(StoragePolicy storage) const {
  return impl::summarize(*valid(state_, "empty DRM checkpoint"), storage);
}

std::vector<ViewInfo> Checkpoint::views() const {
  const auto& image = *valid(state_, "empty DRM checkpoint");
  std::vector<ViewInfo> result;
  result.reserve(image.views.size());
  for (const auto& view : image.views) {
    result.push_back(image.info(view));
  }
  return result;
}

ViewInfo Checkpoint::view(std::string_view name) const {
  const auto& image = *valid(state_, "empty DRM checkpoint");
  return image.info(image.find(name));
}

ObjectInfo Checkpoint::object(std::size_t index) const {
  const auto& object = valid(state_, "empty DRM checkpoint")->object(index);
  return {object.domain, object.sealed, object.bytes, object.storage(), object.pages()};
}

ImagePage Checkpoint::page(std::size_t object, std::size_t index) const {
  const auto& image = *valid(state_, "empty DRM checkpoint");
  const auto& descriptor = image.object(object);
  impl::require(index < descriptor.pages(), Code::out_of_range, "invalid DRM checkpoint page");
  const auto& block = image.blocks[descriptor.first + index];
  return {block.location, block.advice, block.content->data.size()};
}

impl::Bytes Checkpoint::read(std::string_view name) const {
  const auto& image = *valid(state_, "empty DRM checkpoint");
  const auto& view = image.find(name);
  return impl::read(image, view, 0, view.bytes);
}

impl::Bytes Checkpoint::read(std::string_view name, std::size_t offset, std::size_t bytes) const {
  const auto& image = *valid(state_, "empty DRM checkpoint");
  return impl::read(image, image.find(name), offset, bytes);
}

} // namespace aigpu::b2::drm
