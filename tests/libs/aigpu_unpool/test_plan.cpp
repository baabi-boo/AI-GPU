// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/unpool/runner.hpp"
#include "check.hpp"

#include <algorithm>
#include <limits>
#include <vector>

namespace {

using namespace aigpu::dnn::unpool;
using aigpu::kernels::Status;

Model model() {
  Model m;
  m.config = {{3, {2, 5, 3}, {2, 4, 6}, 2, 3}, 2, 3, 0, AIGPU_UNPOOL_SUM};
  return m;
}

void layout() {
  for (uint32_t mode = 0; mode <= AIGPU_UNPOOL_REJECT; ++mode) {
    for (uint32_t mask = 0; mask < 4; ++mask) {
      for (uint32_t controls = 0; controls < 4; ++controls) {
        auto m = model();
        m.config.collision = mode;
        m.config.gradients = mask;
        m.config.controls = controls;
        Sizes s{};
        REQUIRE(Bridge::requirements(m.config, s).success());
        REQUIRE(s.elements[0] == 180 && s.elements[1] == 3);
        REQUIRE(s.result_elements == 288 && s.indices_bytes == 8 * 180);
        size_t scratch = mode <= AIGPU_UNPOOL_MEAN ? 864 : 288;
        scratch += mask & 2 ? 12 : 0;
        REQUIRE(s.workspace_bytes == 8 * scratch);
        size_t results = 288 + (mask & 1 ? 180 : 0) + (mask & 2 ? 3 : 0);
        REQUIRE(s.staging_bytes == 4 * results);
        REQUIRE(s.device_bytes == s.workspace_bytes + s.staging_bytes + s.indices_bytes
                + 4 * (183 + (mask ? 288 : 0)) + (controls & 2 ? 60 : 0));
        REQUIRE(detail::Scatter::tasks(m) == 6);
        REQUIRE(detail::Fill::required(m) == bool(mask & 2));
        REQUIRE(detail::Scatter::elements(m) + (m.fill() ? detail::Fill::elements(m) : 0) == results);
      }
    }
  }
}

void decoding() {
  float words[2]{};
  detail::Sites sites{{words, 2}, UINT32_MAX};
  size_t decoded;
  REQUIRE(sites.read(1, decoded) == Status::insufficient_storage);
  for (uint32_t i = 0; i <= UINT16_MAX; ++i) {
    uint32_t value = (i << 16) | (UINT16_MAX - i);
    words[0] = static_cast<float>(value & 65535);
    words[1] = static_cast<float>(i);
    REQUIRE(sites.read(0, decoded) == Status::ok);
    REQUIRE(decoded == value);
  }
  sites.extent = 123;
  words[0] = words[1] = 65535;
  REQUIRE(sites.read(0, decoded) == Status::ok && decoded == 123);
  words[1] = 0;
  REQUIRE(sites.read(0, decoded) == Status::invalid_argument);
  for (float bad : {-.5f, -1.f, .25f, 65536.f, std::numeric_limits<float>::infinity(),
                    std::numeric_limits<float>::quiet_NaN()}) {
    words[0] = bad;
    REQUIRE(sites.read(0, decoded) == Status::malformed);
    std::swap(words[0], words[1]);
    REQUIRE(sites.read(0, decoded) == Status::malformed);
    words[1] = 0;
  }
}

void split() {
  for (uint32_t rank = 1; rank <= 3; ++rank) {
    auto c = model().config;
    c.shape.rank = rank;
    for (size_t i = rank; i < 3; ++i) {
      c.shape.input[i] = c.shape.output[i] = 0;
    }
    for (bool last : {false, true}) {
      aigpu::dnn::spatial::Images images;
      REQUIRE(aigpu::dnn::spatial::Images::describe(c.shape, last, images) == Status::ok);
      for (auto image : {images.input, images.output}) {
        std::vector<unsigned> seen(images.planes * image.spatial);
        for (size_t i = 0; i < seen.size(); ++i) {
          size_t batch, channel, site;
          images.split(i, image.spatial, batch, channel, site);
          REQUIRE(batch < 2 && channel < 3 && site < image.spatial);
          size_t position = image.offset(batch, channel, site);
          REQUIRE(position < seen.size() && !seen[position]++);
          REQUIRE(last ? position == (batch * image.spatial + site)*3 + channel : position == i);
        }
      }
    }
  }
}

void bounds() {
  auto reject = [](auto edit) {
    auto m = model();
    edit(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok && !plan.ready());
    Sizes sizes{};
    sizes.device_bytes = 81;
    REQUIRE(!Bridge::requirements(m.config, sizes).success());
    REQUIRE(sizes.device_bytes == 81);
  };
  reject([](Config& c) { c.shape.batches = 0; });
  reject([](Config& c) { c.shape.channels = 0; });
  reject([](Config& c) { c.shape.rank = 0; });
  reject([](Config& c) { c.shape.rank = 2; });
  reject([](Config& c) { c.shape.rank = 4; });
  reject([](Config& c) { c.shape.input[2] = 0; });
  reject([](Config& c) { c.shape.input[1] = c.shape.input[0] = UINT32_MAX; });
  reject([](Config& c) { c.shape.output[2] = UINT32_MAX; });
  reject([](Config& c) { c.optional = 1; });
  reject([](Config& c) { c.optional = 0; });
  reject([](Config& c) { c.gradients = 4; });
  reject([](Config& c) { c.controls = 4; });
  reject([](Config& c) { c.collision = AIGPU_UNPOOL_REJECT + 1; });
  if (sizeof(size_t) == sizeof(uint64_t)) {
    auto m = model();
    m.config.shape = {1, {1}, {UINT32_MAX}, 1, 1};
    REQUIRE(m.check() == Status::ok);
    m.config.shape = {2, {1, 1}, {65536, 65536}, 1, 1};
    REQUIRE(m.check() == Status::overflow);
    m.config.shape = {2, {1U << 27, 1U << 26}, {1, 1}, 1, 1};
    REQUIRE(m.check() == Status::ok);
    ++m.config.shape.input[1];
    REQUIRE(m.check() == Status::overflow);
  }
}

} // namespace

int main() {
  layout();
  decoding();
  split();
  bounds();
  return check::done("Unpool digit decoding, layouts, collision storage and overflow bounds");
}
