// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/pool/runner.hpp"
#include "check.hpp"

#include <algorithm>
#include <limits>
#include <vector>

namespace {

using namespace aigpu::dnn::pool;
using aigpu::dnn::spatial::Bin;
using aigpu::dnn::spatial::Bins;
using aigpu::kernels::Status;

void bins() {
  for (uint32_t in = 1; in <= 31; ++in) {
    for (uint32_t out = 1; out <= 31; ++out) {
      for (uint32_t i = 0; i < in; ++i) {
        Bin targets = Bin::neighbors(out, in, i);
        REQUIRE(targets.first < targets.end && targets.end <= out);
        for (uint32_t j = 0; j < out; ++j) {
          Bin sources = Bin::neighbors(in, out, j);
          bool covered = i >= sources.first && i < sources.end;
          REQUIRE(covered == (j >= targets.first && j < targets.end));
          REQUIRE(covered == (i*out < (j+1)*in && j*in < (i+1)*out));
        }
      }
    }
  }
  auto high = Bin::neighbors(UINT32_MAX, UINT32_MAX, UINT32_MAX - 1);
  REQUIRE(high.first == UINT32_MAX - 1 && high.end == UINT32_MAX);
  REQUIRE(Bin::neighbors(0, 1, 0).end == 0);
  REQUIRE(Bin::neighbors(1, 0, 0).end == 0);

  uint32_t image[3]{2, 3, 4};
  uint32_t target[3]{3, 4, 1};
  Bins map;
  REQUIRE(Bins::describe(2, image, target, map) != Status::ok);
  REQUIRE(Bins::describe(3, image, target, map) == Status::ok);
  REQUIRE(map.image().total == 24 && map.target().total == 12);
  uint32_t shape[3]{};
  map.target().copy(shape);
  REQUIRE(shape[0] == 3 && shape[1] == 4 && shape[2] == 1);
  std::vector<size_t> left, right;
  for (size_t i = 0; i < 12; ++i) {
    auto visit = [&](size_t source, size_t tap) {
      REQUIRE(source == tap && source < 24);
      left.push_back(i*24 + source);
      return Status::ok;
    };
    REQUIRE(map.visit(i, false, visit) == Status::ok);
  }
  for (size_t i = 0; i < 24; ++i) {
    auto visit = [&](size_t target_site, size_t tap) {
      REQUIRE(i == tap && target_site < 12);
      right.push_back(target_site*24 + i);
      return Status::ok;
    };
    REQUIRE(map.visit(i, true, visit) == Status::ok);
  }
  std::sort(right.begin(), right.end());
  REQUIRE(left == right);
  auto reject = [](size_t, size_t) { return Status::rejected; };
  REQUIRE(map.visit(11, false, reject) == Status::rejected);
  REQUIRE(map.visit(12, false, reject) == Status::invalid_argument);
}

Model base() {
  Model m;
  m.config = {{1, 0, {5}, {3}, {2}, {1}, {1}, {}, {}, 0},
              2, 3, 0, 1, 0, AIGPU_POOL_MEAN, {}, 0, 0, 0};
  return m;
}

void partial() {
  Model m = base();
  auto& w = m.config.window;
  m.config.controls = AIGPU_POOL_CEIL | AIGPU_POOL_INCLUDE_PAD;
  for (uint32_t length = 1; length <= 12; ++length) {
    for (uint32_t stride = 1; stride <= 6; ++stride) {
      for (uint32_t dilation = 1; dilation <= 4; ++dilation) {
        for (uint32_t width = 1; width <= 7; ++width) {
          for (uint32_t after = 0; after <= 5; ++after) {
            w.input[0] = length;
            w.stride[0] = stride;
            w.dilation[0] = dilation;
            w.kernel[0] = width;
            w.after[0] = after;
            size_t total = 1 + length + after;
            size_t span = 1 + (width - 1) * dilation;
            size_t target = 0;
            for (size_t start = 0; start <= length; start += stride) {
              if (start + span <= total + stride - 1) {
                ++target;
              }
            }
            if (!target) {
              REQUIRE(m.check() == Status::invalid_shape);
              continue;
            }
            REQUIRE(m.check() == Status::ok);
            Neighborhood window;
            REQUIRE(Neighborhood::open(m.config, m.geometry(), {}, window) == Status::ok);
            REQUIRE(window.shape().target == target);
            for (size_t i = 0; i < target; ++i) {
              size_t samples = 0;
              for (size_t k = 0; k < width; ++k) {
                if (i*stride + k*dilation < total) {
                  ++samples;
                }
              }
              REQUIRE(window.padded_count(i) == samples);
            }
          }
        }
      }
    }
  }
}

void storage() {
  for (uint32_t mode = 0; mode <= AIGPU_POOL_SOFTMAX; ++mode) {
    for (uint32_t flags = 0; flags < 32; ++flags) {
      Model m = base();
      auto& c = m.config;
      c.mode = mode;
      c.gradients = flags & 1;
      c.controls = (flags & 2) ? AIGPU_POOL_ENABLED : 0;
      if (flags & 4) {
        c.controls |= AIGPU_POOL_INDEX;
      }
      if ((flags & 8) && m.extrema()) {
        c.controls |= AIGPU_POOL_RETURN_INDICES;
      }
      if (m.thermal()) {
        c.optional = 2;
        if (flags & 16) {
          c.gradients |= 2;
        }
      }
      c.power = mode == AIGPU_POOL_LP ? 1.5f : 0;
      Sizes info;
      REQUIRE(Bridge::requirements(c, info).success());
      REQUIRE(info.result_elements == 12 && info.elements[AIGPU_POOL_X] == 30);
      REQUIRE(info.indices_bytes == (m.switches() ? 96 : 0));
      size_t results = detail::Forward::elements(m);
      if (m.reverse()) {
        results += detail::Backward::elements(m);
      }
      if (m.wants(AIGPU_POOL_TEMPERATURE)) {
        results += detail::Temperature::elements(m);
      }
      size_t x = 30 + (m.thermal() ? 3 : 0) + (c.gradients ? 12 : 0);
      REQUIRE(info.staging_bytes == results*4);
      REQUIRE(info.device_bytes == (results + x)*4 + info.workspace_bytes + (flags & 2 ? 4 : 0));
    }
  }
}

void floating() {
  for (double z : {-.125, -.03125, -.01, -1e-9, 1e-8, .01, .125}) {
    auto tail = detail::ExponentialTail::at(z, std::expm1(z));
    long double u = z;
    long double phi = std::expm1(u) - u;
    long double psi = u * std::exp(u) - std::expm1(u);
    NEAR(tail.phi, phi, 2e-27, 1e-12);
    NEAR(tail.psi, psi, 2e-27, 1e-12);
    NEAR(detail::log_tail(z), std::log1p(u) - u, 2e-27, 1e-12);
  }
  for (double t : {.01, .5, 2., 15., 1e6}) {
    detail::Distribution distribution(t, -2, 3, 0);
    for (double x : {-2., -1., 0., 3.}) {
      distribution.observe(x);
    }
    for (bool soft : {false, true}) {
      detail::TemperatureResult result;
      REQUIRE(distribution.summarize(soft, result) == Status::ok);
      REQUIRE(result.derivative <= 0);
      REQUIRE(result.value >= 0 && result.value <= 3.);
    }
  }
}

void reject() {
  auto invalid = [](auto change) {
    Model m = base();
    change(m.config);
    Sizes info{};
    info.output[0] = 79;
    REQUIRE(!Bridge::requirements(m.config, info).success());
    REQUIRE(info.output[0] == 79);
  };
  invalid([](Config& c) { c.controls = AIGPU_POOL_RETURN_INDICES; });
  invalid([](Config& c) { c.controls = AIGPU_POOL_ADAPTIVE; });
  invalid([](Config& c) { c.mode = AIGPU_POOL_LP; });
  invalid([](Config& c) { c.mode = AIGPU_POOL_SOFTMAX; });
  invalid([](Config& c) { c.mode = 8; });
  invalid([](Config& c) { c.gradients = 2; });
  invalid([](Config& c) { c.optional = 2; });
  invalid([](Config& c) { c.target[0] = 3; });
  invalid([](Config& c) { c.window.reserved = 1; });
  invalid([](Config& c) { c.temperature = std::numeric_limits<float>::infinity(); });
  invalid([](Config& c) { c.channels = c.batches = UINT32_MAX; });
  invalid([](Config& c) {
    c.controls = AIGPU_POOL_ADAPTIVE | AIGPU_POOL_RETURN_INDICES;
    c.mode = AIGPU_POOL_MAX;
    c.window = {};
    c.window.rank = 2;
    c.window.input[0] = c.window.input[1] = 65536;
    c.target[0] = c.target[1] = 1;
  });
}

} // namespace

int main() {
  bins();
  partial();
  storage();
  floating();
  reject();
  return check::done("Adaptive bin transposes, ceil denominators, payloads and thermal tails");
}
