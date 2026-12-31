// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace dtw = aigpu::dnn::soft_dtw;

extern "C" int32_t aigpu_soft_dtw_requirements(const aigpu_soft_dtw_shape* shape,
                                              aigpu_soft_dtw_sizes* sizes) {
  return calls::requirements("soft DTW", shape, sizes, dtw::Bridge::requirements);
}

extern "C" int32_t aigpu_soft_dtw_host(const aigpu_soft_dtw_shape* shape,
                                      const aigpu_soft_dtw_arrays* arrays, uint32_t workers) {
  return calls::host("host soft DTW", shape, arrays, workers, dtw::Bridge::host);
}

extern "C" int32_t aigpu_soft_dtw_run(void* handle, const aigpu_soft_dtw_shape* shape,
                                     const aigpu_soft_dtw_arrays* arrays) {
  return calls::run("soft DTW", handle, shape, arrays, dtw::Bridge::run);
}
