// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
using aigpu::dnn::patch::Bridge;

extern "C" int32_t aigpu_patch_requirements(const aigpu_patch_shape* shape,
                                           aigpu_patch_sizes* sizes) {
  return calls::requirements("patch geometry", shape, sizes, Bridge::requirements);
}

extern "C" int32_t aigpu_patch_host(const aigpu_patch_shape* shape,
                                   const aigpu_patch_arrays* arrays, uint32_t workers) {
  return calls::host("host patches", shape, arrays, workers, Bridge::host);
}

extern "C" int32_t aigpu_patch_run(void* handle, const aigpu_patch_shape* shape,
                                  const aigpu_patch_arrays* arrays) {
  return calls::run("patches", handle, shape, arrays, Bridge::run);
}
