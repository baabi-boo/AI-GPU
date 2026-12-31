// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace recurrent = aigpu::dnn::recurrent;

extern "C" int32_t aigpu_recurrent_requirements(const aigpu_recurrent_shape* shape,
                                               aigpu_recurrent_sizes* sizes) {
  return calls::requirements("recurrent layer", shape, sizes, recurrent::Bridge::requirements);
}

extern "C" int32_t aigpu_recurrent_host(const aigpu_recurrent_shape* shape,
                                       const aigpu_recurrent_arrays* arrays, uint32_t workers) {
  return calls::host("host recurrent layer", shape, arrays, workers, recurrent::Bridge::host);
}

extern "C" int32_t aigpu_recurrent_run(void* handle, const aigpu_recurrent_shape* shape,
                                      const aigpu_recurrent_arrays* arrays) {
  return calls::run("recurrent layer", handle, shape, arrays, recurrent::Bridge::run);
}
