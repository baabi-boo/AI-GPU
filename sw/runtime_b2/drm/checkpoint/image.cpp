// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::drm::impl {

bool same(const Advice& a, const Advice& b) {
  return a.priority == b.priority && a.retain == b.retain && a.preferred == b.preferred;
}

bool same(const Content& a, const Content& b) {
  return a == b || (a->literal == b->literal && a->repeated == b->repeated && a->data == b->data);
}

bool valid_name(std::string_view name) {
  if (name.empty() || name.size() > max_name) {
    return false;
  }
  for (std::size_t i = 0; i < name.size(); ++i) {
    auto c = name[i];
    if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
        || c == '_' || (i && (c == '.' || c == '-'))) {
      continue;
    }
    return false;
  }
  return true;
}

// Both callers have checked canonicality with the C17 block decoder.
// Zero payloads are common in sparse allocations and share one record.
Content pack(const drm_aigpu_block& block) {
  if (!block.bytes) {
    static const auto empty = std::make_shared<const Packed>(Packed{});
    return empty;
  }
  auto result = std::make_shared<Packed>();
  result->literal = block.literal;
  result->repeated = block.repeated;
  result->data.assign(block.data, block.data + block.bytes);
  return result;
}

std::array<std::uint8_t, block_size> expand(const Packed& content) {
  drm_aigpu_block block{};
  block.literal = content.literal;
  block.repeated = content.repeated;
  block.bytes = content.data.size();
  std::copy(content.data.begin(), content.data.end(), block.data);
  std::array<std::uint8_t, block_size> page;
  syntax(!ag_unpack_page(&block, page.data(), page.size()), "invalid DRM checkpoint block");
  return page;
}

const ImageObject& Image::object(std::size_t index) const {
  require(index < objects.size(), Code::out_of_range, "DRM checkpoint object index out of bounds");
  return objects[index];
}

const View& Image::find(std::string_view name) const {
  return lookup(views, name);
}

ViewInfo Image::info(const View& view) const {
  auto mode = objects[view.object].sealed ? Mode::read : Mode::read_write;
  std::optional<std::uint64_t> address;
  if (view.mapping) {
    const auto& mount = mappings[view.mapping - 1];
    mode = mount.mode;
    address = mount.address + view.offset;
  }
  return {view.name, view.object, view.offset, view.bytes, address, mode};
}

std::size_t Image::extent() const {
  std::size_t bytes = header_size + checksum_size + object_size * objects.size()
                    + view_size * views.size() + mapping_size * mappings.size()
                    + page_size * blocks.size();
  for (const auto& view : views) {
    bytes += view.name.size();
  }
  for (const auto& page : blocks) {
    bytes += page.content->data.size();
  }
  return bytes;
}

static void addresses(const Image& image) {
  std::vector<std::pair<std::uint64_t, std::uint64_t>> extents;
  for (const auto& mount : image.mappings) {
    syntax(mount.object < image.objects.size(), "invalid DRM checkpoint mapping owner");
    const auto& object = image.objects[mount.object];
    syntax(!object.sealed || mount.mode == Mode::read, "writable alias of sealed DRM allocation");
    syntax(!(mount.address % block_size) && mount.address >= DRM_AIGPU_VA_BEGIN
               && mount.address <= DRM_AIGPU_VA_END - object.storage(),
           "invalid DRM checkpoint virtual range");
    extents.emplace_back(mount.address, mount.address + object.storage());
  }
  std::sort(extents.begin(), extents.end());
  for (std::size_t i = 1; i < extents.size(); ++i) {
    syntax(extents[i - 1].second <= extents[i].first, "overlapping DRM checkpoint mappings");
  }
}

void Image::validate_layout() const {
  addresses(*this);
  std::size_t next_object = 0;
  std::size_t next_mapping = 0;
  std::vector<bool> whole(objects.size());
  std::string_view previous;
  for (const auto& view : views) {
    syntax(valid_name(view.name) && previous < view.name, "invalid or unordered DRM binding name");
    previous = view.name;
    syntax(view.object < objects.size() && view.object <= next_object,
           "invalid DRM checkpoint object order");
    next_object += view.object == next_object;
    const auto& object = objects[view.object];
    syntax(view.bytes && view.offset < object.bytes && view.bytes <= object.bytes - view.offset,
           "invalid DRM checkpoint view range");
    if (view.bytes == object.bytes) {
      whole[view.object] = true;
    }
    if (view.mapping) {
      syntax(view.mapping <= mappings.size() && view.mapping <= next_mapping + 1,
             "invalid DRM checkpoint mapping order");
      next_mapping += view.mapping == next_mapping + 1;
      syntax(mappings[view.mapping - 1].object == view.object, "inconsistent DRM alias owner");
    }
  }
  syntax(next_mapping == mappings.size(), "unreferenced DRM checkpoint mapping");
  syntax(std::find(whole.begin(), whole.end(), false) == whole.end(),
         "missing complete DRM checkpoint allocation");
}

void Image::validate_pages() const {
  for (const auto& object : objects) {
    for (std::size_t i = 0; i < object.pages(); ++i) {
      const auto& page = blocks[object.first + i];
      if (object.domain != Domain::managed) {
        auto where = object.domain == Domain::local ? Location::local : Location::system;
        syntax(page.location == where && same(page.advice, {}), "inconsistent fixed DRM page");
      }
      syntax(page.location != Location::absent || page.content->data.empty(),
             "data in uncommitted DRM page");
      const auto count = object.bytes - i * block_size;
      if (count < block_size && !page.content->data.empty()) {
        auto last = expand(*page.content);
        syntax(std::all_of(last.begin() + count, last.end(), [](auto c) { return !c; }),
               "nonzero DRM checkpoint page padding");
      }
    }
  }
}

} // namespace aigpu::b2::drm::impl
