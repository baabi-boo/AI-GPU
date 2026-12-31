// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace roi = aigpu::dnn::roi;

extern "C" int32_t aigpu_roi_requirements(const aigpu_roi_shape* shape, aigpu_roi_sizes* sizes) {
  return calls::requirements("region pooling", shape, sizes, roi::Bridge::requirements);
}

extern "C" int32_t aigpu_roi_host(const aigpu_roi_shape* shape, const aigpu_roi_arrays* arrays,
                                 uint32_t workers) {
  return calls::host("host region pooling", shape, arrays, workers, roi::Bridge::host);
}

extern "C" int32_t aigpu_roi_run(void* handle, const aigpu_roi_shape* shape,
                                const aigpu_roi_arrays* arrays) {
  return calls::run("region pooling", handle, shape, arrays, roi::Bridge::run);
}
