// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace rs = aigpu::dnn::resample;

extern "C" int32_t aigpu_resample_requirements(const aigpu_resample_shape* shape,
                                              aigpu_resample_sizes* sizes) {
  return calls::requirements("resample", shape, sizes, rs::Bridge::requirements);
}

extern "C" int32_t aigpu_resample_host(const aigpu_resample_shape* shape,
                                      const aigpu_resample_arrays* arrays, uint32_t workers) {
  return calls::host("host resample", shape, arrays, workers, rs::Bridge::host);
}

extern "C" int32_t aigpu_resample_run(void* handle, const aigpu_resample_shape* shape,
                                     const aigpu_resample_arrays* arrays) {
  return calls::run("resample", handle, shape, arrays, rs::Bridge::run);
}
