// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::drm {
namespace impl {

DeltaTotals Patch::totals() const {
  DeltaTotals result;
  result.modified_pages = changes.size();
  for (const auto& change : changes) {
    result.placement_changed += change.location.has_value();
    result.advice_changed += change.advice.has_value();
    if (change.content) {
      ++result.content_changed;
      result.encoded_bytes += change.content->data.size();
    }
  }
  return result;
}

std::size_t Patch::extent() const {
  auto counts = totals();
  return header_size + checksum_size + change_size * counts.modified_pages
       + payload_size * counts.content_changed + counts.encoded_bytes;
}

bool compatible(const Image& a, const Image& b) {
  if (a.objects.size() != b.objects.size() || a.views.size() != b.views.size()
      || a.mappings.size() != b.mappings.size()) {
    return false;
  }
  for (std::size_t i = 0; i < a.objects.size(); ++i) {
    const auto& x = a.objects[i];
    const auto& y = b.objects[i];
    if (x.bytes != y.bytes || x.domain != y.domain || x.sealed != y.sealed) {
      return false;
    }
  }
  for (std::size_t i = 0; i < a.mappings.size(); ++i) {
    const auto& x = a.mappings[i];
    const auto& y = b.mappings[i];
    if (x.object != y.object || x.address != y.address || x.mode != y.mode) {
      return false;
    }
  }
  for (std::size_t i = 0; i < a.views.size(); ++i) {
    const auto& x = a.views[i];
    const auto& y = b.views[i];
    if (x.name != y.name || x.object != y.object || x.mapping != y.mapping
        || x.offset != y.offset || x.bytes != y.bytes) {
      return false;
    }
  }
  return true;
}

static std::vector<Change> compare(const Image& current, const Image& previous) {
  std::vector<Change> changes;
  for (std::size_t i = 0; i < current.blocks.size(); ++i) {
    const auto& before = previous.blocks[i];
    const auto& after = current.blocks[i];
    Change item{};
    item.page = i;
    if (before.location != after.location) {
      item.location = after.location;
    }
    if (!same(before.advice, after.advice)) {
      item.advice = after.advice;
    }
    if (!same(before.content, after.content)) {
      item.content = after.content;
    }
    if (item.location || item.advice || item.content) {
      changes.push_back(std::move(item));
    }
  }
  return changes;
}

static void replace(Block& block, const Change& change) {
  if (change.location) {
    syntax(block.location != *change.location, "unchanged placement in DRM delta");
    block.location = *change.location;
  }
  if (change.advice) {
    syntax(!same(block.advice, *change.advice), "unchanged advice in DRM delta");
    block.advice = *change.advice;
  }
  if (change.content) {
    syntax(!same(block.content, change.content), "unchanged payload in DRM delta");
    block.content = change.content;
  }
}

} // namespace impl

using impl::require;
using impl::syntax;
using impl::valid;

Delta Checkpoint::since(const Checkpoint& base) const {
  const auto& before = *valid(base.state_, "empty base DRM checkpoint");
  const auto& after = *valid(state_, "empty DRM checkpoint");
  require(impl::compatible(before, after), Code::invalid_argument, "incompatible DRM checkpoint layout");
  auto patch = std::make_shared<impl::Patch>();
  patch->pages = after.blocks.size();
  patch->base = base.checksum();
  patch->changes = impl::compare(after, before);
  patch->result = patch->changes.empty() ? patch->base : checksum();
  return Delta(std::move(patch));
}

Checkpoint Checkpoint::apply(const Delta& changes, ImageLimits limits) const {
  const auto& image = *valid(state_, "empty base DRM checkpoint");
  const auto& patch = *valid(changes.state_, "empty DRM delta");
  impl::check_counts(image.views.size(), image.blocks.size(), image.extent(), limits);
  impl::check_counts(0, patch.pages, patch.extent(), limits);
  require(patch.pages == image.blocks.size() && patch.base == checksum(), Code::invalid_argument,
          "incorrect base DRM checkpoint");
  if (patch.changes.empty()) {
    return *this;
  }
  auto next = std::make_shared<impl::Image>(image);
  for (const auto& change : patch.changes) {
    impl::replace(next->blocks[change.page], change);
  }
  impl::check_counts(next->views.size(), next->blocks.size(), next->extent(), limits);
  next->validate_pages();
  Checkpoint result(std::move(next));
  syntax(patch.result == result.checksum(), "incorrect result checksum in DRM delta");
  return result;
}

Delta::Delta(std::shared_ptr<const impl::Patch> state)
  : state_(std::move(state)) {
}

std::uint32_t Delta::base_checksum() const {
  return valid(state_, "empty DRM delta")->base;
}

std::uint32_t Delta::result_checksum() const {
  return valid(state_, "empty DRM delta")->result;
}

std::size_t Delta::size() const {
  return valid(state_, "empty DRM delta")->extent();
}

DeltaTotals Delta::totals() const {
  return valid(state_, "empty DRM delta")->totals();
}

} // namespace aigpu::b2::drm
