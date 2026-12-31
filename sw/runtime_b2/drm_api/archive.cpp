// SPDX-License-Identifier: Apache-2.0
#include "image.hpp"

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;
using aigpu::b2::Code;

namespace {

template <typename T>
aigpuResult encode_archive(aigpuHandle handle, void* data, size_t capacity, size_t* bytes) {
  return driver::call([&] {
    auto archive = get<T>(handle);
    auto& required = output(bytes);
    require(data || !capacity, Code::invalid_argument, "missing archive destination");
    required = archive->size();
    if (data) {
      require(capacity >= required, Code::out_of_range, "short archive buffer");
      auto binary = archive->encode();
      copy_bytes(binary.data(), binary.size(), data, capacity, bytes);
    }
  });
}

} // namespace

aigpuResult aigpuDrmImageEncode(aigpuDrmImage image, void* data, size_t capacity, size_t* bytes) {
  return encode_archive<Checkpoint>(image, data, capacity, bytes);
}

aigpuResult aigpuDrmImageDecode(const void* data, size_t bytes, const aigpuDrmImageLimits* limits,
                               aigpuDrmImage* image) {
  return driver::object<Checkpoint>(image, [&] {
    return Checkpoint::decode(data, bytes, driver::limits(limits));
  });
}

aigpuResult aigpuDrmDeltaCreate(aigpuDrmImage base, aigpuDrmImage target, aigpuDrmDelta* delta) {
  return driver::object<Delta>(delta, [&] {
    return get<Checkpoint>(target)->since(*get<Checkpoint>(base));
  });
}

aigpuResult aigpuDrmDeltaGet(aigpuDrmDelta delta, aigpuDrmDeltaInfo* info) {
  return driver::query(info, [&] {
    auto owner = get<Delta>(delta);
    auto t = owner->totals();
    return aigpuDrmDeltaInfo{owner->base_checksum(), owner->result_checksum(), owner->size(),
                             t.modified_pages, t.content_changed, t.placement_changed, t.advice_changed,
                             t.encoded_bytes};
  });
}

aigpuResult aigpuDrmDeltaEncode(aigpuDrmDelta delta, void* data, size_t capacity, size_t* bytes) {
  return encode_archive<Delta>(delta, data, capacity, bytes);
}

aigpuResult aigpuDrmDeltaDecode(const void* data, size_t bytes, const aigpuDrmImageLimits* limits,
                               aigpuDrmDelta* delta) {
  return driver::object<Delta>(delta, [&] { return Delta::decode(data, bytes, driver::limits(limits)); });
}

aigpuResult aigpuDrmDeltaApply(aigpuDrmImage base, aigpuDrmDelta delta, const aigpuDrmImageLimits* limits,
                              aigpuDrmImage* image) {
  return driver::object<Checkpoint>(image, [&] {
    return get<Checkpoint>(base)->apply(*get<Delta>(delta), driver::limits(limits));
  });
}
