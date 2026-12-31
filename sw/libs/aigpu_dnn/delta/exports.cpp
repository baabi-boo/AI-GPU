// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
using aigpu::dnn::delta::Bridge;

extern "C" int32_t aigpu_delta_requirements(const aigpu_delta_shape* shape,
                                           aigpu_delta_sizes* sizes) {
  return calls::requirements("gated delta geometry", shape, sizes, Bridge::requirements);
}

extern "C" int32_t aigpu_delta_host(const aigpu_delta_shape* shape,
                                   const aigpu_delta_arrays* arrays, uint32_t workers) {
  return calls::host("host gated delta", shape, arrays, workers, Bridge::host);
}

extern "C" int32_t aigpu_delta_run(void* handle, const aigpu_delta_shape* shape,
                                  const aigpu_delta_arrays* arrays) {
  return calls::run("gated delta", handle, shape, arrays, Bridge::run);
}
