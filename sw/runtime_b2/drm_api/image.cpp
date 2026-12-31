// SPDX-License-Identifier: Apache-2.0
#include "image.hpp"
#include "../drm/cache.hpp"

namespace aigpu::b2::capi::driver {

std::string_view name(const char* text) {
  require(text != nullptr, Code::invalid_argument, "missing binding name");
  std::size_t length = 0;
  while (length < AIGPU_DRM_NAME_CAPACITY && text[length]) {
    ++length;
  }
  require(length && length < AIGPU_DRM_NAME_CAPACITY,
          Code::invalid_argument, "binding requires 1 to 63 bytes");
  return {text, length};
}

std::vector<drm::Binding> bindings(std::size_t count, const aigpuDrmBinding* list) {
  check_array(list, count, drm::ImageLimits{}.bindings);
  std::vector<drm::Binding> result;
  result.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    const auto& b = list[i];
    result.push_back({std::string(name(b.name)), *get<drm::Region>(b.region), b.expected});
  }
  return result;
}

static drm::StoragePolicy storage(std::uint32_t value) {
  return choice(value, drm::StoragePolicy::cold, "unknown restore storage policy");
}

} // namespace aigpu::b2::capi::driver

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;
using aigpu::b2::Code;

aigpuResult aigpuDrmImageLimitsInit(aigpuDrmImageLimits* limits) {
  return driver::query(limits, [] { return driver::image_limits({}); });
}

aigpuResult aigpuDrmRestoreOptionsInit(aigpuDrmRestoreOptions* options) {
  return driver::query(options, [] {
    RestoreOptions value;
    return aigpuDrmRestoreOptions{static_cast<uint32_t>(value.storage),
                                  static_cast<uint32_t>(value.policy), value.readback, nullptr};
  });
}

aigpuResult aigpuDrmImageCreate(aigpuDrmLease lease, size_t count, const aigpuDrmBinding* bindings,
                               const aigpuDrmImageLimits* limits, aigpuDrmImage* image) {
  return driver::object<Checkpoint>(image, [&] {
    return Checkpoint::capture(*get<Lease>(lease), driver::bindings(count, bindings),
                               driver::limits(limits));
  });
}

aigpuResult aigpuDrmImageGet(aigpuDrmImage image, uint32_t storage, aigpuDrmImageInfo* info) {
  return driver::query(info, [&] {
    auto owner = get<Checkpoint>(image);
    auto t = owner->totals(driver::storage(storage));
    return aigpuDrmImageInfo{owner->checksum(), owner->size(), t.bindings, t.mappings, t.objects,
                             t.pages, t.logical_bytes, t.storage_bytes, t.virtual_bytes,
                             t.system_bytes, t.local_bytes, t.managed_bytes, t.saved_bytes,
                             t.saved_encoded_bytes, t.absent_bytes, t.encoded_bytes, t.retained_bytes};
  });
}

aigpuResult aigpuDrmImageViewAt(aigpuDrmImage image, size_t index, aigpuDrmImageView* view) {
  return driver::query(view, [&] {
    auto v = at(get<Checkpoint>(image)->views(), index);
    aigpuDrmImageView value{};
    fixed_text(value.name, v.name);
    value.object = v.object;
    value.offset = v.offset;
    value.bytes = v.bytes;
    value.address = v.address.value_or(0);
    value.mode = static_cast<aigpuAccess>(v.mode);
    return value;
  });
}

aigpuResult aigpuDrmImageObjectAt(aigpuDrmImage image, size_t index, aigpuDrmImageObject* object) {
  return driver::query(object, [&] {
    auto o = get<Checkpoint>(image)->object(index);
    return aigpuDrmImageObject{impl::domain_id(o.domain), o.sealed, o.logical_bytes, o.storage_bytes, o.pages};
  });
}

aigpuResult aigpuDrmImagePageAt(aigpuDrmImage image, size_t object, size_t index, aigpuDrmImagePage* page) {
  return driver::query(page, [&] {
    auto p = get<Checkpoint>(image)->page(object, index);
    return aigpuDrmImagePage{static_cast<uint32_t>(p.location), impl::encode(p.advice), p.encoded_bytes};
  });
}

aigpuResult aigpuDrmImageRead(aigpuDrmImage image, const char* name, size_t offset,
                             void* destination, size_t bytes) {
  return driver::call([&] {
    require(destination != nullptr, Code::invalid_argument, "missing image read destination");
    auto data = get<Checkpoint>(image)->read(driver::name(name), offset, bytes);
    require(data.size() == bytes, Code::internal_error, "unexpected image read length");
    if (bytes) {
      std::memcpy(destination, data.data(), bytes);
    }
  });
}

aigpuResult aigpuDrmImageRestore(aigpuDrmImage image, aigpuDrmFile file,
                                const ag_placement* placement, const aigpuDrmRestoreOptions* options,
                                aigpuDrmRestored* restored) {
  return driver::object<Restored>(restored, [&] {
    RestoreOptions policy;
    if (options) {
      policy.storage = driver::storage(options->storage);
      policy.policy = driver::policy(options->policy);
      policy.readback = flag(options->readback);
      if (options->relocate) {
        policy.relocate = driver::placement(*options->relocate);
      }
    }
    return get<Checkpoint>(image)->restore(*get<File>(file), input(placement), policy);
  });
}

aigpuResult aigpuDrmRestoredLease(aigpuDrmRestored restored, aigpuDrmLease* lease) {
  return driver::object<Lease>(lease, [&] { return get<Restored>(restored)->lease(); });
}

aigpuResult aigpuDrmRestoredRegion(aigpuDrmRestored restored, const char* name, aigpuDrmRegion* region) {
  return driver::object<Region>(region, [&] { return get<Restored>(restored)->at(driver::name(name)); });
}
