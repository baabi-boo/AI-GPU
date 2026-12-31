// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace rnnt = aigpu::dnn::rnnt;

extern "C" int32_t aigpu_rnnt_requirements(const aigpu_rnnt_shape* shape, aigpu_rnnt_sizes* sizes) {
  return calls::requirements("RNN-T", shape, sizes, rnnt::Bridge::requirements);
}

extern "C" int32_t aigpu_rnnt_host(const aigpu_rnnt_shape* shape, const aigpu_rnnt_arrays* arrays,
                                  uint32_t workers) {
  return calls::host("host RNN-T", shape, arrays, workers, rnnt::Bridge::host);
}

extern "C" int32_t aigpu_rnnt_run(void* handle, const aigpu_rnnt_shape* shape,
                                 const aigpu_rnnt_arrays* arrays) {
  return calls::run("RNN-T", handle, shape, arrays, rnnt::Bridge::run);
}
