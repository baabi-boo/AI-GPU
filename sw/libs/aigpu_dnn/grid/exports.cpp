// SPDX-License-Identifier: Apache-2.0
#include "runner.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

namespace calls = aigpu::flash::native::calls;
namespace grid = aigpu::dnn::grid;
namespace affine = grid::affine;

extern "C" int32_t aigpu_grid_requirements(const aigpu_grid_shape* shape, aigpu_grid_sizes* sizes) {
  return calls::requirements("sampling grid", shape, sizes, grid::Bridge::requirements);
}

extern "C" int32_t aigpu_grid_host(const aigpu_grid_shape* shape, const aigpu_grid_arrays* arrays,
                                  uint32_t workers) {
  return calls::host("host grid sampling", shape, arrays, workers, grid::Bridge::host);
}

extern "C" int32_t aigpu_grid_run(void* handle, const aigpu_grid_shape* shape,
                                 const aigpu_grid_arrays* arrays) {
  return calls::run("grid sampling", handle, shape, arrays, grid::Bridge::run);
}

extern "C" int32_t aigpu_affine_grid_requirements(const aigpu_affine_grid_shape* shape,
                                                 aigpu_affine_grid_sizes* sizes) {
  return calls::requirements("affine coordinates", shape, sizes, affine::Bridge::requirements);
}

extern "C" int32_t aigpu_affine_grid_host(const aigpu_affine_grid_shape* shape,
                                         const aigpu_affine_grid_arrays* arrays, uint32_t workers) {
  return calls::host("host affine coordinates", shape, arrays, workers, affine::Bridge::host);
}

extern "C" int32_t aigpu_affine_grid_run(void* handle, const aigpu_affine_grid_shape* shape,
                                        const aigpu_affine_grid_arrays* arrays) {
  return calls::run("affine coordinates", handle, shape, arrays, affine::Bridge::run);
}
