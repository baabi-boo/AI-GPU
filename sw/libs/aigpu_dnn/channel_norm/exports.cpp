// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
using aigpu::dnn::channel_norm::Bridge;

extern "C" int32_t aigpu_channel_requirements(const aigpu_channel_shape* shape,
                                             aigpu_channel_sizes* sizes) {
  return calls::requirements("channel normalization", shape, sizes, Bridge::requirements);
}

extern "C" int32_t aigpu_channel_host(const aigpu_channel_shape* shape,
                                     const aigpu_channel_arrays* arrays, uint32_t workers) {
  return calls::host("host channel normalization", shape, arrays, workers, Bridge::host);
}

extern "C" int32_t aigpu_channel_run(void* handle, const aigpu_channel_shape* shape,
                                    const aigpu_channel_arrays* arrays) {
  return calls::run("channel normalization", handle, shape, arrays, Bridge::run);
}
