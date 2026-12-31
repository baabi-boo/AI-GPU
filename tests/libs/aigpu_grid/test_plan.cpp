// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/grid/runner.hpp"
#include "check.hpp"

#include <array>
#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::grid;
using aigpu::kernels::Status;
using detail::Axis;
using detail::Stencil;

Model example() {
  Model m;
  m.config = {{2, {3, 4}, {2, 5}, 2, 3}, 14, 15, AIGPU_GRID_OFFSET,
              AIGPU_GRID_LINEAR, AIGPU_SPATIAL_ZERO};
  return m;
}

void tables() {
  std::array<double, 13> memory;
  aigpu::kernels::Span<double> buffer{memory.data(), memory.size()};
  for (uint32_t length : {1U, 2U, 3U, 5U, UINT32_MAX}) {
    for (uint32_t extension = 0; extension < 4; ++extension) {
      for (bool aligned : {false, true}) {
        Axis axis(length, extension, aligned);
        for (uint32_t mode = 0; mode < 3; ++mode) {
          for (double x : {-1e100, -4.75, -1.5, -.67, 0., .5, 1., 2.5, 4.2, 1e6, 1e200}) {
            Stencil a;
            REQUIRE(Stencil::make(axis, mode, x, a) == Status::ok);
            REQUIRE(a.size() && a.size() <= Stencil::support(mode));
            REQUIRE(a.save(buffer, 0, mode) == Status::ok);
            Stencil b;
            REQUIRE(Stencil::load(buffer, 0, mode, length, b) == Status::ok);
            REQUIRE(a.size() == b.size());
            double value = 0, gradient = 0;
            for (size_t i = 0; i < a.size(); ++i) {
              REQUIRE(a[i].index >= -1 && a[i].index < length);
              REQUIRE(a[i].index >= 0 || extension == AIGPU_SPATIAL_ZERO);
              for (size_t j = 0; j < i; ++j) {
                REQUIRE(a[j].index != a[i].index);
              }
              REQUIRE(b[i].index == a[i].index && b[i].value == a[i].value && b[i].slope == a[i].slope);
              value += a[i].value;
              gradient += a[i].slope;
            }
            NEAR(value, 1, 4e-16, 0);
            NEAR(gradient, 0, 4e-16, 0);
            REQUIRE(a.save(buffer, SIZE_MAX, mode) == Status::insufficient_storage);
            memory[0] = 0;
            REQUIRE(Stencil::load(buffer, 0, mode, length, b) == Status::malformed);
            memory[0] = 1;
            memory[1] = length;
            REQUIRE(Stencil::load(buffer, 0, mode, length, b) == Status::malformed);
            memory[1] = -1;
            memory[3] = std::numeric_limits<double>::quiet_NaN();
            REQUIRE(Stencil::load(buffer, 0, mode, length, b) == Status::malformed);
          }
        }
      }
    }
  }
}

double field(const Axis& axis, uint32_t mode, double x, bool derivative) {
  Stencil row;
  REQUIRE(Stencil::make(axis, mode, x, row) == Status::ok);
  double out = 0;
  for (size_t i = 0; i < row.size(); ++i) {
    double value = std::cos(1.7 * double(row[i].index));
    out += (derivative ? row[i].slope : row[i].value) * value;
  }
  return out;
}

void differences() {
  constexpr double h = 1e-5;
  for (uint32_t n = 1; n <= 6; ++n) {
    for (uint32_t extension = 0; extension < 4; ++extension) {
      for (bool aligned : {false, true}) {
        Axis axis(n, extension, aligned);
        for (int i = -38; i < 39; ++i) {
          double x = i * .25 + .137;
          for (uint32_t mode = 0; mode < 3; ++mode) {
            double slope = field(axis, mode, x, true);
            double numerical = (field(axis, mode, x+h, false) - field(axis, mode, x-h, false)) / (2*h);
            NEAR(slope, numerical, 1.2e-9, 0);
          }
        }
      }
    }
  }
}

void parameters() {
  for (uint32_t flags : {0U, 32U, 64U, 96U}) {
    for (uint32_t mask = 0; mask < 16; ++mask) {
      Model m = example();
      m.config.controls |= flags | AIGPU_GRID_ENABLED;
      m.config.gradients = mask;
      Sizes info{};
      REQUIRE(Bridge::requirements(m.config, info).success());
      REQUIRE(info.elements[AIGPU_GRID_X] == 72 && info.result_elements == 60);
      REQUIRE(info.elements[AIGPU_GRID_FILL] == 3);
      REQUIRE(info.elements[AIGPU_GRID_FIELD] == (flags & AIGPU_GRID_SHARED_FIELD ? 20 : 40));
      REQUIRE(info.elements[AIGPU_GRID_MATRIX] == (flags & AIGPU_GRID_SHARED_MATRIX ? 6 : 12));
      size_t n = info.result_elements;
      size_t inputs = mask ? n : 0;
      for (size_t i = 0; i < 4; ++i) {
        n += mask & (1U << i) ? info.elements[i] : 0;
        inputs += info.elements[i];
      }
      REQUIRE(info.staging_bytes == n * 4);
      REQUIRE(info.device_bytes == (inputs + n) * 4 + 20 + info.workspace_bytes);
      REQUIRE(info.stencil_bytes == 20 * 2 * 7 * 8);
      REQUIRE(info.coordinate_bytes == (mask & 6 ? 20 * 2 * 8 : 0));
      size_t scratch = (mask & 1 ? 72 : 0) + (mask & 8 ? 6 : 0);
      REQUIRE(info.scatter_bytes == scratch * 16);
      REQUIRE(detail::Sample::tasks(m) == (mask & 9 ? 6 : 60));
      REQUIRE(detail::Sample::elements(m) + detail::Parameters::elements(m) == n);
    }
  }
}

struct Capture {
  size_t stop;
  std::vector<std::string> entries;

  template <typename T>
  aigpu::dnn::batch::Outcome run(const T& pass) {
    auto call = invocation(pass);
    entries.emplace_back(call.entry);
    if (entries.size() == stop) {
      return aigpu::dnn::batch::checked(Status::rejected);
    }
    return {};
  }
};

void routes() {
  Data data{example()};
  for (size_t stop = 0; stop <= 4; ++stop) {
    Capture recorder{stop, {}};
    auto outcome = execute(recorder, data);
    REQUIRE(outcome.success() == !stop);
    REQUIRE(recorder.entries.size() == (stop ? stop : 4));
    REQUIRE(recorder.entries.front() == "aigpu_grid_prepare");
    if (!stop) {
      REQUIRE(recorder.entries[1] == "aigpu_grid_sample");
      REQUIRE(recorder.entries[2] == "aigpu_grid_slope");
      REQUIRE(recorder.entries[3] == "aigpu_grid_parameters");
    }
  }
  data.model.config.gradients = 9;
  Capture record{0, {}};
  REQUIRE(execute(record, data).success());
  REQUIRE(record.entries.size() == 3 && record.entries[2] == "aigpu_grid_parameters");
  affine::Data generated;
  generated.model.config = {2, {5, 1}, 2, 0, 1, AIGPU_GRID_SHARED_MATRIX};
  affine::Sizes sizes{};
  REQUIRE(affine::Bridge::requirements(generated.model.config, sizes).success());
  REQUIRE(!sizes.workspace_bytes && sizes.elements[0] == 6 && !sizes.elements[1]);
  REQUIRE(sizes.staging_bytes == 4 * (20 + 6));
  record.entries.clear();
  REQUIRE(affine::execute(record, generated).success());
  REQUIRE(record.entries.size() == 2);
  REQUIRE(record.entries.front() == "aigpu_affine_grid_generate");
  REQUIRE(record.entries.back() == "aigpu_affine_grid_gradient");
}

void invalid() {
  auto reject = [](auto edit) {
    auto m = example();
    edit(m.config);
    Plan p;
    REQUIRE(Plan::describe(m, p) != Status::ok && !p.ready());
  };
  reject([](Config& c) { c.controls = 0; });
  reject([](Config& c) { c.controls = 128; });
  reject([](Config& c) { c.optional |= 1; });
  reject([](Config& c) { c.gradients = 16; });
  reject([](Config& c) { c.boundary = AIGPU_SPATIAL_EDGE; });
  reject([](Config& c) { c.boundary = 4; });
  reject([](Config& c) { c.mode = 3; });
  reject([](Config& c) { c.shape.rank = 0; });
  reject([](Config& c) { c.shape.channels = 0; });
  reject([](Config& c) { c.shape.output[2] = 1; });
  reject([](Config& c) { c.shape.input[1] = 0; });
  reject([](Config& c) { c.shape.output[0] = c.shape.output[1] = UINT32_MAX; });
  reject([](Config& c) {
    c.shape.output[1] = UINT32_MAX;
    c.shape.batches = UINT32_MAX;
  });
  reject([](Config& c) { c.optional = c.gradients = 0; });
  reject([](Config& c) {
    c.controls = AIGPU_GRID_SHARED_MATRIX;
    c.optional = c.gradients = 2;
  });
  affine::Model model;
  model.config = {1, {3}, 2, 0, 1, AIGPU_GRID_SHARED_FIELD};
  REQUIRE(model.check() == Status::invalid_argument);
  model.config.controls = AIGPU_GRID_PIXEL;
  REQUIRE(model.check() == Status::unsupported);
  model.config.controls = 0;
  model.config.batches = 0;
  REQUIRE(model.check() == Status::invalid_shape);
}

} // namespace

int main() {
  tables();
  differences();
  parameters();
  routes();
  invalid();
  return check::done("Tensor interpolation, boundary slopes, bounds and affine plans");
}
