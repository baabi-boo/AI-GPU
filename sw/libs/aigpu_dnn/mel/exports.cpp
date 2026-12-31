// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace mel = aigpu::dnn::mel;

extern "C" int32_t aigpu_mel_requirements(const aigpu_mel_shape* shape, aigpu_mel_sizes* sizes) {
  return calls::requirements("Mel", shape, sizes, mel::Bridge::requirements);
}

extern "C" int32_t aigpu_mel_host(const aigpu_mel_shape* shape, const aigpu_mel_arrays* arrays,
                                 uint32_t workers) {
  return calls::host("host Mel", shape, arrays, workers, mel::Bridge::host);
}

extern "C" int32_t aigpu_mel_run(void* handle, const aigpu_mel_shape* shape,
                                const aigpu_mel_arrays* arrays) {
  return calls::run("Mel", handle, shape, arrays, mel::Bridge::run);
}
