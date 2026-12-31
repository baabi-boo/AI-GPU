// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::drm {
namespace {

using impl::Access;
using impl::block_size;
using impl::check_counts;
using impl::require;

struct Source {
  const impl::Object* object;
  drm_aigpu_bo info;
  bool whole;
};

// All source pointers remain owned by the bindings until after the
// lock is released. Dropping the last reference to a mapping or
// object while holding the lease lock would deadlock its finalizer.
class Capture {
public:
  Capture(impl::LeaseState& lease, impl::Image& output, ImageLimits limits)
    : lease_(lease), image_(output), limits_(limits) {
  }

  void attach(const Binding& binding) {
    auto& region = binding.region;
    auto index = allocation(region);
    auto& source = sources_[index];
    if (binding.expected && binding.expected != source.info.version) {
      throw DriverError(-ESTALE, "guard DRM checkpoint source");
    }
    if (region.size() == source.object->logical) {
      source.whole = true;
    }
    auto mapping = region.mapped() ? alias(region, index) : 0;
    image_.views.push_back({binding.name, index, mapping, region.offset(), region.size()});
  }

  void finish() {
    for (const auto& source : sources_) {
      require(source.whole, Code::invalid_argument, "checkpoint needs each complete DRM allocation");
    }
    image_.validate_layout();
    auto extent = image_.extent() + pages_ * impl::page_size;
    check_counts(image_.views.size(), pages_, extent, limits_);
    image_.blocks.reserve(pages_);
    for (const auto& source : sources_) {
      for (std::size_t offset = 0; offset < source.object->storage; offset += block_size) {
        drm_aigpu_page_image result{};
        auto& info = source.info;
        drm_aigpu_range range{source.object->handle, offset, info.version};
        impl::check(ag_export_page(lease_.api(), lease_.id(), range, &result), "export DRM page");
        if (result.object_bytes != info.bytes || result.domain != info.domain
            || result.access != info.access || (stamp_ && *stamp_ != result.stamp)) {
          throw DriverError(-EPROTO, "verify DRM checkpoint page");
        }
        stamp_ = result.stamp;
        extent += result.block.bytes;
        check_counts(image_.views.size(), pages_, extent, limits_);
        image_.blocks.push_back({impl::location(result.page), impl::decode(result.page.advice),
                                 impl::pack(result.block)});
      }
    }
    image_.validate_pages();
  }

private:
  std::size_t allocation(const Region& region) {
    const auto* object = Access::object(region).get();
    require(object->lease.get() == &lease_, Code::wrong_context, "foreign DRM checkpoint object");
    for (std::size_t i = 0; i < sources_.size(); ++i) {
      if (sources_[i].object == object) {
        return i;
      }
    }
    require(object->storage <= impl::max_object && sources_.size() < DRM_AIGPU_MAX_OBJECTS,
            Code::out_of_range, "DRM checkpoint object limit exceeded");
    auto info = object->info();
    if (!info.version || !(info.access & DRM_AIGPU_ACCESS_READ)
        || info.access & ~(DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE)) {
      throw DriverError(-EPROTO, "verify DRM checkpoint allocation");
    }
    bool sealed = info.access == DRM_AIGPU_ACCESS_READ;
    image_.objects.push_back({object->domain, sealed, object->logical, pages_});
    pages_ += object->storage / block_size;
    check_counts(image_.views.size(), pages_, 0, limits_);
    sources_.push_back({object, info, false});
    return sources_.size() - 1;
  }

  std::size_t alias(const Region& region, std::size_t index) {
    const auto* mapping = Access::mapping(region).get();
    auto it = std::find(aliases_.begin(), aliases_.end(), mapping);
    if (it == aliases_.end()) {
      require(aliases_.size() < DRM_AIGPU_MAX_MAPPINGS, Code::out_of_range,
              "DRM checkpoint mapping limit exceeded");
      aliases_.push_back(mapping);
      image_.mappings.push_back({index, mapping->access, mapping->base});
      return aliases_.size();
    }
    return 1 + static_cast<std::size_t>(it - aliases_.begin());
  }

  impl::LeaseState& lease_;
  impl::Image& image_;
  ImageLimits limits_;
  std::vector<Source> sources_;
  std::vector<const impl::Mapping*> aliases_;
  std::optional<std::uint64_t> stamp_;
  std::size_t pages_ = 0;
};

} // namespace

Checkpoint Checkpoint::capture(const Lease& lease, std::vector<Binding> bindings, ImageLimits limits) {
  auto& state = *Access::state(lease);
  require(!bindings.empty(), Code::invalid_argument, "empty DRM checkpoint selection");
  check_counts(bindings.size(), 0, 0, limits);
  for (const auto& binding : bindings) {
    require(impl::valid_name(binding.name), Code::invalid_argument, "invalid DRM checkpoint name");
  }
  std::sort(bindings.begin(), bindings.end(), [](const Binding& a, const Binding& b) {
    return a.name < b.name;
  });
  auto output = std::make_shared<impl::Image>();
  impl::Lock lock(state.mutex);
  Capture operation(state, *output, limits);
  for (const auto& binding : bindings) {
    require(output->views.empty() || output->views.back().name != binding.name,
            Code::invalid_argument, "duplicate DRM checkpoint name");
    operation.attach(binding);
  }
  operation.finish();
  return Checkpoint(std::move(output));
}

impl::Bytes Checkpoint::inspect(const Region& region, std::uint64_t expected) {
  const auto& object = *Access::object(region);
  auto& lease = *object.lease;
  impl::Bytes bytes(region.size());
  impl::Lock lock(lease.mutex);
  ag_progress progress{};
  drm_aigpu_range range{object.handle, region.offset(), expected};
  impl::check(ag_inspect_bytes(lease.api(), lease.id(), range, bytes.data(), bytes.size(), &progress),
              "inspect DRM bytes");
  if (!progress.version || progress.completed != bytes.size()) {
    throw DriverError(-EPROTO, "verify DRM inspection progress");
  }
  return bytes;
}

} // namespace aigpu::b2::drm
