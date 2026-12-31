// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/patch/runner.hpp"
#include "check.hpp"

#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::patch;
using aigpu::kernels::Status;

Model base() {
  Model m;
  m.config = {{2, 0, {4, 3}, {2, 3}, {2, 1}, {1, 1}, {0, 1}, {0, 1}, {}, 0},
              2, 3, 2, 3, 0, 0, 0};
  return m;
}

void sizes() {
  for (uint32_t mask = 0; mask <= 3; ++mask) {
    for (uint32_t flags = 0; flags < 64; ++flags) {
      Model m = base();
      m.config.controls = flags;
      m.config.gradients = mask;
      for (uint32_t method = 0; method <= 2; ++method) {
        m.config.normalization = method;
        Sizes s{};
        auto status = Bridge::requirements(m.config, s);
        if (!m.fold() && method) {
          REQUIRE(!status.success());
          continue;
        }
        REQUIRE(status.success());
        REQUIRE(s.output[0] == 2 && s.output[1] == 3 && !s.output[2]);
        REQUIRE(s.elements[AIGPU_PATCH_X] == (m.fold() ? 216 : 72));
        REQUIRE(s.elements[AIGPU_PATCH_WEIGHT] == (m.separate() ? 18 : 6));
        REQUIRE(s.result_elements == (m.fold() ? 72 : 216));
        size_t n = s.result_elements;
        n += mask & 1 ? s.elements[0] : 0;
        n += mask & 2 ? s.elements[1] : 0;
        REQUIRE(s.staging_bytes == 4 * n);
        size_t feedback = (method && mask) ? 72 : 0;
        if (method == AIGPU_PATCH_ENERGY && (mask & 2)) {
          feedback += 3 * 72;
        }
        REQUIRE(s.workspace_bytes == s.index_bytes + feedback * 8);
        REQUIRE(s.index_bytes == (m.indexed() ? (m.sum_to_image() ? 35 : 13)*8 : 0));
        REQUIRE(s.device_bytes == s.workspace_bytes + s.staging_bytes
                + 4*(s.elements[0] + s.elements[1] + (mask ? s.result_elements : 0))
                + (m.flag(AIGPU_PATCH_ENABLED) ? 12 : 0));
      }
    }
  }
}

struct Record {
  std::vector<std::string> order;
  size_t stop;
  size_t elements = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    auto symbol = invocation(pass);
    order.emplace_back(symbol.entry);
    if (order.size() == stop) {
      return aigpu::dnn::batch::checked(Status::rejected);
    }
    elements += pass.elements();
    return {};
  }
};

void routes() {
  Model m = base();
  for (bool fold : {false, true}) {
    m.config.controls = fold ? AIGPU_PATCH_FOLD : 0;
    m.config.window.boundary = AIGPU_SPATIAL_REFLECT;
    Data data{m};
    for (size_t i = 0; i < 5; ++i) {
      Record backend{{}, i};
      auto rc = execute(backend, data);
      REQUIRE(rc.success() == (i == 0));
      REQUIRE(backend.order.size() == (i ? i : 4));
      REQUIRE(backend.order.front() == "aigpu_patch_index");
      if (!i) {
        REQUIRE(backend.order[1] == "aigpu_patch_synthesis");
        REQUIRE(backend.order[2] == "aigpu_patch_analysis");
        REQUIRE(backend.order[3] == "aigpu_patch_weight");
        REQUIRE(backend.elements == 72 + 216 + 6);
      }
    }
    data.model.config.gradients = 0;
    Record backend{{}, 0};
    REQUIRE(execute(backend, data).success());
    REQUIRE(backend.order.size() == (fold ? 2 : 1));
    REQUIRE(backend.elements == (fold ? 72 : 216));
  }
}

void invalid() {
  auto reject = [](auto operation) {
    Model m = base();
    operation(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok);
    REQUIRE(!plan.ready());
  };
  reject([](Config& c) { c.optional |= 1; });
  reject([](Config& c) { c.controls = 64; });
  reject([](Config& c) { c.gradients = 4; });
  reject([](Config& c) { c.channels = 0; });
  reject([](Config& c) { c.window.output_padding[0] = 1; });
  reject([](Config& c) { c.window.dilation[1] = 0; });
  reject([](Config& c) {
    c.optional = c.gradients = 0;
    c.controls = AIGPU_PATCH_PER_CHANNEL;
  });
  reject([](Config& c) { c.normalization = 3; });
  reject([](Config& c) { c.epsilon = .1f; });
  reject([](Config& c) { c.epsilon = std::numeric_limits<float>::quiet_NaN(); });
  reject([](Config& c) { c.window.input[0] = c.window.input[1] = UINT32_MAX; });
  reject([](Config& c) { c.channels = c.batches = UINT32_MAX; });
}

} // namespace

int main() {
  sizes();
  routes();
  invalid();
  return check::done("Patch payloads, optional gradient routing and failure propagation");
}
