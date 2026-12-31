// SPDX-License-Identifier: Apache-2.0
#include "aigpu_quant/af4s_matrix.hpp"
#include "aigpu_quant/device.hpp"
#include "check.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <random>
#include <vector>

using namespace aigpu::quant;
using namespace aigpu::kernels;

namespace {

template <typename T>
Span<T> span(std::vector<T>& v) {
  return {v.data(), v.size()};
}

struct Binary {
  Format type;
  int sign;
  int mantissa;
  int bias;
  int limit;
  int padding;
};

constexpr Binary cases[] = {
    {Format::e2m1, 8, 1, 1, 7, 0}, {Format::e2m3, 32, 3, 1, 31, 0},
    {Format::e3m2, 32, 2, 3, 31, 0}, {Format::e4m3fn, 128, 3, 7, 126, 0},
    {Format::e5m2, 128, 2, 15, 123, 0}, {Format::f16, 32768, 10, 15, 31743, 0},
    {Format::bf16, 32768, 7, 127, 32639, 0}, {Format::tf32, 262144, 10, 127, 261119, 13}};

double numeric(Binary format, int magnitude) {
  int unit = 1 << format.mantissa;
  int exponent = magnitude / unit;
  int fraction = magnitude % unit;
  double significand = (exponent > 0 ? 1.0 : 0.0) + double(fraction) / unit;
  return std::ldexp(significand, std::max(1, exponent) - format.bias);
}

void check_binary() {
  for (auto format : cases) {
    for (int m = 0; m < format.sign; ++m) {
      for (int sign = 0; sign <= 1; ++sign) {
        uint32_t code = uint32_t(m + sign * format.sign) << format.padding;
        float y = -123;
        if (m > format.limit) {
          REQUIRE(decode(code, format.type, y) == Status::nonfinite);
          REQUIRE(y == -123);
          continue;
        }
        auto expected = static_cast<float>(numeric(format, m));
        expected = sign ? -expected : expected;
        REQUIRE(decode(code, format.type, y) == Status::ok);
        REQUIRE(y == expected && std::signbit(y) == std::signbit(expected));
        uint32_t back;
        REQUIRE(encode(y, format.type, back) == Status::ok);
        REQUIRE(back == code);
        if (m < format.limit) {
          double boundary = (numeric(format, m) + numeric(format, m + 1)) / 2;
          float center = static_cast<float>(boundary);
          REQUIRE(double(center) == boundary);
          float below = std::nextafter(center, 0.0f);
          float above = std::nextafter(center, INFINITY);
          uint32_t upper = code + (1u << format.padding);
          REQUIRE(encode(sign ? -below : below, format.type, back) == Status::ok && back == code);
          REQUIRE(encode(sign ? -above : above, format.type, back) == Status::ok && back == upper);
          REQUIRE(encode(sign ? -center : center, format.type, back) == Status::ok);
          REQUIRE(back == (m % 2 == 0 ? code : upper));
        }
      }
    }
    uint32_t saturated = 0;
    REQUIRE(encode(std::numeric_limits<float>::max(), format.type, saturated) == Status::ok);
    REQUIRE(saturated == uint32_t(format.limit) << format.padding);
  }
  for (Format type : {Format::i4, Format::i8}) {
    int limit = type == Format::i4 ? 8 : 128;
    for (int i = -1024; i <= 1024; ++i) {
      float x = float(i) * 0.25f;
      int expected = std::clamp(static_cast<int>(std::nearbyint(double(x))), -limit, limit - 1);
      uint32_t code;
      float y;
      REQUIRE(encode(x, type, code) == Status::ok);
      REQUIRE(code == (uint32_t(expected) & uint32_t(2 * limit - 1)));
      REQUIRE(decode(code, type, y) == Status::ok && y == expected);
    }
  }
  float y;
  uint32_t code = 789;
  for (float x : {0.0f, -0.0f, std::numeric_limits<float>::denorm_min(), -23.0f,
                  std::numeric_limits<float>::max()}) {
    REQUIRE(encode(x, Format::f32, code) == Status::ok);
    REQUIRE(decode(code, Format::f32, y) == Status::ok && bits_of(y) == bits_of(x));
  }
  REQUIRE(decode(0x3f800001, Format::tf32, y) == Status::malformed);
  REQUIRE(decode(0x7f800000, Format::f32, y) == Status::nonfinite);
  REQUIRE(decode(0x100, Format::e5m2, y) == Status::malformed);
  REQUIRE(encode(NAN, Format::e2m1, code) == Status::nonfinite);
  REQUIRE(encode(INFINITY, Format::f16, code) == Status::nonfinite);
  REQUIRE(encode(1.0f, static_cast<Format>(99), code) == Status::unsupported);
  REQUIRE(decode(1, static_cast<Format>(99), y) == Status::unsupported);
  for (int e = -127; e <= 127; ++e) {
    REQUIRE(decode_scale(static_cast<uint8_t>(127 + e), y) == Status::ok);
    REQUIRE(y == std::ldexp(1.0f, e));
  }
  REQUIRE(decode_scale(255, y) == Status::nonfinite);
  uint8_t scale;
  REQUIRE(shared_exponent(Format::e2m1, -2, scale) == Status::invalid_argument);
  REQUIRE(shared_exponent(Format::e5m2, NAN, scale) == Status::nonfinite);
  REQUIRE(shared_exponent(Format::bf16, 1, scale) == Status::unsupported);
  for (int e = -149; e <= 127; ++e) {
    REQUIRE(shared_exponent(Format::e2m1, std::ldexp(1.0f, e), scale) == Status::ok);
    REQUIRE(scale == std::max(0, e + 125));
  }
}

void check_views() {
  float data[14]{};
  Matrix<float> matrix{view(data), 3, 4, 5};
  REQUIRE(matrix.check() == Status::ok);
  Matrix<float> sub;
  REQUIRE(matrix.window(1, 2, 2, 2, sub) == Status::ok);
  sub.transpose()(1, 0) = 3;
  REQUIRE(data[8] == 3 && sub.elements() == 7);
  REQUIRE(sub.region().overlaps(matrix.region()));
  REQUIRE(!matrix.region().overlaps(Region{matrix.region().start + sizeof(data), 1}));
  REQUIRE(matrix.window(1, 2, SIZE_MAX, 1, sub) == Status::invalid_shape);
  matrix.stride = SIZE_MAX;
  REQUIRE(matrix.check() == Status::overflow);
  matrix.stride = 3;
  REQUIRE(matrix.check() == Status::invalid_layout);
  matrix.stride = 5;
  matrix.storage.size = 13;
  REQUIRE(matrix.check() == Status::insufficient_storage);
  matrix.layout = static_cast<Layout>(3);
  REQUIRE(matrix.check() == Status::invalid_layout);
  Span<float> unaligned{reinterpret_cast<float*>(uintptr_t{3}), 1};
  REQUIRE(unaligned.check(1) == Status::misaligned);
  Span<float> bad{reinterpret_cast<float*>(UINTPTR_MAX - 3), 2};
  REQUIRE(bad.check(2) == Status::overflow);
  size_t result;
  REQUIRE(!checked_align(SIZE_MAX, 8, result));
  REQUIRE(!checked_align(1, 0, result));
  Interval part{};
  REQUIRE(partition(2, 0, 0, part) == Status::invalid_argument);
  REQUIRE(partition(1, 2, 2, part) == Status::invalid_argument);
  REQUIRE(partition(SIZE_MAX, 7, 6, part) == Status::ok && part.end == SIZE_MAX);
}

struct Buffers {
  Shape shape;
  Capacity sizes{};
  std::vector<uint8_t> data;
  std::vector<uint8_t> scales;

  explicit Buffers(Shape dimensions)
      : shape(dimensions) {
    REQUIRE(storage_for(shape, sizes) == Status::ok);
    data.resize(sizes.data_bytes + 1, 0xe7);
    scales.resize(sizes.scale_bytes + 1, 0x73);
  }

  Output destination() {
    return {shape, span(data), span(scales)};
  }

  Input source() {
    return destination().read_only();
  }

  void guards() const {
    REQUIRE(data.back() == 0xe7);
    REQUIRE(scales.back() == 0x73);
  }
};

uint32_t extract(const Buffers& buffer, size_t line, size_t lane) {
  size_t bits = encoding(buffer.shape.spec.format).bits;
  uint32_t value = 0;
  for (size_t i = 0; i < bits; ++i) {
    size_t bit = lane * bits + i;
    uint8_t b = buffer.data[line * buffer.sizes.line_bytes + bit / 8];
    value |= uint32_t((b >> (bit % 8)) & 1) << i;
  }
  return value;
}

void check_planes() {
  std::mt19937 generator(87231);
  std::vector<float> input(37 * 35);
  auto source = contiguous(span(input), 37, 35);
  for (auto& x : input) {
    x = (static_cast<int>(generator() % 32768) - 16384) * 0.003125f;
  }
  source(0, 0) = -0.0f;
  source(36, 34) = 0.0f;
  for (auto format : {Format::f32, Format::tf32, Format::bf16, Format::f16, Format::e5m2,
                      Format::e4m3fn, Format::e3m2, Format::e2m3, Format::e2m1,
                      Format::i8, Format::i4}) {
    for (auto layout : {Layout::row_major, Layout::column_major}) {
      for (auto scaling : {Scaling::uniform, Scaling::mx, Scaling::nvfp4}) {
        Shape shape{37, 35, layout, {format, scaling, 0.5f}};
        if ((scaling == Scaling::mx && (encoding(format).bits > 8 || encoding(format).integer()))
            || (scaling == Scaling::nvfp4 && format != Format::e2m1)) {
          Capacity cap;
          REQUIRE(storage_for(shape, cap) == Status::unsupported);
          continue;
        }
        Buffers encoded(shape);
        auto result = quantize(source.read_only(), encoded.destination());
        REQUIRE(result.status == Status::ok);
        encoded.guards();
        Buffers parallel(shape);
        for (size_t worker = 0; worker < 9; ++worker) {
          Interval interval{};
          REQUIRE(partition(shape.lines(), 9, worker, interval) == Status::ok);
          REQUIRE(quantize_lines(source.read_only(), parallel.destination(), interval).status == Status::ok);
        }
        REQUIRE(parallel.data == encoded.data);
        REQUIRE(parallel.scales == encoded.scales);
        Reader reader;
        REQUIRE(Reader::open(encoded.source(), reader) == Status::ok);
        std::vector<float> recovered(input.size());
        REQUIRE(reader.unpack(contiguous(span(recovered), 37, 35)) == Status::ok);
        float error = 0;
        size_t zeros = 0;
        for (size_t line = 0; line < shape.lines(); ++line) {
          for (size_t i = 0; i < shape.width(); ++i) {
            size_t row = layout == Layout::row_major ? line : i;
            size_t col = layout == Layout::row_major ? i : line;
            float scale = shape.spec.tensor_scale;
            if (scaling != Scaling::uniform) {
              size_t group = shape.spec.group_size();
              size_t begin = i / group * group;
              float peak = 0;
              for (size_t j = begin; j < std::min(begin + group, shape.width()); ++j) {
                float x = layout == Layout::row_major ? source(line, j) : source(j, line);
                peak = std::max(peak, std::abs(x));
              }
              size_t offset = line * encoded.sizes.scales_per_line + i / group;
              uint8_t code = encoded.scales[offset];
              if (scaling == Scaling::mx) {
                int exponent = peak == 0 ? 0 : std::ilogb(peak / scale) - std::ilogb(encoding(format).max_value);
                REQUIRE(code == 127 + exponent);
                scale *= std::ldexp(1.0f, exponent);
              } else {
                float adjusted;
                REQUIRE(decode(code, Format::e4m3fn, adjusted) == Status::ok);
                scale *= adjusted;
              }
            }
            uint32_t raw;
            REQUIRE(encode(source(row, col) / scale, format, raw) == Status::ok);
            REQUIRE(raw == extract(encoded, line, i));
            REQUIRE(raw == reader.raw(row, col));
            float reference;
            REQUIRE(decode(raw, format, reference) == Status::ok);
            REQUIRE(recovered[row * 35 + col] == reference * scale);
            error = std::max(error, std::abs(source(row, col) - reference * scale));
            zeros += reference == 0;
          }
          for (size_t i = shape.width(); i < encoded.sizes.padded_width; ++i) {
            REQUIRE(extract(encoded, line, i) == 0);
          }
        }
        REQUIRE(result.statistics.max_error == error);
        REQUIRE(result.statistics.zeros == zeros);
        Buffers transposed({37, 35, Layout::column_major, {Format::f32}});
        REQUIRE(requantize(reader, transposed.destination()).status == Status::ok);
        REQUIRE(Reader::open(transposed.source(), reader) == Status::ok);
        REQUIRE(reader(23, 17) == recovered[23 * 35 + 17]);
      }
    }
  }
}

void check_failures() {
  std::vector<float> input{0, 1, -3, 4, 6, NAN};
  Matrix<const float> src = contiguous(span(input), 2, 3).read_only();
  Buffers target({2, 3, Layout::row_major, {Format::e2m1, Scaling::mx}});
  Output out = target.destination();
  auto before = target.data;
  auto before_scales = target.scales;
  REQUIRE(quantize(src, out).status == Status::nonfinite);
  REQUIRE(target.data == before && target.scales == before_scales);
  REQUIRE(quantize_lines(src, out, {0, 3}).status == Status::invalid_argument);
  input.back() = 0.125f;
  out.scales.data = out.data.data;
  REQUIRE(quantize(src, out).status == Status::overlap);
  out.scales = span(target.scales);
  out.data.data = reinterpret_cast<uint8_t*>(input.data());
  REQUIRE(quantize(src, out).status == Status::overlap);
  out = target.destination();
  out.data.size = 31;
  REQUIRE(quantize(src, out).status == Status::insufficient_storage);
  out = target.destination();
  REQUIRE(quantize(src, out).status == Status::ok);
  Reader reader;
  REQUIRE(Reader::open(target.source(), reader) == Status::ok);
  REQUIRE(requantize(reader, out).status == Status::overlap);
  target.scales[1] = 255;
  REQUIRE(Reader::open(target.source(), reader) == Status::nonfinite);
  target.scales[1] = 127;
  target.data[31] = 1;
  REQUIRE(Reader::open(target.source(), reader) == Status::malformed);
  Buffers partial({2, 3, Layout::row_major, {Format::e2m3}});
  REQUIRE(quantize(src, partial.destination()).status == Status::ok);
  partial.data[2] |= 0x04;
  REQUIRE(Reader::open(partial.source(), reader) == Status::malformed);
  Buffers nv({2, 3, Layout::row_major, {Format::e2m1, Scaling::nvfp4}});
  REQUIRE(quantize(src, nv.destination()).status == Status::ok);
  REQUIRE(nv.scales[0] == 0x30 && nv.scales[1] == 0x38);
  nv.scales[1] = 0;
  REQUIRE(Reader::open(nv.source(), reader) == Status::malformed);
  nv.scales[1] = 0xb8;
  REQUIRE(Reader::open(nv.source(), reader) == Status::malformed);
  Capacity cap;
  REQUIRE(storage_for({SIZE_MAX, 1, Layout::row_major, {Format::f32}}, cap) == Status::overflow);
  REQUIRE(storage_for({1, SIZE_MAX, Layout::row_major, {Format::e2m1, Scaling::mx}}, cap) == Status::overflow);
  REQUIRE(storage_for({1, 0, Layout::row_major, {}}, cap) == Status::invalid_shape);
  REQUIRE(storage_for({1, 2, Layout::row_major, {Format::i4, Scaling::uniform, 0}}, cap)
          == Status::invalid_argument);
  input[0] = std::numeric_limits<float>::max();
  Buffers extreme({2, 3, Layout::row_major, {Format::e4m3fn, Scaling::mx}});
  REQUIRE(quantize(src, extreme.destination()).status == Status::ok);
  input[0] = std::numeric_limits<float>::denorm_min();
  auto result = quantize(src, target.destination());
  REQUIRE(result.status == Status::ok && result.statistics.underflow != 0);
}

void check_delayed() {
  DelayedScale delayed;
  float buffer[3]{};
  float input[2]{896, -4};
  uint8_t bytes[2]{};
  Input encoded{};
  auto matrix = contiguous(view(input).read_only(), 1, 2);
  REQUIRE(delayed.observe(12) == Status::invalid_argument);
  REQUIRE(DelayedScale::create(view(buffer), {Format::f16}, 1, delayed) == Status::unsupported);
  REQUIRE(DelayedScale::create(view(buffer), {Format::e4m3fn, 2}, 1, delayed) == Status::ok);
  auto first = delayed.apply(matrix, Layout::row_major, view(bytes), encoded);
  REQUIRE(first.status == Status::ok && first.statistics.clipped == 1);
  REQUIRE(bytes[0] == 0x7e && delayed.scale() == 1);
  REQUIRE(encoded.shape.spec.tensor_scale == 1);
  REQUIRE(delayed.observe(INFINITY) == Status::invalid_argument);
  REQUIRE(delayed.observe(16) == Status::ok && delayed.scale() == 2);
  REQUIRE(delayed.apply(matrix, Layout::row_major, view(bytes), encoded).statistics.clipped == 0);
  REQUIRE(encoded.shape.spec.tensor_scale == 2);
  REQUIRE(delayed.observe(0) == Status::ok && delayed.scale() == 2);
  REQUIRE(delayed.observe(7) == Status::ok);
  REQUIRE(delayed.observe(20) == Status::ok && delayed.scale() == 0.0625f);
  REQUIRE(delayed.apply(contiguous(view(buffer).read_only(), 1, 2),
                        Layout::row_major, view(bytes), encoded).status == Status::overlap);
  REQUIRE(DelayedScale::create(view(buffer), {Format::e5m2, 1, 2, false}, 1, delayed) == Status::ok);
  REQUIRE(delayed.observe(1500) == Status::ok && delayed.scale() == 6000.0f / 57344);
}

void check_dispatch() {
  uint32_t flags[8]{};
  Buffer reports{reinterpret_cast<uintptr_t>(flags), sizeof(flags)};
  Dispatch dispatch{reports, 2, 4};
  uint32_t i = 0;
  REQUIRE(dispatch.collect(view(flags).read_only(), i) == Status::incomplete && i == 0);
  for (uint32_t worker = 0; worker < 8; ++worker) {
    dispatch.report(worker, Status::ok);
  }
  REQUIRE(dispatch.collect(view(flags).read_only(), i) == Status::ok && i == 8);
  flags[5] = 1;
  REQUIRE(dispatch.collect(view(flags).read_only(), i) == Status::malformed && i == 5);
  dispatch.report(5, Status::overlap);
  REQUIRE(dispatch.collect(view(flags).read_only(), i) == Status::overlap && i == 5);
  REQUIRE(dispatch.collect({flags, 7}, i) == Status::insufficient_storage);
  REQUIRE(dispatch.matches(2, 1, 1, 4, 1, 1));
  REQUIRE(!dispatch.matches(2, 1, 1, 4, 2, 1));
  Buffer slice;
  REQUIRE(reports.subrange(16, 16, slice) == Status::ok);
  REQUIRE(slice.bytes == 16 && slice.address == reports.address + 16);
  REQUIRE(reports.subrange(16, SIZE_MAX, slice) == Status::insufficient_storage);
  REQUIRE(Buffer{UINT64_MAX, 2}.check(1) == Status::overflow);
  REQUIRE(Dispatch{reports, 1, 0}.check() == Status::invalid_shape);
  REQUIRE(Dispatch{reports, UINT32_MAX, 2}.check() == Status::overflow);
  float values[9]{1, -2, 3, 4, 5, 6, 7, 8, 9};
  uint8_t data[48]{};
  uint8_t scales[3]{};
  Conversion job{dispatch,
                 {reinterpret_cast<uintptr_t>(values), sizeof(values)},
                 {reinterpret_cast<uintptr_t>(data), sizeof(data)},
                 {reinterpret_cast<uintptr_t>(scales), sizeof(scales)},
                 3, 3, 3, 1, Layout::row_major, Layout::column_major, Format::e2m1, Scaling::mx};
  REQUIRE(job.check() == Status::ok);
  REQUIRE(job.encode_lines(8) == Status::invalid_argument);
  for (size_t worker = 0; worker < 8; ++worker) {
    REQUIRE(job.encode_lines(worker) == Status::ok);
  }
  std::fill_n(values, 9, 0.0f);
  for (size_t worker = 0; worker < 8; ++worker) {
    REQUIRE(job.decode_lines(worker) == Status::ok);
  }
  REQUIRE(values[0] == 1 && values[8] == 8);
  job.scales = reports;
  REQUIRE(job.check() == Status::overlap);
  job.reserved = 1;
  REQUIRE(job.check() == Status::invalid_argument);
}

void check_af4s() {
  std::vector<float> data(4160 * 16);
  auto b = contiguous(span(data), 4160, 16);
  for (size_t i = 0; i < data.size(); ++i) {
    data[i] = (static_cast<int>(i % 63) - 31) / 3.0f;
  }
  Statistics stats;
  auto weights = WeightMatrix::from_float(b.read_only(), &stats);
  REQUIRE(stats.input_peak == 31.0f / 3);
  std::vector<af4s::Bytes> frames;
  for (auto&& encoded : weights.compress()) {
    frames.push_back(std::move(encoded.bytes));
  }
  REQUIRE(frames.size() == 3);
  auto matrix = WeightMatrix::from_frames(4160, 16, frames);
  Reader reader;
  REQUIRE(Reader::open(matrix.planes(), reader) == Status::ok);
  auto panel = matrix.stock_panel(32, 8, 64, 8);
  REQUIRE(panel.weights.size() == 256 && panel.metadata.size() == 64);
  for (size_t n = 0; n < 8; ++n) {
    for (size_t k = 0; k < 64; ++k) {
      uint8_t raw = (panel.weights[n * 32 + k / 2] >> (4 * (k & 1))) & 15;
      REQUIRE(reader.raw(32 + k, 8 + n) == raw);
    }
    for (size_t block = 0; block < 2; ++block) {
      REQUIRE(panel.metadata[block * 32 + n] == matrix.planes().scales[(8 + n) * 130 + block + 1]);
    }
  }
  REQUIRE(check::throws<std::invalid_argument>([&] { matrix.stock_panel(1, 0, 32, 8); }));
  REQUIRE(check::throws<std::invalid_argument>([&] { matrix.stock_panel(0, 0, 4160, 16); }));
  REQUIRE(check::throws<af4s::FormatError>([&] { WeightMatrix::from_frames(32, 16, frames); }));
  frames.back()[9] = 255;
  REQUIRE(check::throws<af4s::FormatError>([&] { WeightMatrix::from_frames(4160, 16, frames); }));
}

} // namespace

int main() {
  check_binary();
  check_views();
  check_planes();
  check_failures();
  check_delayed();
  check_dispatch();
  check_af4s();
  return check::done("quant");
}
