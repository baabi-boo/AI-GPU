// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
using aigpu::dnn::resize::Bridge;

extern "C" int32_t aigpu_resize_requirements(const aigpu_resize_shape* shape,
                                            aigpu_resize_sizes* sizes) {
  return calls::requirements("resize filters", shape, sizes, Bridge::requirements);
}

extern "C" int32_t aigpu_resize_host(const aigpu_resize_shape* shape,
                                    const aigpu_resize_arrays* arrays, uint32_t workers) {
  return calls::host("host resize", shape, arrays, workers, Bridge::host);
}

extern "C" int32_t aigpu_resize_run(void* handle, const aigpu_resize_shape* shape,
                                   const aigpu_resize_arrays* arrays) {
  return calls::run("resize", handle, shape, arrays, Bridge::run);
}
