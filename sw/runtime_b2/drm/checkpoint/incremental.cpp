// SPDX-License-Identifier: Apache-2.0
#include "archive.hpp"

namespace aigpu::b2::drm {
namespace {

constexpr unsigned has_content = 1;
constexpr unsigned has_advice = 2;
constexpr unsigned has_location = 4;

using impl::syntax;

void update(impl::Writer& writer, const impl::Change& change) {
  auto flags = (change.content ? has_content : 0)
             | (change.advice ? has_advice : 0)
             | (change.location ? has_location : 0);
  writer.put(change.page, 4);
  writer.put(flags, 1);
  writer.put(0, 3);
  writer.put(change.location ? static_cast<unsigned>(*change.location) : 0, 1);
  if (change.advice) {
    auto value = impl::encode(*change.advice);
    writer.put(value.priority, 1);
    writer.put(value.preferred, 1);
    writer.put(value.flags, 1);
  } else {
    writer.put(0, 3);
  }
  if (change.content) {
    writer.payload(*change.content);
  }
}

impl::Change next(impl::Reader& reader, const impl::Patch& patch) {
  impl::Change result{};
  result.page = reader.get(4);
  syntax(result.page < patch.pages && (patch.changes.empty() || result.page > patch.changes.back().page),
         "out-of-bounds or unordered DRM delta page");
  auto flags = reader.get(1);
  syntax(flags && !(flags & ~(has_content | has_advice | has_location)), "invalid DRM delta mask");
  reader.zeros(3);
  if (flags & has_location) {
    result.location = reader.location();
  } else {
    reader.zeros(1);
  }
  if (flags & has_advice) {
    result.advice = reader.advice();
  } else {
    reader.zeros(3);
  }
  if (flags & has_content) {
    result.content = reader.payload();
    syntax(result.location != Location::absent || result.content->data.empty(),
           "data in absent DRM delta page");
  }
  return result;
}

} // namespace

Delta Delta::decode(const void* data, std::size_t bytes, ImageLimits limits) {
  impl::Reader reader(data, bytes, impl::delta_tag, limits);
  auto patch = std::make_shared<impl::Patch>();
  patch->base = reader.get(4);
  patch->result = reader.get(4);
  patch->pages = reader.get(4);
  auto changes = reader.get(4);
  impl::check_counts(0, patch->pages, bytes, limits);
  syntax(patch->pages && changes <= patch->pages && (changes || patch->base == patch->result),
         "invalid DRM delta header");
  patch->changes.reserve(changes);
  for (std::size_t i = 0; i < changes; ++i) {
    patch->changes.push_back(next(reader, *patch));
  }
  reader.finish();
  return Delta(std::move(patch));
}

impl::Bytes Delta::encode() const {
  const auto& patch = *impl::valid(state_, "empty DRM delta");
  impl::Writer writer(impl::delta_tag, patch.extent());
  writer.put(patch.base, 4);
  writer.put(patch.result, 4);
  writer.put(patch.pages, 4);
  writer.put(patch.changes.size(), 4);
  for (const auto& change : patch.changes) {
    update(writer, change);
  }
  return writer.finish();
}

Delta Delta::load(std::istream& input, ImageLimits limits) {
  auto data = impl::load(input, impl::delta_tag, limits);
  return decode(data.data(), data.size(), limits);
}

void Delta::save(std::ostream& output) const {
  impl::save(output, encode());
}

} // namespace aigpu::b2::drm
