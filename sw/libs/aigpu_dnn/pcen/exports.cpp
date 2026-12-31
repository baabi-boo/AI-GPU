// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace pcen = aigpu::dnn::pcen;

extern "C" int32_t aigpu_pcen_requirements(const aigpu_pcen_shape* shape, aigpu_pcen_sizes* sizes) {
  return calls::requirements("PCEN", shape, sizes, pcen::Bridge::requirements);
}

extern "C" int32_t aigpu_pcen_host(const aigpu_pcen_shape* shape, const aigpu_pcen_arrays* arrays,
                                  uint32_t workers) {
  return calls::host("host PCEN", shape, arrays, workers, pcen::Bridge::host);
}

extern "C" int32_t aigpu_pcen_run(void* handle, const aigpu_pcen_shape* shape,
                                 const aigpu_pcen_arrays* arrays) {
  return calls::run("PCEN", handle, shape, arrays, pcen::Bridge::run);
}
