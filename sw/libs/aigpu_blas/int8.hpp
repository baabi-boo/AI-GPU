// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../aigpu_quant/formats.hpp"

namespace aigpu::blas {

using kernels::Layout;
using kernels::Matrix;
using kernels::Region;
using kernels::Span;
using kernels::Status;

/// A and B are logical M by K and K by N matrices independently laid out.
struct SignedProduct {
  Matrix<const int8_t> a;
  Matrix<const int8_t> b;

  size_t m() const {
    return a.rows;
  }

  size_t n() const {
    return b.cols;
  }

  size_t k() const {
    return a.cols;
  }

  Status check() const {
    Status status = a.check();
    if (status != Status::ok) {
      return status;
    }
    status = b.check();
    if (status != Status::ok) {
      return status;
    }
    if (k() != b.rows) {
      return Status::invalid_shape;
    }
    if (k() > INT32_MAX / 16384) {
      return Status::overflow;
    }
    return Status::ok;
  }

  bool overlaps(Region region) const {
    return a.region().overlaps(region) || b.region().overlaps(region);
  }

  template <typename T>
  Status check_output(Matrix<T> output) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    status = output.check();
    if (status != Status::ok) {
      return status;
    }
    if (output.rows != m() || output.cols != n()) {
      return Status::invalid_shape;
    }
    return overlaps(output.region()) ? Status::overlap : Status::ok;
  }
};

/// Optional broadcast scalar or per-channel buffer with a checked length.
template <typename T>
struct Channel {
  Span<const T> values;

  Status check(size_t count) const {
    if (values.size != 0 && values.size != 1 && values.size != count) {
      return Status::invalid_shape;
    }
    return values.check(values.size);
  }

  bool overlaps(Region destination) const {
    return destination.overlaps(values.region(values.size));
  }

  T get(size_t index, T absent) const {
    if (values.size == 0) {
      return absent;
    }
    return values[values.size == 1 ? 0 : index];
  }
};

enum class RangeMode : uint8_t { symmetric, asymmetric };

struct AffineParams {
  float scale;
  int8_t zero;
};

namespace detail {

inline int32_t nearest_even(float x) {
  int32_t lower = static_cast<int32_t>(x);
  float distance = kernels::magnitude(x - static_cast<float>(lower));
  if (distance > 0.5f || (distance == 0.5f && (lower & 1))) {
    lower += x < 0 ? -1 : 1;
  }
  return lower;
}

inline int32_t bounded_code(float x, int32_t lower) {
  if (x <= static_cast<float>(lower)) {
    return lower;
  }
  if (x >= 127.0f) {
    return 127;
  }
  return nearest_even(x);
}

inline Status affine_range(float low, float high, RangeMode mode, AffineParams& result) {
  if (low == 0 && high == 0) {
    result = {1.0f, 0};
    return Status::ok;
  }
  float scale;
  int32_t zero = 0;
  if (mode == RangeMode::symmetric) {
    scale = kernels::maximum(-low, high) / 127.0f;
  } else {
    // Divide first only for the range that cannot be summed in binary32.
    if (high > quant::encoding(quant::Format::f32).max_value + low) {
      scale = high / 255.0f - low / 255.0f;
    } else {
      scale = (high - low) / 255.0f;
    }
  }
  if (!kernels::finite(scale) || scale <= 0) {
    return Status::overflow;
  }
  if (mode == RangeMode::asymmetric) {
    zero = bounded_code(-128.0f - low / scale, -128);
  }
  result = {scale, static_cast<int8_t>(zero)};
  return Status::ok;
}

} // namespace detail

/// Fit zero-inclusive per-row ranges and quantize into a caller-selected layout.
/// Transpose both views to fit per-column weight scales.
inline Status quantize_rows(Matrix<const float> input, Matrix<int8_t> output, RangeMode mode,
                            Span<AffineParams> params) {
  if (mode != RangeMode::symmetric && mode != RangeMode::asymmetric) {
    return Status::invalid_argument;
  }
  Status status = input.check();
  if (status != Status::ok) {
    return status;
  }
  status = output.check();
  if (status != Status::ok) {
    return status;
  }
  if (output.rows != input.rows || output.cols != input.cols) {
    return Status::invalid_shape;
  }
  status = params.check(input.rows);
  if (status != Status::ok) {
    return status;
  }
  Region scales = params.region(input.rows);
  if (input.region().overlaps(output.region()) || input.region().overlaps(scales)
      || output.region().overlaps(scales)) {
    return Status::overlap;
  }
  for (unsigned pass = 0; pass < 2; ++pass) {
    for (size_t row = 0; row < input.rows; ++row) {
      float low = 0;
      float high = 0;
      for (size_t col = 0; col < input.cols; ++col) {
        float x = input(row, col);
        if (!kernels::finite(x)) {
          return Status::nonfinite;
        }
        low = kernels::minimum(x, low);
        high = kernels::maximum(x, high);
      }
      AffineParams affine;
      status = detail::affine_range(low, high, mode, affine);
      if (status != Status::ok) {
        return status;
      }
      if (pass == 1) {
        params[row] = affine;
        int32_t lower = mode == RangeMode::symmetric ? -127 : -128;
        for (size_t col = 0; col < input.cols; ++col) {
          float x = input(row, col) / affine.scale;
          // Round before adding the zero point so tie parity is independent of the offset.
          int32_t raw = detail::nearest_even(kernels::maximum(-256.0f, kernels::minimum(256.0f, x)));
          int32_t shifted = raw + affine.zero;
          output(row, col) = static_cast<int8_t>(kernels::maximum(lower, kernels::minimum(127, shifted)));
        }
      }
    }
  }
  return Status::ok;
}

/// Raw row/column sums permit zero-point correction after a signed dot product.
struct AxisSums {
  Span<int32_t> rows;
  Span<int32_t> columns;

  Status compute(SignedProduct product) const {
    Status status = product.check();
    if (status != Status::ok) {
      return status;
    }
    status = rows.check(product.m());
    if (status != Status::ok) {
      return status;
    }
    status = columns.check(product.n());
    if (status != Status::ok) {
      return status;
    }
    Region a = rows.region(product.m());
    Region b = columns.region(product.n());
    if (a.overlaps(b) || product.overlaps(a) || product.overlaps(b)) {
      return Status::overlap;
    }
    for (size_t i = 0; i < product.m(); ++i) {
      int32_t sum = 0;
      for (size_t p = 0; p < product.k(); ++p) {
        sum += product.a(i, p);
      }
      rows[i] = sum;
    }
    for (size_t j = 0; j < product.n(); ++j) {
      int32_t sum = 0;
      for (size_t p = 0; p < product.k(); ++p) {
        sum += product.b(p, j);
      }
      columns[j] = sum;
    }
    return Status::ok;
  }
};

struct Compensation {
  size_t depth = 0;
  Channel<AffineParams> lhs;
  Channel<AffineParams> rhs;
  Span<const int32_t> row_sums;
  Span<const int32_t> col_sums;

  Status check(size_t rows, size_t cols) const {
    if (depth > INT32_MAX / 16384) {
      return Status::overflow;
    }
    Status status = check_axis(lhs, rows);
    if (status != Status::ok) {
      return status;
    }
    status = check_axis(rhs, cols);
    if (status != Status::ok) {
      return status;
    }
    status = check_sums(row_sums, rows, nonzero(rhs));
    if (status != Status::ok) {
      return status;
    }
    return check_sums(col_sums, cols, nonzero(lhs));
  }

  bool overlaps(Region destination, size_t rows, size_t cols) const {
    return lhs.overlaps(destination) || rhs.overlaps(destination)
        || (!row_sums.empty() && row_sums.region(rows).overlaps(destination))
        || (!col_sums.empty() && col_sums.region(cols).overlaps(destination));
  }

  int64_t corrected(int32_t raw, size_t row, size_t col) const {
    int64_t za = lhs.get(row, {1, 0}).zero;
    int64_t zb = rhs.get(col, {1, 0}).zero;
    int64_t value = raw;
    if (zb != 0) {
      value -= zb * row_sums[row];
    }
    if (za != 0) {
      value -= za * col_sums[col];
    }
    return value + za * zb * static_cast<int64_t>(depth);
  }

  float scale(size_t row, size_t col) const {
    return lhs.get(row, {1, 0}).scale * rhs.get(col, {1, 0}).scale;
  }

private:
  static Status check_axis(Channel<AffineParams> channel, size_t width) {
    Status status = channel.check(width);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < channel.values.size; ++i) {
      float scale = channel.values[i].scale;
      if (!kernels::finite(scale) || scale <= 0) {
        return Status::invalid_argument;
      }
    }
    return Status::ok;
  }

  static bool nonzero(Channel<AffineParams> channel) {
    for (size_t i = 0; i < channel.values.size; ++i) {
      if (channel.values[i].zero != 0) {
        return true;
      }
    }
    return false;
  }

  Status check_sums(Span<const int32_t> sums, size_t length, bool needed) const {
    if (needed && depth == 0) {
      return Status::invalid_shape;
    }
    if (!needed && sums.empty()) {
      return Status::ok;
    }
    Status status = sums.check(length);
    if (status != Status::ok) {
      return status;
    }
    int32_t k = static_cast<int32_t>(depth);
    for (size_t i = 0; i < length; ++i) {
      if (sums[i] < -128 * k || sums[i] > 127 * k) {
        return Status::malformed;
      }
    }
    return Status::ok;
  }
};

enum class Rounding : uint8_t { nearest_even, floor, toward_zero };

struct FixedScale {
  int32_t multiplier = 1;
  uint8_t shift = 0;
  int8_t zero = 0;

  Status check() const {
    if (shift > 62 || multiplier < 0) {
      return Status::invalid_argument;
    }
    return Status::ok;
  }

  int64_t apply(int32_t input, Rounding rounding) const {
    int64_t product = static_cast<int64_t>(input) * multiplier;
    uint64_t absolute = static_cast<uint64_t>(product < 0 ? -product : product);
    uint64_t quotient = absolute >> shift;
    uint64_t denominator = uint64_t{1} << shift;
    uint64_t remainder = absolute & (denominator - 1);
    if (rounding == Rounding::floor) {
      quotient += product < 0 && remainder != 0;
    } else if (rounding == Rounding::nearest_even) {
      quotient += 2 * remainder > denominator
               || (2 * remainder == denominator && (quotient & 1));
    }
    int64_t signed_result = static_cast<int64_t>(quotient);
    return (product < 0 ? -signed_result : signed_result) + zero;
  }
};

namespace detail {

template <typename T, typename Operation>
inline Status transform(Matrix<const int32_t> accum, Matrix<T> destination,
                        const Compensation& compensation, const Operation& op) {
  Status status = accum.check();
  if (status != Status::ok) {
    return status;
  }
  status = destination.check();
  if (status != Status::ok) {
    return status;
  }
  if (destination.rows != accum.rows || destination.cols != accum.cols) {
    return Status::invalid_shape;
  }
  status = compensation.check(accum.rows, accum.cols);
  if (status != Status::ok) {
    return status;
  }
  Region out = destination.region();
  if (accum.region().overlaps(out) || compensation.overlaps(out, accum.rows, accum.cols)) {
    return Status::overlap;
  }
  status = op.check(accum.rows, accum.cols, out);
  if (status != Status::ok) {
    return status;
  }
  for (unsigned pass = 0; pass < 2; ++pass) {
    for (size_t row = 0; row < accum.rows; ++row) {
      for (size_t col = 0; col < accum.cols; ++col) {
        int64_t centered = compensation.corrected(accum(row, col), row, col);
        T value;
        status = op.convert(centered, row, col, compensation, value);
        if (status != Status::ok) {
          return status;
        }
        if (pass == 1) {
          destination(row, col) = value;
        }
      }
    }
  }
  return Status::ok;
}

} // namespace detail

struct IntegerBias {
  Channel<int32_t> row_bias;
  Channel<int32_t> col_bias;

  Status check(size_t rows, size_t cols, Region out) const {
    Status status = row_bias.check(rows);
    if (status != Status::ok) {
      return status;
    }
    status = col_bias.check(cols);
    if (status != Status::ok) {
      return status;
    }
    return row_bias.overlaps(out) || col_bias.overlaps(out) ? Status::overlap : Status::ok;
  }

  Status convert(int64_t centered, size_t row, size_t col, const Compensation&, int32_t& result) const {
    int64_t value = centered + row_bias.get(row, 0) + col_bias.get(col, 0);
    if (value > INT32_MAX || value < INT32_MIN) {
      return Status::overflow;
    }
    result = static_cast<int32_t>(value);
    return Status::ok;
  }

  Status apply(Matrix<const int32_t> accum, Matrix<int32_t> destination,
               const Compensation& compensation = {}) const {
    return detail::transform(accum, destination, compensation, *this);
  }
};

struct Requantize {
  IntegerBias bias;
  Channel<FixedScale> scales;
  Rounding rounding = Rounding::nearest_even;
  int8_t low = INT8_MIN;
  int8_t high = INT8_MAX;

  Status check(size_t rows, size_t cols, Region out) const {
    if (low > high || (rounding != Rounding::nearest_even && rounding != Rounding::floor
                       && rounding != Rounding::toward_zero)) {
      return Status::invalid_argument;
    }
    Status status = bias.check(rows, cols, out);
    if (status != Status::ok) {
      return status;
    }
    status = scales.check(cols);
    if (status != Status::ok) {
      return status;
    }
    if (scales.overlaps(out)) {
      return Status::overlap;
    }
    for (size_t i = 0; i < scales.values.size; ++i) {
      status = scales.values[i].check();
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status convert(int64_t centered, size_t row, size_t col, const Compensation& comp,
                 int8_t& result) const {
    int32_t biased;
    Status status = bias.convert(centered, row, col, comp, biased);
    if (status != Status::ok) {
      return status;
    }
    int64_t shifted = scales.get(col, {}).apply(biased, rounding);
    result = static_cast<int8_t>(kernels::maximum<int64_t>(low, kernels::minimum<int64_t>(high, shifted)));
    return Status::ok;
  }

  Status apply(Matrix<const int32_t> accum, Matrix<int8_t> destination,
               const Compensation& compensation = {}) const {
    return detail::transform(accum, destination, compensation, *this);
  }
};

struct Dequantize {
  Channel<float> bias;
  bool relu = false;

  Status check(size_t, size_t cols, Region out) const {
    Status status = bias.check(cols);
    if (status != Status::ok) {
      return status;
    }
    return bias.overlaps(out) ? Status::overlap : Status::ok;
  }

  Status convert(int64_t centered, size_t row, size_t col, const Compensation& comp,
                 float& result) const {
    float scale = comp.scale(row, col);
    if (!kernels::finite(scale) || scale <= 0) {
      return Status::overflow;
    }
    float offset = bias.get(col, 0);
    if (!kernels::finite(offset)) {
      return Status::nonfinite;
    }
    float value = static_cast<float>(centered) * scale + offset;
    if (!kernels::finite(value)) {
      return Status::overflow;
    }
    result = relu && value < 0 ? 0 : value;
    return Status::ok;
  }

  Status apply(Matrix<const int32_t> accum, Matrix<float> destination,
               const Compensation& compensation = {}) const {
    return detail::transform(accum, destination, compensation, *this);
  }
};

} // namespace aigpu::blas
