// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
using aigpu::dnn::conv::Bridge;

extern "C" int32_t aigpu_conv_requirements(const aigpu_conv_shape* shape,
                                          aigpu_conv_sizes* sizes) {
  return calls::requirements("grouped convolution geometry", shape, sizes, Bridge::requirements);
}

extern "C" int32_t aigpu_conv_host(const aigpu_conv_shape* shape,
                                  const aigpu_conv_arrays* arrays, uint32_t workers) {
  return calls::host("host grouped convolution", shape, arrays, workers, Bridge::host);
}

extern "C" int32_t aigpu_conv_run(void* handle, const aigpu_conv_shape* shape,
                                 const aigpu_conv_arrays* arrays) {
  return calls::run("grouped convolution", handle, shape, arrays, Bridge::run);
}
