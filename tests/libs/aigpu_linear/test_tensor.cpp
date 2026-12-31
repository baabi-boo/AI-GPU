// SPDX-License-Identifier: Apache-2.0
#include "aigpu_quant/affine.hpp"
#include "tensor_fixture.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <vector>

using namespace tensor_fixture;

namespace {

void round_trip(size_t rows, size_t cols, Layout layout, q::Specification spec) {
  spec.tensor_scale = 0.25f;
  auto values = signal(rows * cols, static_cast<unsigned>(rows + cols));
  q::Shape shape{rows, cols, layout, spec};
  Encoded reference(shape);
  q::Statistics expected = reference.fill(values);
  Pitched pitched(shape);
  t::Convert encode{};
  REQUIRE(t::Tensor::input(input(values, rows, cols), encode.input) == Status::ok);
  encode.output = pitched.output();
  t::Metrics metrics;
  REQUIRE(t::run_host(encode, 7, metrics) == Status::ok);
  REQUIRE(metrics.elements == values.size());
  REQUIRE(metrics.conversion.clipped == expected.clipped);
  REQUIRE(metrics.conversion.zeros == expected.zeros);
  REQUIRE(metrics.conversion.underflow == expected.underflow);
  REQUIRE(metrics.conversion.saturated_scales == expected.saturated_scales);
  REQUIRE(metrics.conversion.input_peak == expected.input_peak);
  REQUIRE(metrics.conversion.max_error == expected.max_error);
  auto packed = pitched.packed();
  REQUIRE(packed.data == reference.data && packed.scales == reference.scales);
  t::Tensor canonical;
  REQUIRE(t::Tensor::input(packed.view(), canonical) == Status::ok);
  REQUIRE(canonical.width() == shape.width() && canonical.lines() == shape.lines());
  t::Reader reader;
  REQUIRE(t::Reader::open(canonical, reader) == Status::ok);
  REQUIRE(reader.validate() == Status::ok);
  auto expected_values = reference.values();
  Pitched floating({cols, rows, Layout::row_major, {q::Format::f32}});
  t::Convert decode{pitched.tensor().transpose(), floating.output(), {}, {}};
  REQUIRE(t::run_host(decode, 1, metrics) == Status::ok);
  auto result = floating.packed().values();
  for (size_t row = 0; row < rows; ++row) {
    for (size_t col = 0; col < cols; ++col) {
      float actual;
      REQUIRE(reader.read(row, col, actual) == Status::ok);
      REQUIRE(actual == expected_values[row * cols + col]);
      REQUIRE(q::bits_of(result[col * rows + row]) == q::bits_of(actual));
    }
  }
  t::Tensor tail;
  REQUIRE(canonical.lines_view(canonical.lines(), 1, tail) == Status::invalid_shape);
  REQUIRE(canonical.lines_view(canonical.lines() - 1, 1, tail) == Status::ok);
  REQUIRE(tail.lines() == 1 && tail.width() == canonical.width());
  REQUIRE(t::Reader::open(tail, reader) == Status::ok);
  REQUIRE(reader.validate() == Status::ok);
  REQUIRE(t::Tensor::destination(packed.writable(), canonical) == Status::ok);
  t::Writer writer;
  REQUIRE(t::Writer::open(canonical, writer) == Status::ok);
  REQUIRE(writer.store({0, 1, 1}, {values.data(), values.size()}, metrics) == Status::invalid_argument);
}

void affine() {
  size_t rows = 5;
  size_t cols = 65;
  auto values = signal(rows * cols);
  auto bias = signal(rows, 7);
  auto row_gain = signal(rows, 8);
  auto col_gain = signal(cols, 9);
  Pitched source({rows, cols, Layout::column_major, {q::Format::e2m3, q::Scaling::mx}});
  auto actual = source.fill(values);
  std::vector<float> fallback(rows * cols);
  t::Tensor target;
  REQUIRE(t::Tensor::destination(contiguous<float>({fallback.data(), fallback.size()}, rows, cols), target)
          == Status::ok);
  t::Conversion launch{};
  std::vector<uint32_t> reports(24);
  std::vector<t::Metrics> metrics(24);
  launch.dispatch = {location(reports), 3, 8};
  launch.metrics = location(metrics);
  launch.operation = {source.tensor(), target, {location(row_gain), location(bias)}, {location(col_gain), {}}};
  REQUIRE(launch.check() == Status::ok);
  uint32_t failed;
  t::Metrics total;
  auto collect = [&] {
    return launch.collect({reports.data(), reports.size()}, {metrics.data(), metrics.size()}, failed, total);
  };
  REQUIRE(collect() == Status::incomplete && failed == 0);
  for (size_t i = 0; i < reports.size(); ++i) {
    launch.execute(reports.size() - 1 - i);
  }
  REQUIRE(collect() == Status::ok && total.elements == values.size());
  for (size_t i = 0; i < values.size(); ++i) {
    size_t row = i / cols;
    size_t col = i % cols;
    REQUIRE(fallback[i] == (actual[i] * row_gain[row] + bias[row]) * col_gain[col]);
  }
  metrics.back().elements = 1;
  REQUIRE(collect() == Status::incomplete);
  metrics.back().conversion.max_error = -1;
  REQUIRE(collect() == Status::malformed);
  launch.metrics = {};
  REQUIRE(collect() == Status::invalid_argument);
  REQUIRE(launch.collect({reports.data(), reports.size()}, {}, failed, total) == Status::ok);
  launch.metrics = {target.data.address, metrics.size() * sizeof(t::Metrics)};
  REQUIRE(launch.check() == Status::overlap);
  launch.metrics = {};
  launch.operation.rows.bias.bytes -= 4;
  REQUIRE(launch.check() == Status::insufficient_storage);
  launch.operation.rows.bias = location(bias);
  bias[3] = NAN;
  REQUIRE(t::run_host(launch.operation, 4, total) == Status::nonfinite);
}

void malformed() {
  t::Reader reader;
  REQUIRE(reader.validate() == Status::invalid_argument);
  Pitched storage({2, 7, Layout::row_major, {q::Format::e2m3}});
  storage.fill(signal(14));
  auto view = storage.tensor();
  REQUIRE(t::Reader::open(view, reader) == Status::ok && reader.validate() == Status::ok);
  storage.data[5] |= 0x80;
  REQUIRE(reader.validate() == Status::malformed);
  t::Writer writer;
  REQUIRE(t::Writer::open(view, writer) == Status::invalid_argument);
  auto invalid = view;
  invalid.pitch = 5;
  REQUIRE(invalid.check() == Status::invalid_layout);
  invalid.pitch = SIZE_MAX;
  REQUIRE(invalid.check() == Status::overflow);
  invalid = view;
  invalid.data.bytes = 1;
  REQUIRE(invalid.check() == Status::insufficient_storage);
  invalid = view;
  invalid.scale_pitch = 1;
  REQUIRE(invalid.check() == Status::invalid_layout);
  Pitched mx({5, 35, Layout::row_major, {q::Format::e3m2, q::Scaling::mx}});
  mx.fill(signal(175));
  auto layer = mx.output();
  REQUIRE(t::Reader::open(layer, reader) == Status::ok);
  mx.scales[0] = 255;
  REQUIRE(reader.validate() == Status::nonfinite);
  mx.scales[0] = 127;
  mx.data[27] = 0xff;
  REQUIRE(reader.validate() == Status::malformed);
  invalid = layer;
  invalid.scales = layer.data;
  REQUIRE(invalid.check() == Status::overlap);
  t::Convert copy{mx.tensor(), layer, {}, {}};
  REQUIRE(copy.check() == Status::overlap);
  t::Metrics metrics;
  REQUIRE(t::run_host(copy, 0, metrics) == Status::invalid_shape);
  REQUIRE(t::Writer::open(layer, writer) == Status::ok);
  auto before = mx.data;
  auto bytes = mx.scales;
  float tail[] = {1, 2, NAN};
  REQUIRE(writer.store({0, 32, 3}, {tail, 3}, metrics) == Status::nonfinite);
  REQUIRE(mx.data == before && mx.scales == bytes && metrics.elements == 0);
}

} // namespace

int main() {
  for (auto spec : formats) {
    for (size_t width : {1, 7, 16, 31, 32, 33, 67, 128}) {
      round_trip(5, width, Layout::row_major, spec);
      round_trip(width, 5, Layout::column_major, spec);
    }
  }
  affine();
  malformed();
  return check::done("Pitched tensor conversion");
}
