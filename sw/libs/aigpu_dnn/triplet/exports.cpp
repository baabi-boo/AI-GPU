// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace triplet = aigpu::dnn::triplet;

extern "C" int32_t aigpu_triplet_requirements(const aigpu_triplet_shape* shape,
                                             aigpu_triplet_sizes* sizes) {
  return calls::requirements("triplet", shape, sizes, triplet::Bridge::requirements);
}

extern "C" int32_t aigpu_triplet_host(const aigpu_triplet_shape* shape,
                                     const aigpu_triplet_arrays* arrays, uint32_t workers) {
  return calls::host("host triplet", shape, arrays, workers, triplet::Bridge::host);
}

extern "C" int32_t aigpu_triplet_run(void* handle, const aigpu_triplet_shape* shape,
                                    const aigpu_triplet_arrays* arrays) {
  return calls::run("triplet", handle, shape, arrays, triplet::Bridge::run);
}
