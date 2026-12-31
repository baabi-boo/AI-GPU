// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace deform = aigpu::dnn::deform;

extern "C" int32_t aigpu_deform_requirements(const aigpu_deform_shape* shape,
                                            aigpu_deform_sizes* sizes) {
  return calls::requirements("deformable convolution", shape, sizes, deform::Bridge::requirements);
}

extern "C" int32_t aigpu_deform_host(const aigpu_deform_shape* shape,
                                    const aigpu_deform_arrays* arrays, uint32_t workers) {
  return calls::host("host deformable convolution", shape, arrays, workers, deform::Bridge::host);
}

extern "C" int32_t aigpu_deform_run(void* handle, const aigpu_deform_shape* shape,
                                   const aigpu_deform_arrays* arrays) {
  return calls::run("deformable convolution", handle, shape, arrays, deform::Bridge::run);
}
