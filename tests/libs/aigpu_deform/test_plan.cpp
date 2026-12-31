// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/deform/runner.hpp"
#include "check.hpp"

#include <array>
#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::deform;
using namespace aigpu::dnn::spatial;
using aigpu::kernels::Status;

void pairs() {
  double storage[4];
  Span<double> table{storage, 4};
  LinearPair pair;
  REQUIRE(pair.save(table, 0) == Status::wrong_order);
  REQUIRE(LinearPair::shift(0, 0, 0, 0, pair) == Status::invalid_argument);
  REQUIRE(LinearPair::shift(0, 0, 1, 4, pair) == Status::invalid_argument);
  REQUIRE(LinearPair::shift(INT64_MAX, 0, 1, 0, pair) == Status::overflow);
  REQUIRE(LinearPair::shift(0, std::numeric_limits<double>::infinity(), 1, 0, pair)
          == Status::nonfinite);
  for (unsigned n = 1; n < 7; ++n) {
    for (unsigned mode = 0; mode < 4; ++mode) {
      for (int origin = -5; origin < 6; ++origin) {
        for (int offset = -9; offset <= 9; ++offset) {
          double shift = offset / 4.;
          REQUIRE(LinearPair::shift(origin, shift, n, mode, pair) == Status::ok);
          REQUIRE(pair.weight(false) + pair.weight(true) == 1);
          REQUIRE(pair.save(table, 0) == Status::ok);
          LinearPair read;
          REQUIRE(LinearPair::load(table, 0, n, read) == Status::ok);
          for (bool side : {false, true}) {
            REQUIRE(read.weight(side) == pair.weight(side));
            REQUIRE(read.site(side) == pair.site(side));
            REQUIRE(read.site(side) >= (mode == 0 ? -1 : 0) && read.site(side) < int64_t(n));
          }
          if (mode == AIGPU_SPATIAL_ZERO && origin + shift >= 0 && origin + shift < n - 1) {
            REQUIRE(read.site(false) + read.weight(true) == origin + shift);
          }
        }
      }
    }
  }
  REQUIRE(pair.save(table, 1) == Status::insufficient_storage);
  REQUIRE(LinearPair::load(table, SIZE_MAX, 6, pair) == Status::insufficient_storage);
  storage[1] = .5;
  REQUIRE(LinearPair::load(table, 0, 6, pair) == Status::malformed);
  storage[1] = 4;
  storage[2] = storage[3] = 0;
  REQUIRE(LinearPair::load(table, 0, 6, pair) == Status::malformed);
}

void interpolation() {
  LinearPair pairs[3];
  Linear stencil;
  Accumulator sums;
  double buffer[32];
  float input[] = {1, 2, 5, 6, 9, 10, 13, 14};
  Interpolation result;
  REQUIRE(stencil.compose(pairs, 0) == Status::invalid_shape);
  REQUIRE(stencil.compose(pairs, 4) == Status::invalid_shape);
  REQUIRE(stencil.compose(pairs, 3) == Status::wrong_order);
  REQUIRE(stencil.scatter(sums, 1) == Status::invalid_shape);
  for (size_t d = 0; d < 3; ++d) {
    REQUIRE(LinearPair::shift(0, .5, 2, 0, pairs[d]) == Status::ok);
  }
  REQUIRE(stencil.compose(pairs, 3) == Status::ok);
  Tensor tensor{1, 8, true};
  REQUIRE(stencil.gather({input, 8}, tensor, 0, 0, true, result) == Status::ok);
  REQUIRE(result.slope[0] == 8 && result.slope[1] == 4 && result.slope[2] == 1);
  REQUIRE(result.sample == 7.5);
  REQUIRE(stencil.gather({input, 7}, tensor, 0, 0, true, result) == Status::insufficient_storage);
  REQUIRE(stencil.gather({input, 8}, tensor, 1, 0, true, result) == Status::insufficient_storage);
  REQUIRE(stencil.gather({input, 8}, tensor, 0, 1, true, result) == Status::invalid_shape);
  REQUIRE(sums.clear({buffer, 31}, 1, 8) == Status::insufficient_storage);
  REQUIRE(sums.clear({buffer, 32}, 1, 8) == Status::ok);
  for (double seed : {0x1p100, 2., -0x1p100}) {
    REQUIRE(stencil.scatter(sums, seed) == Status::ok);
  }
  double out;
  for (size_t site = 0; site < 8; ++site) {
    REQUIRE(sums.read(site, out) == Status::ok && out == .25);
  }
  REQUIRE(sums.read(8, out) == Status::insufficient_storage);
  REQUIRE(sums.add(8, 2, 1) == Status::insufficient_storage);
  for (auto& pair : pairs) {
    REQUIRE(LinearPair::shift(0, 0, UINT32_MAX, 0, pair) == Status::ok);
  }
  REQUIRE(stencil.compose(pairs, 3) == Status::overflow);
}

Model sample() {
  Model m;
  m.config = {{2, 1, {5, 3}, {2, 2}, {1, 2}, {1, 1}, {}, {0, 1}, {}, 0},
              3, 6, 8, 2, 3, 24, 31, 31, AIGPU_DEFORM_SOFTMAX, 2};
  return m;
}

struct Schedule {
  std::vector<std::string> entries;
  size_t count = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    auto call = invocation(pass);
    REQUIRE(pass.tasks() > 0);
    entries.emplace_back(call.entry);
    count += pass.elements();
    return {};
  }
};

void schedule() {
  for (unsigned kind = 0; kind < 3; ++kind) {
    for (unsigned gradient = 0; gradient < 32; ++gradient) {
      for (unsigned controls : {0U, 4U, 16U, 31U}) {
        Model m = sample();
        m.config.modulation = kind;
        m.config.gradients = gradient;
        m.config.controls = controls;
        Sizes s;
        REQUIRE(Bridge::requirements(m.config, s).success());
        REQUIRE(s.rank == 2 && s.output[0] == 4 && s.output[1] == 2);
        REQUIRE(s.elements[0] == 270 && s.elements[1] == 96 && s.elements[4] == 8);
        REQUIRE(s.elements[3] == (m.shared() ? 96U : 288U));
        REQUIRE(s.elements[2] == 2*s.elements[3] && s.result_elements == 192);
        REQUIRE(s.lowered_bytes == (m.lowered() ? 8*18*4*8 : 0));
        Schedule trace;
        REQUIRE(execute(trace, Data{m}).success());
        REQUIRE(trace.count*4 == s.staging_bytes);
        size_t n = 1 + unsigned(m.indexed() || m.normalized()) + unsigned(m.lowered())
                 + unsigned(m.lowered() && m.transpose()) + unsigned(bool(gradient & 18))
                 + (gradient & 1) + unsigned(m.parameters()) + unsigned(m.normalized() && (gradient & 8));
        REQUIRE(trace.entries.size() == n);
        if (m.normalized() && (gradient & 8)) {
          REQUIRE(trace.entries.back() == "aigpu_deform_projection");
        }
      }
    }
  }
}

void invalid() {
  auto reject = [](auto edit) {
    Model m = sample();
    edit(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok);
    REQUIRE(!plan.ready());
  };
  reject([](Config& c) { c.optional = 31; });
  reject([](Config& c) { c.optional = 16; c.gradients = 23; });
  reject([](Config& c) { c.controls = 32; });
  reject([](Config& c) { c.batches = 0; });
  reject([](Config& c) { c.groups = 3; });
  reject([](Config& c) { c.offset_groups = 4; });
  reject([](Config& c) { c.offset_scale = 0; });
  reject([](Config& c) { c.offset_scale = std::numeric_limits<float>::quiet_NaN(); });
  reject([](Config& c) { c.modulation = 3; });
  reject([](Config& c) { c.window.rank = 4; });
  reject([](Config& c) { c.window.output_padding[1] = 1; });
  reject([](Config& c) { c.window.input[0] = c.window.input[1] = UINT32_MAX; });
}

} // namespace

int main() {
  pairs();
  interpolation();
  schedule();
  invalid();
  return check::done("Linear pairs, interpolation, scatter, layout and deformable schedules");
}
