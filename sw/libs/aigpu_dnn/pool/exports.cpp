// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
using aigpu::dnn::pool::Bridge;

extern "C" int32_t aigpu_pool_requirements(const aigpu_pool_shape* shape,
                                          aigpu_pool_sizes* sizes) {
  return calls::requirements("pooling geometry", shape, sizes, Bridge::requirements);
}

extern "C" int32_t aigpu_pool_host(const aigpu_pool_shape* shape,
                                  const aigpu_pool_arrays* arrays, uint32_t workers) {
  return calls::host("host pooling", shape, arrays, workers, Bridge::host);
}

extern "C" int32_t aigpu_pool_run(void* handle, const aigpu_pool_shape* shape,
                                 const aigpu_pool_arrays* arrays) {
  return calls::run("pooling", handle, shape, arrays, Bridge::run);
}
