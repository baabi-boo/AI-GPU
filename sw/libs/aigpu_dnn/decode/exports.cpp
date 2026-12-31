// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace decode = aigpu::dnn::decode;

extern "C" int32_t aigpu_decode_requirements(const aigpu_decode_shape* shape,
                                            aigpu_decode_sizes* sizes) {
  return calls::requirements("CTC decoding", shape, sizes, decode::Bridge::requirements);
}

extern "C" int32_t aigpu_decode_host(const aigpu_decode_shape* shape,
                                    const aigpu_decode_arrays* arrays, uint32_t workers) {
  return calls::host("host CTC decoding", shape, arrays, workers, decode::Bridge::host);
}

extern "C" int32_t aigpu_decode_run(void* handle, const aigpu_decode_shape* shape,
                                   const aigpu_decode_arrays* arrays) {
  return calls::run("CTC decoding", handle, shape, arrays, decode::Bridge::run);
}
