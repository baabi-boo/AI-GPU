// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/conv/runner.hpp"
#include "check.hpp"

#include <algorithm>
#include <limits>
#include <tuple>
#include <vector>

namespace {

using namespace aigpu::dnn::conv;
using namespace aigpu::dnn::spatial;
using aigpu::kernels::Status;

Model example() {
  Model m;
  Window w{2, AIGPU_SPATIAL_REFLECT, {4, 5}, {3, 2}, {2, 3}, {1, 2}, {1, 2}, {0, 0}, {}, 0};
  m.config = {w, 2, 6, 4, 2, 28, 31, AIGPU_CONV_ENABLED, AIGPU_CONV_RELU, .5f, -.25f};
  return m;
}

void layouts() {
  for (uint32_t mask = 0; mask <= Model::valid; ++mask) {
    for (uint32_t controls = 0; controls < 32; ++controls) {
      Model m = example();
      auto& c = m.config;
      c.controls = controls;
      c.gradients = mask;
      Sizes sizes{};
      if (m.transposed() && m.lowered()) {
        REQUIRE(!Bridge::requirements(c, sizes).success());
        continue;
      }
      REQUIRE(Bridge::requirements(c, sizes).success());
      auto grid = m.geometry();
      REQUIRE(grid.check() == Status::ok);
      REQUIRE(sizes.output[0] == (m.transposed() ? 8 : 2));
      REQUIRE(sizes.output[1] == (m.transposed() ? 13 : 2));
      REQUIRE(sizes.output[2] == 0);
      REQUIRE(sizes.elements[AIGPU_CONV_X] == 240);
      REQUIRE(sizes.elements[AIGPU_CONV_FILTER] == 72);
      REQUIRE(sizes.result_elements == grid.outputs() * 8);
      REQUIRE(sizes.elements[AIGPU_CONV_RESIDUAL] == sizes.result_elements);
      REQUIRE(bool(sizes.indexed) == (m.reverse() || m.flag(AIGPU_CONV_INDEX)));
      size_t stage = sizes.result_elements;
      size_t sources = mask ? sizes.result_elements : 0;
      for (size_t i = 0; i < Model::operands; ++i) {
        stage += m.wants(i) ? sizes.elements[i] : 0;
        sources += sizes.elements[i];
      }
      size_t temporary = (size_t(m.needs_delta()) + m.wants(AIGPU_CONV_GAIN)) * grid.outputs() * 8;
      size_t bytes = m.flag(AIGPU_CONV_ENABLED) ? grid.outputs() * 2 : 0;
      REQUIRE(sizes.workspace_bytes == sizes.index_bytes + sizes.lowered_bytes + temporary*8);
      REQUIRE(sizes.staging_bytes == stage * 4);
      REQUIRE(sizes.device_bytes == sizes.workspace_bytes + (stage + sources)*4 + bytes);
      REQUIRE(aigpu::dnn::conv::detail::Forward::elements(m)
              + aigpu::dnn::conv::detail::Input::elements(m)
              + aigpu::dnn::conv::detail::Parameters::elements(m) == stage);
    }
  }
}

void bijections() {
  for (uint32_t flags = 0; flags < 4; ++flags) {
    Model m = example();
    m.config.controls = flags;
    Grid grid = m.geometry();
    auto map = aigpu::dnn::conv::detail::Mapping::from(m, grid);
    size_t filters = m.operand_count(AIGPU_CONV_FILTER);
    for (size_t i = 0; i < filters; ++i) {
      size_t input, output, tap;
      map.filter.decode(i, input, output, tap);
      REQUIRE(map.filter.offset(input, output, tap) == i);
      REQUIRE(input / m.fanin() == output / m.fanout());
      REQUIRE(input < m.config.input && output < m.config.output && tap < grid.taps);
    }
    for (auto tensor : {map.x, map.y}) {
      for (size_t i = 0; i < 2*tensor.channels*tensor.spatial; ++i) {
        size_t batch, channel, site;
        tensor.decode(i, batch, channel, site);
        REQUIRE(batch < 2 && channel < tensor.channels && site < tensor.spatial);
        REQUIRE(tensor.offset(batch, channel, site) == i);
      }
    }
    for (bool tap_major : {false, true}) {
      Patches patch{3, 5, 7, tap_major};
      for (size_t i = 0; i < 210; ++i) {
        size_t b, c, r, k;
        patch.decode(i, b, c, r, k);
        REQUIRE(b < 2 && c < 3 && r < 5 && k < 7);
        REQUIRE(patch.offset(b, c, r, k) == i);
      }
    }
  }
}

using Edge = std::tuple<size_t, size_t, size_t>;

void relation(Window w, bool indexed) {
  Grid grid;
  REQUIRE(Grid::describe(w, false, indexed, true, grid) == Status::ok);
  REQUIRE(grid.check() == Status::ok);
  std::vector<double> links(grid.edges), rows(grid.rows), inverse(grid.edges);
  Tables tables{{links.data(), grid.edges}, {rows.data(), grid.rows}, {inverse.data(), grid.edges}};
  if (grid.indexed) {
    for (size_t d = 0; d < grid.rank; ++d) {
      REQUIRE(tables.build(grid, d) == Status::ok);
    }
  }
  Walk walk;
  REQUIRE(Walk::open(grid, tables, walk) == Status::ok);
  std::vector<Edge> forward;
  std::vector<Edge> backward;
  std::vector<Edge> expected;
  for (size_t i = 0; i < grid.right; ++i) {
    auto visit = [&](size_t site, size_t tap) {
      forward.emplace_back(i, site, tap);
      return Status::ok;
    };
    REQUIRE(walk.visit(i, false, visit) == Status::ok);
    for (size_t k = 0; k < grid.taps; ++k) {
      size_t left;
      REQUIRE(walk.source(i, k, left) == Status::ok);
      REQUIRE(left <= grid.left);
      if (left < grid.left) {
        expected.emplace_back(i, left, k);
      }
    }
  }
  for (size_t i = 0; i < grid.left; ++i) {
    auto visit = [&](size_t site, size_t tap) {
      backward.emplace_back(site, i, tap);
      return Status::ok;
    };
    REQUIRE(walk.visit(i, true, visit) == Status::ok);
  }
  REQUIRE(forward == expected);
  std::sort(backward.begin(), backward.end());
  std::sort(expected.begin(), expected.end());
  REQUIRE(backward == expected);
}

void traversal() {
  for (uint32_t mode = 0; mode <= AIGPU_SPATIAL_CIRCULAR; ++mode) {
    for (uint32_t rank = 1; rank <= 3; ++rank) {
      for (uint32_t step = 1; step <= 3; ++step) {
        for (uint32_t spacing = 1; spacing <= 2; ++spacing) {
          Window w{};
          w.rank = rank;
          w.boundary = mode;
          for (size_t d = 0; d < rank; ++d) {
            w.input[d] = 3 + d;
            w.kernel[d] = d == 1 ? 3 : 2;
            w.dilation[d] = spacing;
            w.stride[d] = step;
            w.before[d] = 1 + d;
            w.after[d] = 1;
          }
          relation(w, true);
          if (!mode) {
            relation(w, false);
          }
        }
      }
    }
  }
  Window wrapped{1, AIGPU_SPATIAL_CIRCULAR, {1}, {5}, {2}, {7}, {300}, {7}, {}, 0};
  relation(wrapped, true);
}

void malformed_tables() {
  Model m = example();
  Grid grid = m.geometry();
  std::vector<double> f(grid.edges), r(grid.rows), e(grid.edges);
  Tables tables{{f.data(), f.size()}, {r.data(), r.size()}, {e.data(), e.size()}};
  Walk walk;
  size_t source = 13;
  REQUIRE(walk.source(0, 0, source) == Status::invalid_argument);
  REQUIRE(tables.build(grid, grid.rank) == Status::invalid_argument);
  REQUIRE(tables.build(grid, 0) == Status::ok);
  REQUIRE(tables.build(grid, 1) == Status::ok);
  REQUIRE(Walk::open(grid, tables, walk) == Status::ok);
  Grid damaged = grid;
  ++damaged.axes[1].edge_base;
  REQUIRE(Walk::open(damaged, tables, walk) != Status::ok);
  damaged = grid;
  damaged.axes[0].stride = 0;
  REQUIRE(tables.build(damaged, 0) != Status::ok);
  damaged = grid;
  damaged.axes[0].dilation = UINT32_MAX;
  REQUIRE(tables.build(damaged, 0) != Status::ok);
  damaged = grid;
  ++damaged.taps;
  REQUIRE(Walk::open(damaged, tables, walk) != Status::ok);
  Tables short_view = tables;
  --short_view.forward.size;
  REQUIRE(Walk::open(grid, short_view, walk) == Status::invalid_shape);
  short_view = tables;
  short_view.inverse = tables.forward;
  REQUIRE(tables.build(grid, 0) == Status::ok);
  REQUIRE(short_view.build(grid, 0) == Status::overlap);
  auto visitor = [](size_t, size_t) { return Status::ok; };
  for (double bad : {-1., .25, 0x1p64, std::numeric_limits<double>::quiet_NaN()}) {
    REQUIRE(Tables::decode(bad, SIZE_MAX, source) == Status::malformed);
    f[0] = bad;
    REQUIRE(walk.source(0, 0, source) == Status::malformed);
    REQUIRE(walk.visit(0, false, visitor) == Status::malformed);
    r[0] = bad;
    REQUIRE(walk.visit(0, true, visitor) == Status::malformed);
    r[0] = 0;
    e[0] = bad;
    REQUIRE(walk.visit(0, true, visitor) == Status::malformed);
    REQUIRE(source == 13);
  }
}

void rejected() {
  auto invalid = [](auto change) {
    Model m = example();
    change(m.config);
    Sizes sizes{};
    sizes.device_bytes = 1729;
    REQUIRE(!Bridge::requirements(m.config, sizes).success());
    REQUIRE(sizes.device_bytes == 1729);
  };
  invalid([](Config& c) { c.batches = 0; });
  invalid([](Config& c) { c.groups = 3; });
  invalid([](Config& c) { c.gradients = 32; });
  invalid([](Config& c) { c.optional = 16; });
  invalid([](Config& c) { c.optional |= 1; });
  invalid([](Config& c) { c.beta = 0; });
  invalid([](Config& c) { c.alpha = std::numeric_limits<float>::infinity(); });
  invalid([](Config& c) { c.window.before[1] = 5; });
  invalid([](Config& c) { c.window.after[2] = 1; });
  invalid([](Config& c) { c.window.kernel[1] = 10; });
  invalid([](Config& c) { c.window.stride[1] = 0; });
  invalid([](Config& c) { c.window.output_padding[0] = 1; });
  invalid([](Config& c) { c.window.boundary = 4; });
  invalid([](Config& c) { c.window.rank = 4; });
  invalid([](Config& c) { c.window.rank = 0; });
  invalid([](Config& c) { c.window.reserved = 1; });
  invalid([](Config& c) {
    c.controls = AIGPU_CONV_TRANSPOSE;
    c.window.input[0] = c.window.stride[0] = UINT32_MAX;
    c.window.dilation[0] = c.window.kernel[0] = UINT32_MAX;
  });
  invalid([](Config& c) {
    c.window.input[0] = c.window.input[1] = c.batches = UINT32_MAX;
  });
  invalid([](Config& c) {
    c.window.input[0] = c.window.kernel[0] = c.window.before[0] = UINT32_MAX;
    c.window.boundary = AIGPU_SPATIAL_ZERO;
    c.window.stride[0] = 1;
    c.controls = AIGPU_CONV_INDEX;
  });
}

} // namespace

int main() {
  layouts();
  bijections();
  traversal();
  malformed_tables();
  rejected();
  return check::done("Convolution incidence, shape products, grouped layouts and index validation");
}
