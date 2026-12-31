// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace adapter = aigpu::flash::native::calls;
namespace causal = aigpu::dnn::causal::native;

extern "C" int32_t aigpu_causal_requirements(const aigpu_causal_shape* shape,
                                            aigpu_causal_sizes* sizes) {
  return adapter::requirements("causal convolution shape", shape, sizes, causal::requirements);
}

extern "C" int32_t aigpu_causal_host(const aigpu_causal_shape* shape,
                                    const aigpu_causal_arrays* arrays, uint32_t workers) {
  return adapter::host("host causal convolution", shape, arrays, workers, causal::host);
}

extern "C" int32_t aigpu_causal_run(void* handle, const aigpu_causal_shape* shape,
                                   const aigpu_causal_arrays* arrays) {
  return adapter::run("causal convolution", handle, shape, arrays, causal::run);
}
