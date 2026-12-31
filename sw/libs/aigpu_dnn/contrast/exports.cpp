// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace contrast = aigpu::dnn::contrast;

extern "C" int32_t aigpu_contrast_requirements(const aigpu_contrast_shape* shape,
                                              aigpu_contrast_sizes* sizes) {
  return calls::requirements("contrastive", shape, sizes, contrast::Bridge::requirements);
}

extern "C" int32_t aigpu_contrast_host(const aigpu_contrast_shape* shape,
                                      const aigpu_contrast_arrays* arrays, uint32_t workers) {
  return calls::host("host contrastive", shape, arrays, workers, contrast::Bridge::host);
}

extern "C" int32_t aigpu_contrast_run(void* handle, const aigpu_contrast_shape* shape,
                                     const aigpu_contrast_arrays* arrays) {
  return calls::run("contrastive", handle, shape, arrays, contrast::Bridge::run);
}
