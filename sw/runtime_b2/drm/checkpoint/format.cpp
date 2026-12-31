// SPDX-License-Identifier: Apache-2.0
#include "archive.hpp"

namespace aigpu::b2::drm {
namespace {

using impl::Image;
using impl::Reader;
using impl::syntax;

void objects(Reader& reader, Image& image, std::size_t count, std::size_t pages) {
  image.objects.reserve(count);
  std::size_t first = 0;
  for (std::size_t i = 0; i < count; ++i) {
    auto bytes = reader.get(4);
    auto domain = reader.get(1);
    auto sealed = reader.flag();
    reader.zeros(2);
    syntax(bytes && bytes <= impl::max_object, "invalid DRM archive object size");
    syntax(domain <= static_cast<unsigned>(Domain::managed), "invalid DRM archive domain");
    image.objects.push_back({static_cast<Domain>(domain), sealed, bytes, first});
    first += image.objects.back().pages();
    syntax(first <= pages, "too many pages in DRM archive objects");
  }
  syntax(first == pages, "missing pages in DRM archive objects");
}

void mounts(Reader& reader, Image& image, std::size_t count) {
  image.mappings.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    auto object = reader.get(4);
    auto mode = reader.flag() ? Mode::read_write : Mode::read;
    reader.zeros(3);
    image.mappings.push_back({object, mode, reader.address()});
  }
}

void read_views(Reader& reader, Image& image, std::size_t count) {
  image.views.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    auto object = reader.get(4);
    auto mapping = reader.get(2);
    auto length = reader.get(2);
    auto offset = reader.get(4);
    auto bytes = reader.get(4);
    image.views.push_back({reader.name(length), object, mapping, offset, bytes});
  }
}

} // namespace

Checkpoint Checkpoint::decode(const void* data, std::size_t bytes, ImageLimits limits) {
  Reader reader(data, bytes, impl::image_tag, limits);
  auto allocations = reader.get(4);
  auto aliases = reader.get(4);
  auto bindings = reader.get(4);
  auto pages = reader.get(4);
  impl::check_counts(bindings, pages, bytes, limits);
  syntax(allocations && allocations <= DRM_AIGPU_MAX_OBJECTS && allocations <= pages
             && allocations <= bindings && aliases <= DRM_AIGPU_MAX_MAPPINGS && aliases <= bindings,
         "invalid DRM archive record counts");
  auto image = std::make_shared<Image>();
  objects(reader, *image, allocations, pages);
  mounts(reader, *image, aliases);
  read_views(reader, *image, bindings);
  image->validate_layout();
  image->blocks.reserve(pages);
  for (std::size_t i = 0; i < pages; ++i) {
    image->blocks.push_back({reader.location(), reader.advice(), reader.payload()});
  }
  reader.finish();
  image->validate_pages();
  return Checkpoint(std::move(image));
}

std::size_t Checkpoint::size() const {
  return impl::valid(state_, "empty DRM checkpoint")->extent();
}

impl::Bytes Checkpoint::encode() const {
  const auto& image = *impl::valid(state_, "empty DRM checkpoint");
  impl::Writer writer(impl::image_tag, image.extent());
  writer.put(image.objects.size(), 4);
  writer.put(image.mappings.size(), 4);
  writer.put(image.views.size(), 4);
  writer.put(image.blocks.size(), 4);
  for (const auto& object : image.objects) {
    writer.put(object.bytes, 4);
    writer.put(static_cast<unsigned>(object.domain), 1);
    writer.put(object.sealed, 1);
    writer.put(0, 2);
  }
  for (const auto& mount : image.mappings) {
    writer.put(mount.object, 4);
    writer.put(mount.mode == Mode::read_write, 1);
    writer.put(0, 3);
    writer.put(mount.address, 8);
  }
  for (const auto& view : image.views) {
    writer.put(view.object, 4);
    writer.put(view.mapping, 2);
    writer.put(view.name.size(), 2);
    writer.put(view.offset, 4);
    writer.put(view.bytes, 4);
    writer.text(view.name);
  }
  for (const auto& page : image.blocks) {
    auto advice = impl::encode(page.advice);
    writer.put(static_cast<unsigned>(page.location), 1);
    writer.put(advice.priority, 1);
    writer.put(advice.preferred, 1);
    writer.put(advice.flags, 1);
    writer.payload(*page.content);
  }
  return writer.finish();
}

std::uint32_t Checkpoint::checksum() const {
  return impl::checksum(encode());
}

Checkpoint Checkpoint::load(std::istream& input, ImageLimits limits) {
  auto data = impl::load(input, impl::image_tag, limits);
  return decode(data.data(), data.size(), limits);
}

void Checkpoint::save(std::ostream& output) const {
  impl::save(output, encode());
}

} // namespace aigpu::b2::drm
