// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::native {
namespace {

using impl::require;

std::uint32_t ceil_axis(std::uint32_t items, std::uint32_t block) {
  require(block && items, Code::invalid_argument, "invalid launch extent");
  return 1 + (items - 1) / block;
}

std::uint64_t multiply(std::uint64_t a, std::uint64_t b) {
  require(a != 0 && b != 0, Code::invalid_argument, "zero launch dimension");
  require(b <= UINT64_MAX / a, Code::out_of_range, "launch dimensions overflow");
  return a * b;
}

std::uint64_t volume(Dimensions shape) {
  return multiply(multiply(shape.x, shape.y), shape.z);
}

std::uint32_t rank(Dimensions shape) {
  if (shape.z != 1) {
    return 3;
  }
  return shape.y == 1 ? 1 : 2;
}

std::uint64_t blocks_per_core(const Capabilities& caps, std::uint32_t warps,
                              std::uint32_t local_bytes) {
  const auto slots = caps.warps / warps;
  if (local_bytes == 0) {
    return slots;
  }
  // The KMU rounds the local-memory stride up to the memory block size.
  const auto stride = std::uint64_t(ceil_axis(local_bytes, caps.line_bytes)) * caps.line_bytes;
  return std::min<std::uint64_t>(slots, caps.local_bytes / stride);
}

} // namespace

Geometry Geometry::cover(Dimensions items, Dimensions block, std::uint32_t local_bytes) {
  Dimensions grid{ceil_axis(items.x, block.x), ceil_axis(items.y, block.y),
                  ceil_axis(items.z, block.z)};
  return {grid, block, {}, local_bytes};
}

Occupancy occupancy(const Capabilities& caps, const Geometry& geometry) {
  require(caps.warps && caps.threads && caps.cores && caps.line_bytes,
          Code::invalid_argument, "invalid device capacity");
  const auto grid = volume(geometry.grid);
  const auto threads = volume(geometry.block);
  const auto cluster = volume(geometry.cluster);
  require(geometry.grid.x % geometry.cluster.x == 0
          && geometry.grid.y % geometry.cluster.y == 0
          && geometry.grid.z % geometry.cluster.z == 0,
          Code::invalid_argument, "grid must be a whole number of clusters");
  require(threads <= UINT32_MAX && threads <= std::uint64_t(caps.threads) * caps.warps,
          Code::out_of_range, "thread block exceeds core capacity");
  const auto warps = ceil_axis(threads, caps.threads);
  const auto resident = blocks_per_core(caps, warps, geometry.local_bytes);
  require(cluster <= resident, Code::out_of_range, "cluster exceeds core resources");

  Occupancy result{};
  result.dimensions = std::max(rank(geometry.grid), rank(geometry.block));
  result.threads_per_block = threads;
  result.warps_per_block = warps;
  result.blocks_per_cluster = cluster;
  result.clusters_per_core = resident / cluster;
  result.idle_lanes_per_block = std::uint64_t(warps) * caps.threads - threads;
  result.grid_blocks = grid;
  result.grid_threads = multiply(grid, threads);
  const auto wave = multiply(caps.cores, result.clusters_per_core);
  result.minimum_waves = 1 + (grid / cluster - 1) / wave;
  return result;
}

} // namespace aigpu::b2::native
