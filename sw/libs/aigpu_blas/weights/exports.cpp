// SPDX-License-Identifier: Apache-2.0
#include "image.hpp"
#include "launch.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace aigpu::blas::weights::native {

namespace calls = flash::native::calls;

/// Raw arrays and sizes are checked before any narrowing to size_t.
/// The common exception boundary supplies the flash diagnostics.
template <typename Action>
int32_t utility(const char* name, bool valid, uint64_t bytes, Action action) noexcept {
  return calls::detail::submit(name, calls::detail::Target::host, nullptr, valid,
                               [&](Engine*, uint64_t) -> Outcome {
    if (bytes > PTRDIFF_MAX) {
      return {Status::overflow, Stage::validate};
    }
    Status status = action(static_cast<size_t>(bytes));
    return status == Status::ok ? Outcome{} : Outcome{status, Stage::validate};
  });
}

} // namespace aigpu::blas::weights::native

namespace weights = aigpu::blas::weights;
namespace api = weights::native;

extern "C" int32_t aigpu_weight_requirements(const aigpu_weight_shape* shape,
                                            aigpu_weight_sizes* sizes) {
  return api::utility("weight image shape", shape && sizes, 0, [&](size_t) {
    if (weights::detail::range(shape, 1).overlaps(weights::detail::range(sizes, 1))) {
      return weights::Status::overlap;
    }
    return weights::requirements(*shape, *sizes);
  });
}

extern "C" int32_t aigpu_weight_pack(const aigpu_weight_shape* shape,
                                    const aigpu_weight_pack_args* args, void* image,
                                    uint64_t bytes, aigpu_weight_statistics* statistics) {
  return api::utility("pack weights", shape && args && image, bytes, [&](size_t count) {
    return weights::pack(*shape, *args, {static_cast<uint8_t*>(image), count}, statistics);
  });
}

extern "C" int32_t aigpu_weight_gptq(const aigpu_weight_shape* shape,
                                    const aigpu_gptq_arrays* arrays, void* image, uint64_t bytes) {
  return api::utility("import GPTQ", shape && arrays && image, bytes, [&](size_t count) {
    return weights::import_gptq(*shape, *arrays, {static_cast<uint8_t*>(image), count});
  });
}

extern "C" int32_t aigpu_weight_describe(const void* image, uint64_t bytes,
                                        aigpu_weight_shape* shape, aigpu_weight_sizes* sizes) {
  return api::utility("inspect weights", image && shape && sizes, bytes, [&](size_t count) {
    return weights::inspect({static_cast<const uint8_t*>(image), count}, *shape, *sizes);
  });
}

extern "C" int32_t aigpu_weight_unpack(const void* image, uint64_t bytes,
                                      float* output, uint64_t elements) {
  return api::utility("unpack weights", image && output, bytes, [&](size_t count) {
    if (elements > PTRDIFF_MAX / sizeof(float)) {
      return weights::Status::overflow;
    }
    return weights::unpack({static_cast<const uint8_t*>(image), count},
                           {output, static_cast<size_t>(elements)});
  });
}

extern "C" int32_t aigpu_weight_plan(const aigpu_weight_job* job,
                                    aigpu_weight_footprint* footprint) {
  return api::calls::requirements("frozen projection shape", job, footprint, api::describe);
}
