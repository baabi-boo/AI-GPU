// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
using aigpu::dnn::unpool::Bridge;

extern "C" int32_t aigpu_unpool_requirements(const aigpu_unpool_shape* shape,
                                            aigpu_unpool_sizes* sizes) {
  return calls::requirements("unpooling geometry", shape, sizes, Bridge::requirements);
}

extern "C" int32_t aigpu_unpool_host(const aigpu_unpool_shape* shape,
                                    const aigpu_unpool_arrays* arrays, uint32_t workers) {
  return calls::host("host unpooling", shape, arrays, workers, Bridge::host);
}

extern "C" int32_t aigpu_unpool_run(void* handle, const aigpu_unpool_shape* shape,
                                   const aigpu_unpool_arrays* arrays) {
  return calls::run("unpooling", handle, shape, arrays, Bridge::run);
}
