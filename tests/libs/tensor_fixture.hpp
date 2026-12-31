// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu_quant/tensor_store.hpp"
#include "check.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace tensor_fixture {

using namespace aigpu::kernels;
namespace t = aigpu::tensor;
namespace q = aigpu::quant;

template <typename T>
Buffer location(std::vector<T>& values) {
  if (values.empty()) {
    return {};
  }
  return {reinterpret_cast<uintptr_t>(values.data()), values.size() * sizeof(T)};
}

template <typename T>
Matrix<const T> input(const std::vector<T>& data, size_t rows, size_t columns) {
  return contiguous<const T>({data.data(), data.size()}, rows, columns);
}

inline std::vector<float> signal(size_t cells, unsigned seed = 1) {
  std::vector<float> values(cells);
  for (size_t i = 0; i < cells; ++i) {
    seed = seed * 1664525u + 1013904223u;
    float value = static_cast<int>((seed >> 12) % 31) - 15;
    values[i] = std::ldexp(value, static_cast<int>(seed % 7) - 5);
  }
  return values;
}

struct Encoded {
  q::Shape shape;
  q::Capacity capacity;
  std::vector<uint8_t> data;
  std::vector<uint8_t> scales;

  explicit Encoded(q::Shape shape)
      : shape(shape) {
    REQUIRE(q::storage_for(shape, capacity) == Status::ok);
    data.resize(capacity.data_bytes);
    scales.resize(capacity.scale_bytes);
  }

  q::Input view() const {
    return {shape, {data.data(), data.size()}, {scales.data(), scales.size()}};
  }

  q::Output writable() {
    return {shape, {data.data(), data.size()}, {scales.data(), scales.size()}};
  }

  q::Statistics fill(const std::vector<float>& values) {
    auto result = q::quantize(input(values, shape.rows, shape.cols), writable());
    REQUIRE(result.status == Status::ok);
    return result.statistics;
  }

  std::vector<float> values() const {
    q::Reader reader;
    REQUIRE(q::Reader::open(view(), reader) == Status::ok);
    std::vector<float> result(shape.rows * shape.cols);
    for (size_t row = 0; row < shape.rows; ++row) {
      for (size_t col = 0; col < shape.cols; ++col) {
        result[row * shape.cols + col] = reader(row, col);
      }
    }
    return result;
  }
};

class Pitched {
public:
  static constexpr uint8_t guard = 0xa5;

  q::Shape shape;
  size_t pitch;
  size_t scale_pitch;
  std::vector<uint8_t> data;
  std::vector<uint8_t> scales;

  explicit Pitched(q::Shape shape, size_t padding = 5, size_t scale_padding = 3)
      : shape(shape) {
    q::Capacity capacity;
    REQUIRE(q::storage_for(shape, capacity) == Status::ok);
    pitch = capacity.line_bytes + padding;
    scale_pitch = capacity.scales_per_line ? capacity.scales_per_line + scale_padding : 0;
    data.assign(shape.lines() * pitch, guard);
    scales.assign(shape.lines() * scale_pitch, guard);
  }

  t::Tensor tensor(t::Access access = t::Access::input) {
    t::Tensor descriptor;
    REQUIRE(t::Tensor::bind(shape, location(data), location(scales), access,
                            descriptor, pitch, scale_pitch) == Status::ok);
    return descriptor;
  }

  t::Tensor output() {
    return tensor(t::Access::writable);
  }

  void assign(const Encoded& packed) {
    auto capacity = packed.capacity;
    REQUIRE(packed.shape.rows == shape.rows && packed.shape.cols == shape.cols);
    REQUIRE(packed.shape.layout == shape.layout && shape.spec.format == packed.shape.spec.format);
    REQUIRE(packed.shape.spec.scaling == shape.spec.scaling);
    REQUIRE(packed.shape.spec.tensor_scale == shape.spec.tensor_scale);
    for (size_t line = 0; line < shape.lines(); ++line) {
      std::copy_n(packed.data.data() + line * capacity.line_bytes, capacity.line_bytes,
                  data.data() + line * pitch);
      if (capacity.scales_per_line) {
        std::copy_n(packed.scales.data() + line * capacity.scales_per_line, capacity.scales_per_line,
                    scales.data() + line * scale_pitch);
      }
    }
  }

  std::vector<float> fill(const std::vector<float>& source) {
    Encoded encoded(shape);
    encoded.fill(source);
    assign(encoded);
    return encoded.values();
  }

  Encoded packed() const {
    Encoded result(shape);
    auto capacity = result.capacity;
    for (size_t line = 0; line < shape.lines(); ++line) {
      std::copy_n(data.data() + line * pitch, capacity.line_bytes,
                  result.data.data() + line * capacity.line_bytes);
      if (capacity.scales_per_line) {
        std::copy_n(scales.data() + line * scale_pitch, capacity.scales_per_line,
                    result.scales.data() + line * capacity.scales_per_line);
      }
      for (size_t i = capacity.line_bytes; i < pitch; ++i) {
        REQUIRE(data[line * pitch + i] == guard);
      }
      for (size_t i = capacity.scales_per_line; i < scale_pitch; ++i) {
        REQUIRE(scales[line * scale_pitch + i] == guard);
      }
    }
    return result;
  }

  void expect(const std::vector<float>& values, double atol = 0, double rtol = 0) const {
    auto observed = packed().values();
    REQUIRE(observed.size() == values.size());
    for (size_t i = 0; i < values.size(); ++i) {
      NEAR(observed[i], values[i], atol, rtol);
    }
  }
};

inline constexpr q::Specification formats[] = {
    {q::Format::f32}, {q::Format::tf32}, {q::Format::f16}, {q::Format::bf16},
    {q::Format::e4m3fn}, {q::Format::e5m2}, {q::Format::e3m2}, {q::Format::e2m3},
    {q::Format::e2m1}, {q::Format::i8}, {q::Format::i4},
    {q::Format::e4m3fn, q::Scaling::mx}, {q::Format::e5m2, q::Scaling::mx},
    {q::Format::e3m2, q::Scaling::mx}, {q::Format::e2m3, q::Scaling::mx},
    {q::Format::e2m1, q::Scaling::mx}, {q::Format::e2m1, q::Scaling::nvfp4}};

} // namespace tensor_fixture
