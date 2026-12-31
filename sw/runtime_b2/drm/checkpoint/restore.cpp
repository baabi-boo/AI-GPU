// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::drm {
namespace {

using impl::Block;
using impl::Image;
using impl::ImageObject;
using impl::block_size;

Domain fixed(Domain domain, StoragePolicy storage) {
  return domain == Domain::local && storage == StoragePolicy::system ? Domain::system : domain;
}

Region pages(const Region& region, std::size_t first, std::size_t count = 1) {
  auto offset = first * block_size;
  return region.slice(offset, std::min(region.size() - offset, count * block_size));
}

void initialize(const Region& target, const Block& block) {
  if (!block.content->data.empty()) {
    auto bytes = impl::expand(*block.content);
    target.write(bytes.data(), target.size());
  }
}

void preflight(const ImageTotals& totals, const ag_placement& placement, const RestoreOptions& options) {
  impl::validate_policy(options.policy);
  if (totals.system_bytes > placement.system_bytes || totals.local_bytes > placement.local_bytes) {
    throw DriverError(-EDQUOT, "size DRM checkpoint reservation");
  }
  if (totals.saved_bytes && placement.system_bytes < block_size && placement.local_bytes < block_size) {
    throw DriverError(-EDQUOT, "reserve DRM checkpoint staging page");
  }
  if (options.relocate) {
    auto window = *options.relocate;
    ag_gap gap{window.begin, window.end, block_size, window.alignment,
               window.before, window.after, window.high};
    ag_vm_snapshot empty{};
    empty.memory.revision = 1;
    __u64 address = 0;
    impl::check(ag_vm_gap(&empty, &gap, &address), "verify DRM relocation window");
  }
}

class Restore {
public:
  Restore(const Image& image, const RestoreOptions& options, Lease lease)
    : image_(image), options_(options), lease_(std::move(lease)), cache_(lease_),
      storage_(image.objects.size()) {
  }

  std::shared_ptr<const impl::Restored> run(const ag_placement& placement, const ImageTotals& totals) {
    auto memory = lease_.memory();
    if (totals.system_bytes + totals.local_bytes > memory.max_resident_bytes
        || totals.managed_bytes > memory.max_managed_bytes || totals.virtual_bytes > memory.max_virtual_bytes) {
      throw DriverError(-ENOSPC, "preflight DRM checkpoint capacity");
    }
    if (totals.saved_bytes) {
      auto cache = cache_.info();
      if (totals.saved_bytes > cache.saved_limit || totals.saved_encoded_bytes > cache.encoded_limit) {
        throw DriverError(-ENOSPC, "preflight DRM checkpoint backing capacity");
      }
    }
    stage(placement.system_bytes ? Domain::system : Domain::local);
    for (std::size_t i = 0; i < image_.objects.size(); ++i) {
      materialize(image_.objects[i], storage_[i]);
    }
    auto result = publish();
    verify(totals);
    return result;
  }

private:
  const Block& page(const ImageObject& object, std::size_t index) const {
    return image_.blocks[object.first + index];
  }

  Location destination(const ImageObject& object, std::size_t index) const {
    return impl::placement(page(object, index).location, object.domain, options_.storage);
  }

  Advice advice(const ImageObject& object, std::size_t index) const {
    return impl::preference(page(object, index).advice, options_.storage);
  }

  // A newly allocated managed object occupies no resident pages.
  // Stage one saved page at a time before allocating fixed-domain
  // storage. This works even when final residency exhausts the lease.
  void stage(Domain scratch) {
    for (std::size_t i = 0; i < image_.objects.size(); ++i) {
      const auto& object = image_.objects[i];
      if (object.domain != Domain::managed) {
        continue;
      }
      auto& target = storage_[i];
      target = lease_.allocate(object.bytes, Domain::managed);
      for (std::size_t j = 0; j < object.pages(); ++j) {
        if (destination(object, j) == Location::saved) {
          auto staging = pages(target, j);
          staging.prefetch(scratch);
          const auto& source = page(object, j);
          initialize(staging, source);
          auto evicted = cache_.evict(staging);
          if (evicted.evicted_bytes != block_size || evicted.encoded_bytes != source.content->data.size()) {
            throw DriverError(-EPROTO, "verify DRM checkpoint eviction");
          }
        }
      }
    }
  }

  void metadata(const ImageObject& object, const Region& target) {
    target.pages(true);
    for (std::size_t i = 0; i < object.pages();) {
      auto value = advice(object, i);
      auto end = i + 1;
      while (end < object.pages() && impl::same(value, advice(object, end))) {
        ++end;
      }
      if (!impl::same(value, {})) {
        cache_.advise(pages(target, i, end - i), value);
      }
      i = end;
    }
  }

  void materialize(const ImageObject& object, Region& target) {
    if (object.domain != Domain::managed) {
      target = lease_.allocate(object.bytes, fixed(object.domain, options_.storage));
    }
    for (std::size_t i = 0; i < object.pages(); ++i) {
      auto where = destination(object, i);
      if (where == Location::absent || where == Location::saved) {
        continue;
      }
      auto region = pages(target, i);
      if (object.domain == Domain::managed) {
        region.prefetch(where == Location::local ? Domain::local : Domain::system);
      }
      initialize(region, page(object, i));
    }
    if (object.domain == Domain::managed) {
      metadata(object, target);
    }
    if (object.sealed) {
      target.seal();
    }
  }

  std::shared_ptr<impl::Restored> publish() {
    std::vector<Region> mappings;
    mappings.reserve(image_.mappings.size());
    for (const auto& mount : image_.mappings) {
      auto high = mount.address + image_.objects[mount.object].storage();
      auto window = options_.relocate.value_or(Placement{mount.address, high});
      mappings.push_back(storage_[mount.object].map(mount.mode, window));
    }
    auto result = std::make_shared<impl::Restored>();
    result->lease = lease_;
    result->bindings.reserve(image_.views.size());
    for (const auto& view : image_.views) {
      const auto& region = view.mapping ? mappings[view.mapping - 1] : storage_[view.object];
      result->bindings.push_back({view.name, region.slice(view.offset, view.bytes)});
    }
    return result;
  }

  void verify(const ImageTotals& totals) const {
    auto memory = lease_.memory();
    if (memory.objects != totals.objects || memory.mappings != totals.mappings
        || memory.local_bytes != totals.local_bytes || memory.system_bytes != totals.system_bytes
        || memory.virtual_bytes != totals.virtual_bytes || memory.managed_bytes != totals.managed_bytes) {
      throw DriverError(-EPROTO, "verify restored DRM accounting");
    }
    if (!options_.readback) {
      return;
    }
    const auto& lease = *impl::Access::state(lease_);
    for (std::size_t i = 0; i < storage_.size(); ++i) {
      const auto& object = image_.objects[i];
      auto info = storage_[i].info();
      auto access = impl::rights(object.sealed ? Mode::read : Mode::read_write);
      if (info.access != access) {
        throw DriverError(-EPROTO, "verify restored DRM protection");
      }
      for (std::size_t j = 0; j < object.pages(); ++j) {
        drm_aigpu_range range{info.handle, j * block_size, info.version};
        drm_aigpu_page_image read{};
        impl::check(ag_export_page(lease.api(), lease.id(), range, &read), "read back DRM checkpoint");
        if (read.object_bytes != info.bytes || read.access != access || read.domain != info.domain
            || read.page.marks || impl::location(read.page) != destination(object, j)
            || !impl::same(impl::decode(read.page.advice), advice(object, j))
            || !impl::same(impl::pack(read.block), page(object, j).content)) {
          throw DriverError(-EPROTO, "verify restored DRM page");
        }
      }
    }
  }

  const Image& image_;
  const RestoreOptions& options_;
  Lease lease_;
  PageCache cache_;
  std::vector<Region> storage_;
};

} // namespace

Restored Checkpoint::restore(const File& file, const ag_placement& placement,
                             const RestoreOptions& options) const {
  auto costs = totals(options.storage);
  preflight(costs, placement, options);
  Restore restore(*state_, options, file.reserve(placement, options.policy));
  return Restored(restore.run(placement, costs));
}

Restored::Restored(std::shared_ptr<const impl::Restored> state)
  : state_(std::move(state)) {
}

Lease Restored::lease() const {
  return impl::valid(state_, "empty DRM restore")->lease;
}

Region Restored::at(std::string_view name) const {
  return impl::lookup(impl::valid(state_, "empty DRM restore")->bindings, name).region;
}

std::vector<Binding> Restored::bindings() const {
  return impl::valid(state_, "empty DRM restore")->bindings;
}

} // namespace aigpu::b2::drm
