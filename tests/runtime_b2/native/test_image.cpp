// SPDX-License-Identifier: Apache-2.0
#include "cases.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <fstream>
#include <iterator>

namespace cases {
namespace {

using Bytes = std::vector<std::uint8_t>;

void corrupted(Bytes bytes, std::size_t offset, std::size_t length, std::uint8_t value) {
  CHECK(offset < bytes.size() && length <= bytes.size() - offset);
  std::fill_n(bytes.data() + offset, length, value);
  THROWS(Code::malformed_data, vx::Image::parse(bytes.data(), bytes.size()));
}

} // namespace

void image() {
  auto loaded = vx::Image::read("kernel.vxbin");
  CHECK(loaded.entries().size() > 2);
  CHECK(loaded.size() >= loaded.payload_size());
  std::ifstream file("kernel.vxbin", std::ios::binary);
  Bytes bytes{std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
  CHECK(file && bytes.size() > 16 + loaded.payload_size());
  const auto image = vx::Image::parse(bytes.data(), bytes.size());
  CHECK(image.base() == loaded.base() && image.size() == loaded.size());
  CHECK(image.entries().size() == loaded.entries().size());
  CHECK(image.payload_size() == loaded.payload_size());
  const auto init = loaded.payload_size() + 16;
  const auto records = bytes.size() - 12 - image.entries().size() * 16;
  CHECK(records > init);
  const auto unnamed = vx::Image::parse(bytes.data(), init);
  CHECK(unnamed.entries().size() == 1);
  CHECK(unnamed.entries().front().name == "main" && unnamed.entries()[0].pc == unnamed.base());

  THROWS(Code::io_error, vx::Image::read("missing-native-module.vxbin"));
  THROWS(Code::invalid_argument, vx::Image::read(std::string("a\0b", 3)));
  THROWS(Code::invalid_argument, vx::Image::parse(nullptr, 0));
  THROWS(Code::out_of_range, vx::Image::read("kernel.vxbin", {bytes.size() - 1}));
  THROWS(Code::out_of_range, vx::Image::parse(bytes.data(), bytes.size(), {bytes.size(), 1}));
  THROWS(Code::out_of_range, vx::Image::read("kernel.vxbin", {bytes.size(), loaded.size(), 1}));
  for (std::size_t prefix = 0; prefix <= 16; ++prefix) {
    THROWS(Code::malformed_data, vx::Image::parse(bytes.data(), prefix));
  }
  corrupted(bytes, 8, 8, 0);
  corrupted(bytes, records, 4, 255);
  corrupted(bytes, records + 4, 2, 0);
  corrupted(bytes, records + 6, 2, 1);
  corrupted(bytes, records + 8, 8, 255);
  corrupted(bytes, init, 1, 0);
  corrupted(bytes, bytes.size() - 12, 4, 255);
  corrupted(bytes, bytes.size() - 12, 4, 0);
  std::memcpy(bytes.data() + records + 16, bytes.data() + records, 8);
  THROWS(Code::malformed_data, vx::Image::parse(bytes.data(), bytes.size()));

  auto copy = std::move(loaded);
  CHECK(std::move(copy).entries().size() == image.entries().size());
  THROWS(Code::invalid_handle, loaded.payload_size());
}

void geometry(const vx::Capabilities& caps) {
  CHECK(caps.threads == 8 && caps.cores > 0 && caps.warps >= 2);
  auto launch = vx::Geometry::cover({21, 7, 4}, {3, 2, 1});
  CHECK(launch.grid.x == 7 && launch.grid.y == 4 && launch.grid.z == 4);
  const auto use = vx::occupancy(caps, launch);
  CHECK(use.dimensions == 3 && use.grid_blocks == 112 && use.grid_threads == 672);
  CHECK(use.warps_per_block == 1 && use.idle_lanes_per_block == 2);
  CHECK(use.minimum_waves == 1 + 111 / (caps.warps * caps.cores));

  launch.cluster = {1, 2, 1};
  CHECK(vx::occupancy(caps, launch).clusters_per_core == caps.warps / 2);
  launch.cluster.x = 2;
  THROWS(Code::invalid_argument, vx::occupancy(caps, launch));
  launch.cluster.x = 1;
  launch.local_bytes = static_cast<std::uint32_t>(caps.local_bytes / 2 + 1);
  THROWS(Code::out_of_range, vx::occupancy(caps, launch));
  launch.local_bytes = 0;
  launch.block.x = caps.threads * caps.warps;
  THROWS(Code::out_of_range, vx::occupancy(caps, launch));
  launch.block = {0};
  THROWS(Code::invalid_argument, vx::occupancy(caps, launch));
  launch.grid = {UINT32_MAX, UINT32_MAX, UINT32_MAX};
  THROWS(Code::out_of_range, vx::occupancy(caps, launch));
  launch.grid = {UINT32_MAX, UINT32_MAX};
  launch.block = {2};
  launch.cluster = {};
  THROWS(Code::out_of_range, vx::occupancy(caps, launch));
  THROWS(Code::invalid_argument, vx::Geometry::cover({3}, {0}));
  CHECK(vx::Geometry::cover({UINT32_MAX}, {2}).grid.x == (1U << 31));

  // Independent exhaustive enumeration of CTA occupancy for tiny test shapes.
  auto model = caps;
  model.warps = 5;
  model.local_bytes = 512;
  model.line_bytes = 64;
  for (unsigned lanes = 1; lanes <= model.warps * model.threads; ++lanes) {
    for (unsigned request = 0; request <= 577; request += 11) {
      for (unsigned cluster = 1; cluster <= 5; ++cluster) {
        vx::Geometry shape{{60}, {lanes}, {cluster}, request};
        unsigned fit = 0;
        for (unsigned count = cluster; count <= model.warps; count += cluster) {
          auto warps = (lanes + 7) / 8;
          auto bytes = (request + 63) & ~63U;
          if (warps * count <= 5 && bytes * count <= 512) {
            ++fit;
          }
        }
        if (fit == 0) {
          THROWS(Code::out_of_range, vx::occupancy(model, shape));
        } else {
          auto actual = vx::occupancy(model, shape);
          CHECK(actual.clusters_per_core == fit && actual.blocks_per_cluster == cluster);
        }
      }
    }
  }
}

} // namespace cases
