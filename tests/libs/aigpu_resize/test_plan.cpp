// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/resize/runner.hpp"
#include "check.hpp"

#include <algorithm>
#include <limits>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

namespace {

using namespace aigpu::dnn::resize;
using aigpu::dnn::Metrics;
using aigpu::dnn::spatial::Coordinate;
using aigpu::kernels::Status;

Model model() {
  Model m;
  m.config = {{3, {3, 6, 4}, {5, 2, 3}, 3, 2}, 6, 7, 0, AIGPU_RESIZE_LINEAR};
  return m;
}

void positions() {
  for (uint32_t n = 1; n <= 31; ++n) {
    for (uint32_t r = 1; r <= 31; ++r) {
      for (uint32_t i = 0; i < r; ++i) {
        auto p = Coordinate::half_pixel(i, n, r);
        REQUIRE(p.fraction < p.denominator);
        REQUIRE(p.whole * int64_t(p.denominator) + int64_t(p.fraction) == (2LL*i + 1)*n - r);
        NEAR(p.distance(n), (i + .5)*n/r - .5 - n, 1e-14, 0);
        auto q = Coordinate::corners(i, n, r);
        REQUIRE(q.fraction < q.denominator);
        NEAR(q.distance(0), double(i)*(n-1)/std::max(1U, r-1), 1e-14, 0);
        REQUIRE(Coordinate::nearest(i, n, r, false) == i*n/r);
        REQUIRE(Coordinate::nearest(i, n, r, true) == (2*i+1)*n/(2*r));
      }
    }
  }
  constexpr uint32_t n = UINT32_MAX;
  auto last = Coordinate::half_pixel(n-2, n, n-1);
  REQUIRE(last.whole == n-2 && last.fraction == last.denominator-1);
  NEAR(last.distance(n-1), -.5/(n-1), 0, 0);
  auto first = Coordinate::half_pixel(0, 1, n);
  REQUIRE(first.whole == -1 && first.fraction == uint64_t(n)+1);
  REQUIRE(Coordinate::nearest(n-1, n-1, n, true) == n-2);
  REQUIRE(Coordinate::nearest(0, n, 1, true) == n/2);
  auto wide = Axis::make(n, 1, AIGPU_RESIZE_LANCZOS3, true);
  REQUIRE(wide.radius == 3LL*n && wide.capacity == n);
}

void table(Model m) {
  auto g = m.geometry();
  REQUIRE(g.rank == 1);
  auto& axis = g.axes[0];
  Data data{m};
  std::vector<double> rows(2 * g.rows);
  std::vector<double> columns(2 * g.columns);
  std::vector<double> weights(g.weights, std::numeric_limits<double>::quiet_NaN());
  data.planes[Rows] = aigpu::dnn::batch::location(rows);
  data.planes[Weights] = aigpu::dnn::batch::location(weights);
  data.planes[Columns] = aigpu::dnn::batch::location(columns);
  Metrics metrics;
  REQUIRE(detail::Precompute<false>::run(data, {0, g.rows}, metrics) == Status::ok);
  REQUIRE(detail::Precompute<true>::run(data, {0, g.columns}, metrics) == Status::ok);
  detail::Table taps(data, axis);
  for (size_t row = 0; row < axis.count; ++row) {
    Interval coverage;
    REQUIRE(taps.range(row, false, coverage) == Status::ok);
    REQUIRE(coverage.end > coverage.begin && coverage.end - coverage.begin <= axis.capacity);
    double total = 0;
    for (size_t i = 0; i < axis.size; ++i) {
      Interval inverse;
      REQUIRE(taps.range(i, true, inverse) == Status::ok);
      bool contributes = i >= coverage.begin && i < coverage.end;
      REQUIRE(contributes == (row >= inverse.begin && row < inverse.end));
      double value;
      if (contributes) {
        REQUIRE(taps.weight(row, i, value) == Status::ok);
        total += value;
      } else {
        REQUIRE(taps.weight(row, i, value) == Status::malformed);
      }
    }
    NEAR(total, 1, 2e-15, 0);
  }
  Interval range;
  REQUIRE(taps.range(axis.count, false, range) == Status::insufficient_storage);
  REQUIRE(taps.invert(axis.size) == Status::invalid_argument);
  for (double v : {-1., .5, 1e20, std::numeric_limits<double>::quiet_NaN()}) {
    rows[0] = v;
    REQUIRE(taps.range(0, false, range) == Status::malformed);
  }
  REQUIRE(taps.invert(0) == Status::malformed);
}

void boundaries() {
  Model m = model();
  m.config.shape = {2, {2, 2}, {2, 2}, 1, 1};
  m.config.mode = AIGPU_RESIZE_NEAREST;
  auto g = m.geometry();
  Data data{m};
  std::vector<double> rows(2 * g.rows);
  std::vector<double> columns(2 * g.columns);
  std::vector<double> weights(g.weights);
  data.planes[Rows] = aigpu::dnn::batch::location(rows);
  data.planes[Weights] = aigpu::dnn::batch::location(weights);
  data.planes[Columns] = aigpu::dnn::batch::location(columns);
  Metrics metrics;
  REQUIRE(detail::Precompute<false>::run(data, {0, g.rows}, metrics) == Status::ok);
  REQUIRE(detail::Precompute<true>::run(data, {0, g.columns}, metrics) == Status::ok);
  for (size_t axis = 0; axis < g.rank; ++axis) {
    detail::Table table(data, g.axes[axis]);
    for (bool reverse : {false, true}) {
      Interval range;
      REQUIRE(table.range(1, reverse, range) == Status::ok && range.begin == 1 && range.end == 2);
      REQUIRE(table.range(2, reverse, range) == Status::insufficient_storage);
      REQUIRE(table.range(SIZE_MAX, reverse, range) == Status::insufficient_storage);
    }
  }
}

void adjoints() {
  Model m = model();
  for (uint32_t mode = 0; mode < 5; ++mode) {
    for (uint32_t option : {0U, 4U, 8U}) {
      if (mode < 2 && option) {
        continue;
      }
      for (uint32_t n : {1U, 2U, 3U, 5U, 11U, 23U}) {
        for (uint32_t r = 1; r <= 16; ++r) {
          m.config.shape = {1, {n}, {r}, 1, 1};
          m.config.mode = mode;
          m.config.controls = option;
          table(m);
        }
      }
    }
  }
}

struct Recorder {
  size_t stop;
  size_t elements = 0;
  std::vector<std::string> passes;
  std::vector<std::pair<uint32_t, uint32_t>> steps;

  template <typename T>
  aigpu::dnn::batch::Outcome run(const T& op) {
    auto call = invocation(op);
    passes.emplace_back(call.entry);
    REQUIRE(op.tasks() > 0);
    if (stop == passes.size()) {
      return aigpu::dnn::batch::checked(Status::rejected);
    }
    if constexpr (std::is_same_v<T, Resample>) {
      steps.emplace_back(op.step, op.reverse);
    }
    elements += op.elements();
    return {};
  }
};

void schedule() {
  Data data{model()};
  auto g = data.model.geometry();
  REQUIRE(g.path[0].axis == 1 && g.path[1].axis == 2 && g.path[2].axis == 0);
  REQUIRE(g.path[0].source == 72 && g.path[0].target == 24 && g.path[0].inner == 4);
  REQUIRE(g.path[1].source == 24 && g.path[1].target == 18 && g.path[1].inner == 1);
  REQUIRE(g.path[2].source == 18 && g.path[2].target == 30 && g.path[2].inner == 6);
  for (const auto& path : g.path) {
    auto axis = g.axes[path.axis];
    for (size_t result = 0; result < path.target; ++result) {
      auto position = path.position(result, axis, false);
      for (size_t i = 0; i < axis.size; ++i) {
        size_t source = path.replace(result, axis, i, false);
        REQUIRE(source < path.source && path.position(source, axis, true) == i);
        REQUIRE(path.replace(source, axis, position, true) == result);
      }
    }
  }
  for (uint32_t mask = 0; mask <= 7; ++mask) {
    data.model.config.gradients = mask;
    Sizes sizes{};
    REQUIRE(Bridge::requirements(data.model.config, sizes).success());
    REQUIRE(sizes.intermediate_bytes == 8 * 6 * (24 + 18));
    size_t passes = 4 + (mask & 1 ? 4 : 0) + (mask & 6 ? 1 : 0);
    for (size_t fail = 0; fail <= passes; ++fail) {
      Recorder recorder{fail, 0, {}, {}};
      auto result = execute(recorder, data);
      REQUIRE(result.success() == !fail);
      REQUIRE(recorder.passes.front() == "aigpu_resize_filter");
      REQUIRE(recorder.passes.size() == (fail ? fail : passes));
      if (!fail) {
        REQUIRE(recorder.elements * 4 == sizes.staging_bytes);
        REQUIRE(recorder.steps.size() == (mask & 1 ? 6 : 3));
        for (size_t i = 0; i < recorder.steps.size(); ++i) {
          REQUIRE(recorder.steps[i].first == (i < 3 ? i : 5 - i));
          REQUIRE(recorder.steps[i].second == (i >= 3));
        }
      }
    }
  }
}

void bounds() {
  auto reject = [](auto edit) {
    Model m = model();
    edit(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok && !plan.ready());
  };
  reject([](Config& c) { c.optional = 1; });
  reject([](Config& c) { c.controls = 16; });
  reject([](Config& c) { c.controls = AIGPU_RESIZE_ALIGN_CORNERS | AIGPU_RESIZE_ANTIALIAS; });
  reject([](Config& c) {
    c.mode = AIGPU_RESIZE_NEAREST;
    c.controls = AIGPU_RESIZE_ANTIALIAS;
  });
  reject([](Config& c) { c.mode = 5; });
  reject([](Config& c) { c.shape.output[0] = 0; });
  reject([](Config& c) { c.shape.input[0] = c.shape.input[2] = UINT32_MAX; });
  reject([](Config& c) { c.shape.output[1] = c.shape.output[2] = UINT32_MAX; });
  reject([](Config& c) { c.shape.batches = c.shape.channels = UINT32_MAX; });
  reject([](Config& c) {
    c.shape = {3, {1, UINT32_MAX, 1}, {UINT32_MAX, 1, UINT32_MAX}, 1, 1};
  });
}

} // namespace

int main() {
  positions();
  adjoints();
  boundaries();
  schedule();
  bounds();
  return check::done("Resize support, rational coordinates, transpose tables and launch schedules");
}
