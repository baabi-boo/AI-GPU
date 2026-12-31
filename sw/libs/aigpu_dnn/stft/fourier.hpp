// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../summary.hpp"

namespace aigpu::dnn::spectral {

/// Size of the radix-two transform and the optional convolution.
struct Transform {
  static constexpr size_t limit = 1u << 20;
  size_t length = 0;
  size_t extent = 0;

  static Status describe(size_t length, Transform& out) {
    if (!length || length > limit) {
      return Status::invalid_shape;
    }
    size_t extent = length;
    if (length & (length - 1)) {
      extent = 1;
      while (extent < 2*length-1) {
        extent *= 2;
      }
    }
    out = {length, extent};
    return Status::ok;
  }

  bool convolution() const {
    return length != extent;
  }

  size_t roots() const {
    return extent / 2;
  }

  size_t chirps() const {
    return convolution() ? length : 0;
  }

  size_t kernel() const {
    return convolution() ? extent : 0;
  }
};

namespace detail {

struct Complex {
  double real = 0;
  double imag = 0;

  Complex conjugate() const {
    return {real, -imag};
  }

  Complex scale(double coefficient) const {
    return {real * coefficient, imag * coefficient};
  }

  Complex plus(Complex other) const {
    return {real + other.real, imag + other.imag};
  }

  Complex minus(Complex other) const {
    return {real - other.real, imag - other.imag};
  }

  Complex times(Complex other) const {
    return {fma(-imag, other.imag, real * other.real),
            fma(imag, other.real, real * other.imag)};
  }

  Complex orient(bool inverse) const {
    return inverse ? conjugate() : *this;
  }
};

/// exp(-2 pi i numerator/denominator). Reduce integer turns before
/// conversion. Exact quarter turns avoid injecting imaginary leakage
/// from the real DC and Nyquist frequencies.
inline Complex root(uint64_t numerator, size_t denominator) {
  constexpr double half_pi = 1.57079632679489661923;
  uint64_t turns = 4 * (numerator % denominator);
  uint64_t quadrant = (turns + denominator/2) / denominator;
  int64_t offset = int64_t(turns) - int64_t(quadrant * denominator);
  double angle = half_pi * offset / denominator;
  double x = cos(angle);
  double y = sin(angle);
  switch (quadrant % 4) {
  case 0:
    return {x, -y};
  case 1:
    return {-y, -x};
  case 2:
    return {-x, y};
  default:
    return {y, x};
  }
}

/// Interleaved words keep scratch compatible with the batch arena
/// without constructing complex objects in caller-owned double buffers.
struct Vector {
  double* data = nullptr;

  Complex get(size_t index) const {
    return {data[2*index], data[2*index+1]};
  }

  void set(size_t index, Complex z) const {
    data[2*index] = z.real;
    data[2*index+1] = z.imag;
  }

  void clear(size_t begin, size_t end) const {
    for (size_t i = begin; i < end; ++i) {
      set(i, {});
    }
  }
};

/// All calls receive workspace slices sized by a checked Transform.
/// The tables become read-only after prepare(). Separate vectors then
/// run concurrently without communicating or allocating memory.
struct Fourier {
  Transform shape;
  Vector roots;
  Vector chirp;
  Vector kernel;

  void prepare() const {
    for (size_t i = 0; i < shape.roots(); ++i) {
      roots.set(i, root(i, shape.extent));
    }
    if (!shape.convolution()) {
      return;
    }
    // Bluestein's identity uses k*n=(k*k+n*n-(n-k)^2)/2.
    // The wrapped negative lags occupy the far end of the padded
    // convolution. Their support is disjoint from the positive lags.
    kernel.clear(0, shape.extent);
    for (size_t n = 0; n < shape.length; ++n) {
      Complex z = root(uint64_t(n) * n, 2 * shape.length);
      chirp.set(n, z);
      kernel.set(n, z.conjugate());
      if (n) {
        kernel.set(shape.extent - n, z.conjugate());
      }
    }
    radix(kernel, false);
  }

  /// Both signs are unnormalized. A caller may request unitary
  /// transforms or the algebraic transpose without a second rescale.
  void apply(Vector values, bool inverse) const {
    if (!shape.convolution()) {
      radix(values, inverse);
      return;
    }
    for (size_t i = 0; i < shape.length; ++i) {
      values.set(i, values.get(i).orient(inverse).times(chirp.get(i)));
    }
    values.clear(shape.length, shape.extent);
    radix(values, false);
    for (size_t i = 0; i < shape.extent; ++i) {
      values.set(i, values.get(i).times(kernel.get(i)));
    }
    radix(values, true);
    const double normalization = 1. / shape.extent;
    for (size_t i = 0; i < shape.length; ++i) {
      Complex z = values.get(i).times(chirp.get(i)).scale(normalization);
      values.set(i, z.orient(inverse));
    }
  }

private:
  void radix(Vector data, bool inverse) const {
    size_t n = shape.extent;
    size_t reversed = 0;
    for (size_t i = 1; i < n; ++i) {
      // Carry through the reversed address from most significant
      // bit to least. Each swap is performed exactly once.
      size_t bit = n / 2;
      while (reversed & bit) {
        reversed ^= bit;
        bit >>= 1;
      }
      reversed ^= bit;
      if (i < reversed) {
        Complex z = data.get(i);
        data.set(i, data.get(reversed));
        data.set(reversed, z);
      }
    }
    for (size_t half = 1; half < n; half *= 2) {
      size_t stride = n / (2*half);
      for (size_t first = 0; first < n; first += 2*half) {
        for (size_t offset = 0; offset < half; ++offset) {
          Complex twiddle = roots.get(offset * stride).orient(inverse);
          size_t at = first + offset;
          Complex even = data.get(at);
          Complex odd = data.get(at + half).times(twiddle);
          data.set(at, even.plus(odd));
          data.set(at + half, even.minus(odd));
        }
      }
    }
  }
};

} // namespace detail
} // namespace aigpu::dnn::spectral
