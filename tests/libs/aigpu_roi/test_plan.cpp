// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/roi/runner.hpp"
#include "check.hpp"

#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::roi;
using aigpu::kernels::Span;
using aigpu::kernels::Status;

Model sample() {
  Model m;
  m.config = {2, {4, 5}, {3, 2}, {2, 2}, 3, 12, 7, 2, 12, 15,
              AIGPU_ROI_ENABLED | AIGPU_ROI_TABLE, AIGPU_ROI_ALIGN_AVERAGE,
              AIGPU_ROI_CLIP, 4, {1, 1}, .25f};
  return m;
}

void spacing() {
  for (size_t n = 1; n < 10; ++n) {
    for (size_t count = 1; count < 7; ++count) {
      for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < count; ++j) {
          double u = (double(i) + (j + .5)/count) / n;
          auto standard = detail::Midpoint::make(i, n, j, count, false);
          auto centered = detail::Midpoint::make(i, n, j, count, true);
          NEAR(standard.scaled(1).value(), u, 3e-16, 3e-16);
          NEAR(centered.scaled(1).value(), u-.5, 3e-16, 3e-16);
          REQUIRE(standard.scaled(n * count).value() == i * count + j + .5);
          REQUIRE(standard.scaled(n * count).low == 0);
        }
      }
    }
  }
  auto m = sample();
  detail::Axis axis;
  size_t count = 1;
  m.config.samples[0] = 0;
  REQUIRE(axis.align(m, 0, 1, 7, count) == Status::ok);
  REQUIRE(count == 2 && axis.samples == 2 && axis.width == 6);
  REQUIRE(axis.align(m, 0, 1, 7.00001, count) == Status::invalid_shape);
  REQUIRE(axis.align(m, 0, 1, 1.5, count) == Status::ok);
  REQUIRE(axis.width == 1 && !axis.variable);
  REQUIRE(axis.align(m, 0, 2, 1, count) == Status::invalid_argument);
  REQUIRE(axis.pool(m.config, 0, 2, 2) == Status::invalid_argument);
  REQUIRE(axis.pool(m.config, 0, -1.5, 1.5) == Status::ok);
  REQUIRE(axis.origin == -2 && axis.width == 5);
}

void tables() {
  double storage[18]{};
  Span<double> buffer{storage, 18};
  Span<double> row;
  auto m = sample();
  auto geometry = m.geometry();
  using detail::Stencil;
  REQUIRE(Stencil::address(buffer, geometry, 0, 1, 2, row) == Status::ok);
  REQUIRE(row.data == storage + 9 && row.size == 9);
  REQUIRE(Stencil::address(buffer, geometry, 1, 0, 2, row) == Status::insufficient_storage);
  REQUIRE(Stencil::address(buffer, geometry, 0, 2, 2, row) == Status::invalid_argument);
  REQUIRE(Stencil::address(buffer, geometry, geometry.fields, 0, 2, row) == Status::invalid_argument);
  detail::Point point;
  point.pixel[0] = {-1, -0x1p-90};
  point.pixel[1] = {2};
  Stencil stencil;
  REQUIRE(stencil.make(m, point) == Status::ok && stencil.outside);
  REQUIRE(stencil.save(row, 2) == Status::ok);
  REQUIRE(stencil.load(row, m.config) == Status::ok && stencil.outside);
  row[0] = 4;
  REQUIRE(stencil.load(row, m.config) == Status::malformed);
  point.pixel[0] = {4, 0};
  REQUIRE(stencil.make(m, point) == Status::ok && !stencil.outside);
  REQUIRE(stencil.save(row, 2) == Status::ok);
  REQUIRE(stencil.load(row, m.config) == Status::ok && !stencil.outside);
  REQUIRE(stencil.pairs[0].site(false) == 3 && stencil.pairs[0].site(true) == 3);
  row[1] = -2;
  REQUIRE(stencil.load(row, m.config) == Status::malformed);
  REQUIRE(stencil.save(buffer, 2) == Status::insufficient_storage);
  m.config.boundary = AIGPU_SPATIAL_CIRCULAR;
  point.pixel[0] = {0x1p70, .25};
  REQUIRE(stencil.make(m, point) == Status::ok);
  REQUIRE(stencil.pairs[0].site(true) == 1 && stencil.pairs[0].weight(true) == .25);
  m.config.boundary = AIGPU_SPATIAL_REFLECT;
  point.pixel[0] = {-0x1p70, 0};
  REQUIRE(stencil.make(m, point) == Status::ok);
  REQUIRE(stencil.pairs[0].site(false) == 2);
  point.pixel[0] = {std::numeric_limits<double>::infinity()};
  REQUIRE(stencil.make(m, point) == Status::nonfinite);
}

void clipped() {
  auto layout = detail::Layout::bind(Data{sample()});
  detail::Region region;
  region.active = true;
  region.axes[0].origin = -3;
  region.axes[0].width = 6;
  region.axes[1].origin = 3;
  region.axes[1].width = 4;
  detail::IntegerBin bin;
  REQUIRE(detail::IntegerBin::describe(layout, region, 0, bin) == Status::ok);
  REQUIRE(!bin.count);
  REQUIRE(detail::IntegerBin::describe(layout, region, 2, bin) == Status::ok);
  REQUIRE(bin.count == 2);
  size_t site;
  REQUIRE(bin.site(0, site) == Status::ok && site == 3);
  REQUIRE(bin.site(1, site) == Status::ok && site == 4);
  REQUIRE(bin.site(2, site) == Status::invalid_argument);
  REQUIRE(detail::IntegerBin::describe(layout, region, 4, bin) == Status::ok);
  REQUIRE(bin.count == 4 && bin.site(3, site) == Status::ok && site == 14);
  REQUIRE(detail::IntegerBin::describe(layout, region, 6, bin) == Status::invalid_argument);
  bin.extent[0] = 0;
  REQUIRE(bin.site(0, site) == Status::malformed);

  using detail::Selection;
  double winner = 1;
  Interval selected;
  REQUIRE(Selection::restrict_to({}, 0, 4, selected) == Status::ok && selected.end == 4);
  REQUIRE(Selection::restrict_to({&winner, 1}, 0, 2, selected) == Status::ok);
  REQUIRE(selected.begin == 1 && selected.end == 2);
  REQUIRE(Selection::restrict_to({&winner, 1}, 0, 1, selected) == Status::malformed);
  winner = -1;
  REQUIRE(Selection::restrict_to({&winner, 1}, 0, 2, selected) == Status::malformed);
  winner = 1.5;
  REQUIRE(Selection::restrict_to({&winner, 1}, 0, 2, selected) == Status::malformed);
  REQUIRE(Selection::restrict_to({&winner, 1}, 1, 2, selected) == Status::insufficient_storage);
}

struct Trace {
  size_t elements = 0;
  std::vector<std::string> calls;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    auto call = invocation(pass);
    REQUIRE(pass.tasks() > 0);
    calls.emplace_back(call.entry);
    elements += pass.elements();
    return {};
  }
};

void plans() {
  for (uint32_t mode = 0; mode < 4; ++mode) {
    for (uint32_t options = 0; options < 16; ++options) {
      for (uint32_t gradient = 0; gradient < 16; ++gradient) {
        auto m = sample();
        auto& c = m.config;
        c.controls = options;
        c.mode = mode;
        c.gradients = gradient;
        if (m.quantized()) {
          c.optional = 8;
          c.gradients &= 9;
          c.controls &= ~AIGPU_ROI_ALIGNED;
          c.sample_limit = 0;
          c.samples[0] = c.samples[1] = 0;
          c.offset_scale = 0;
        } else {
          c.controls |= AIGPU_ROI_TABLE | AIGPU_ROI_ROTATED;
        }
        Sizes s;
        REQUIRE(Bridge::requirements(c, s).success());
        REQUIRE(s.elements[0] == 720 && s.elements[3] == 84);
        REQUIRE(s.box_columns == (m.quantized() ? 5 : 6));
        REQUIRE(s.elements[2] == (m.quantized() ? 0 : 168));
        REQUIRE(s.output_channels == (m.position_sensitive() ? 2 : 12));
        REQUIRE(s.table_bytes == (m.quantized() ? 0 : 8*84*4*9));
        REQUIRE(s.scatter_bytes == ((gradient & 1) ? 16 * 720 : 0));
        Trace trace;
        REQUIRE(execute(trace, Data{m}).success());
        REQUIRE(trace.elements * 4 == s.staging_bytes);
        if (!m.quantized()) {
          REQUIRE(trace.calls.front() == "aigpu_roi_prepare");
        }
        if (m.wants(AIGPU_ROI_BOXES)) {
          REQUIRE(trace.calls.back() == "aigpu_roi_boxes");
        }
        auto layout = detail::Layout::bind(Data{m});
        for (size_t i = 0; i < c.channels; ++i) {
          auto bins = layout.bins(i);
          for (size_t j = bins.begin; j < bins.end; ++j) {
            REQUIRE(layout.input(layout.output(i), j) == i);
          }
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
    REQUIRE(Plan::describe(m, plan) != Status::ok && !plan.ready());
  };
  reject([](Config& c) { c.rank = 4; });
  reject([](Config& c) { c.input[2] = 1; });
  reject([](Config& c) { c.samples[2] = 1; });
  reject([](Config& c) { c.sample_limit = 3; });
  reject([](Config& c) { c.groups = 5; });
  reject([](Config& c) { c.optional |= 2; });
  reject([](Config& c) { c.mode = AIGPU_ROI_POOL_AVERAGE; });
  reject([](Config& c) { c.boundary = 5; });
  reject([](Config& c) { c.spatial_scale[0] = 0; });
  reject([](Config& c) { c.offset_scale = -1; });
  reject([](Config& c) { c.controls = AIGPU_ROI_CLOCKWISE; });
  reject([](Config& c) { c.controls = 512; });
  reject([](Config& c) { c.channels = c.batches = UINT32_MAX; c.groups = 1; });
  reject([](Config& c) { c.sample_limit = c.regions = UINT32_MAX; });
}

} // namespace

int main() {
  spacing();
  tables();
  clipped();
  plans();
  invalid();
  return check::done("ROI geometry, sample limits, stencils, winners and pass plans");
}
