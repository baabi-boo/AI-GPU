// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace stft = aigpu::dnn::stft;

extern "C" int32_t aigpu_stft_requirements(const aigpu_stft_shape* shape, aigpu_stft_sizes* sizes) {
  return calls::requirements("STFT", shape, sizes, stft::Bridge::requirements);
}

extern "C" int32_t aigpu_stft_host(const aigpu_stft_shape* shape, const aigpu_stft_arrays* arrays,
                                  uint32_t workers) {
  return calls::host("host STFT", shape, arrays, workers, stft::Bridge::host);
}

extern "C" int32_t aigpu_stft_run(void* handle, const aigpu_stft_shape* shape,
                                 const aigpu_stft_arrays* arrays) {
  return calls::run("STFT", handle, shape, arrays, stft::Bridge::run);
}
