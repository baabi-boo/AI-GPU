// SPDX-License-Identifier: Apache-2.0
#include "reference.hpp"

using namespace reference;

static void frequencies() {
  std::vector<float> frequencies{1, 0.5f, 0.125f, 0};
  std::vector<Coefficients> data(4 * 7);
  constexpr double pi = 3.14159265358979323846;
  Rotary rotary{location(data), 41, 7, 1, 8};
  Spectrum spec{location(frequencies), 10000, 4, 1.5f, 8, 20};
  BuildRotary build{rotary, spec};
  Metrics stats;
  REQUIRE(Host{5}.run(build, stats) == Status::ok);
  REQUIRE(stats.elements == 0);
  double expected[] = {1, 0.5 * (1 - 0.75 * ((4 * pi - 8) / 12)), 0.125 / 4, 0};
  for (size_t pos = 0; pos < 7; ++pos) {
    for (size_t pair = 0; pair < 4; ++pair) {
      const auto& record = data[pos * 4 + pair];
      double angle = (41 + pos) * expected[pair];
      NEAR(record.cosine, 1.5 * std::cos(angle), 1e-7, 0);
      NEAR(record.sine, 1.5 * std::sin(angle), 1e-7, 0);
    }
  }
  Rotation combination;
  REQUIRE(rotary.combination(40, 1, Direction::forward, combination) == Status::invalid_shape);
  REQUIRE(rotary.combination(0, 0, Direction::forward, combination) == Status::ok);
  NEAR(combination.transform(5, 2), 5, 0, 0);
  frequencies[1] = NAN;
  REQUIRE(Host{1}.run(build, stats) == Status::nonfinite);
  frequencies[1] = -1;
  REQUIRE(Host{1}.run(build, stats) == Status::invalid_argument);
  build.spectrum.short_wavelength = 20;
  REQUIRE(build.check() == Status::invalid_argument);
  build.spectrum = {};
  build.spectrum.inverse_frequencies = build.output.table;
  REQUIRE(build.check() == Status::overlap);
  build.spectrum = {};
  build.output.first_position = UINT32_MAX;
  REQUIRE(build.check() == Status::overflow);
  build.output.first_position = 0;
  build.output.features = 7;
  REQUIRE(build.check() == Status::invalid_shape);
  build.output.features = 8;
  build.output.first_feature = UINT32_MAX;
  REQUIRE(build.check() == Status::overflow);
}

static void compare(Pairing pairing, Stream stream, Order order) {
  Geometry grid{2, 2, 3, 4, 2, 37, 7, order};
  Model model(grid);
  model.bounds = {{2, 3, 5, 2}, {1, 0, 9, 0}};
  model.angles(1, 34, 10, pairing);
  std::vector<Coefficients> data(10 * 17);
  Rotary rotary{location(data), 0, 10, 1, 34, pairing};
  Host runner{13};
  Metrics stats;
  REQUIRE(runner.run(BuildRotary{rotary, {}}, stats) == Status::ok);
  for (size_t i = 0; i < data.size(); ++i) {
    NEAR(data[i].cosine, model.rotations[i].cosine, 1e-6, 0);
    NEAR(data[i].sine, model.rotations[i].sine, 1e-6, 0);
  }
  bool is_query = stream == Stream::query;
  size_t rows = is_query ? model.q_rows : model.k_rows;
  q::Shape shape{rows, 37, Layout::column_major, {q::Format::e3m2, q::Scaling::mx}};
  Pitched source(shape);
  Pitched destination({rows, 37, Layout::row_major, {}});
  auto values = source.fill(is_query ? model.q_data : model.k_data);
  Batch batch{grid, location(model.bounds)};
  Rotate operation{batch, rotary, source.tensor(), destination.output(), stream};
  REQUIRE(runner.run(operation, stats) == Status::ok);
  REQUIRE(stats.elements == rows * 37);
  std::vector<float> expected(rows * 37), active(rows * 37);
  for (size_t b = 0; b < 2; ++b) {
    auto span = model.bounds[b];
    size_t tokens = is_query ? span.queries : span.keys;
    size_t heads = is_query ? 4 : 2;
    for (size_t t = 0; t < tokens; ++t) {
      for (size_t h = 0; h < heads; ++h) {
        size_t row = model.offset(b, t, h, is_query ? 2 : 3, heads);
        auto reference = model.vector(values, row, t + (is_query ? span.query_origin : span.key_origin));
        std::copy(reference.begin(), reference.end(), expected.begin() + row * 37);
        std::copy_n(values.begin() + row * 37, 37, active.begin() + row * 37);
      }
    }
  }
  destination.expect(expected, 1e-6, 1e-6);
  Pitched transpose({rows, 37, Layout::column_major, {}});
  operation.direction = Direction::adjoint;
  operation.input = destination.tensor();
  operation.output = transpose.output();
  REQUIRE(runner.run(operation, stats) == Status::ok);
  transpose.expect(active, 1e-6, 1e-6);
  operation.output = destination.output();
  REQUIRE(operation.check() == Status::overlap);
  operation.output = transpose.output();
  operation.rotary.positions = 3;
  REQUIRE(runner.run(operation, stats) == Status::invalid_shape);
  operation.rotary = rotary;
  for (auto& item : data) {
    item.sine = INFINITY;
  }
  REQUIRE(runner.run(operation, stats) == Status::nonfinite);
}

int main() {
  frequencies();
  for (auto style : {Pairing::split_half, Pairing::interleaved}) {
    for (auto stream : {Stream::query, Stream::key}) {
      compare(style, stream, Order::head_major);
      compare(style, stream, Order::token_major);
    }
  }
  return check::done("attention rotary transforms");
}
