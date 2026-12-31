// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace ctc = aigpu::dnn::ctc;

extern "C" int32_t aigpu_ctc_requirements(const aigpu_ctc_shape* shape, aigpu_ctc_sizes* sizes) {
  return calls::requirements("CTC", shape, sizes, ctc::Bridge::requirements);
}

extern "C" int32_t aigpu_ctc_host(const aigpu_ctc_shape* shape, const aigpu_ctc_arrays* arrays,
                                 uint32_t workers) {
  return calls::host("host CTC", shape, arrays, workers, ctc::Bridge::host);
}

extern "C" int32_t aigpu_ctc_run(void* handle, const aigpu_ctc_shape* shape,
                                const aigpu_ctc_arrays* arrays) {
  return calls::run("CTC", handle, shape, arrays, ctc::Bridge::run);
}
