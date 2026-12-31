// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace cross = aigpu::dnn::cross;

extern "C" int32_t aigpu_cross_requirements(const aigpu_cross_shape* shape, aigpu_cross_sizes* sizes) {
  return calls::requirements("projected cross-attention", shape, sizes, cross::Bridge::requirements);
}

extern "C" int32_t aigpu_cross_host(const aigpu_cross_shape* shape, const aigpu_cross_arrays* arrays,
                                   uint32_t workers) {
  return calls::host("host projected cross-attention", shape, arrays, workers, cross::Bridge::host);
}

extern "C" int32_t aigpu_cross_run(void* handle, const aigpu_cross_shape* shape,
                                  const aigpu_cross_arrays* arrays) {
  return calls::run("projected cross-attention", handle, shape, arrays, cross::Bridge::run);
}
