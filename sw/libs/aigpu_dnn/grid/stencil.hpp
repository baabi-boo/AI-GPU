// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "mapping.hpp"

namespace aigpu::dnn::grid::detail {

struct Tap {
  int64_t index;
  double value;
  double slope;
};

/// The continuous coordinate is measured in input pixels. Reflection
/// about outer edges repeats the extreme samples. Reflection about
/// pixel centers excludes the extremes on the returning branch.
class Axis {
public:
  Axis(uint32_t length, uint32_t boundary, bool aligned)
      : length_(length), boundary_(boundary), aligned_(aligned) {}

  bool valid() const {
    return length_ > 0 && boundary_ <= AIGPU_SPATIAL_CIRCULAR;
  }

  uint32_t length() const {
    return length_;
  }

  /// Fold first for linear and nearest. Cubic extension instead maps
  /// the four discrete taps, preserving their unconstrained slopes.
  void position(uint32_t mode, double& x, double& slope) const {
    slope = 1;
    double last = length_ - 1;
    if (boundary_ == AIGPU_SPATIAL_CIRCULAR) {
      if (x < 0 || x >= length_) {
        x = mode == AIGPU_GRID_NEAREST ? residue(x, length_) : fmod(x, double(length_));
      }
      return;
    }
    if (boundary_ == AIGPU_SPATIAL_REFLECT) {
      if (length_ == 1) {
        x = 0;
        slope = 0;
        return;
      }
      double width = length_ - uint32_t(aligned_);
      double period = 2 * width;
      if (mode == AIGPU_GRID_CUBIC) {
        x = fmod(x, period);
        return;
      }
      // A positive shift or positive-only remainder can erase a
      // small signed offset around the first sample. Fold the signed
      // remainder at the two boundaries without moving the origin.
      double shift = aligned_ ? 0 : .5;
      x = fmod(x, period);
      if (x < -shift) {
        x = -2 * shift - x;
        slope = -slope;
      }
      if (x > width - shift) {
        x = period - 2 * shift - x;
        slope = -slope;
      }
    }
    if (mode != AIGPU_GRID_CUBIC && boundary_ != AIGPU_SPATIAL_ZERO) {
      if (x <= 0) {
        x = 0;
        slope = 0;
      } else if (x >= last) {
        x = last;
        slope = 0;
      }
      return;
    }
    // Zero and replicated padding have constant tails. Bound large
    // finite coordinates before converting a floor to an integer.
    if (x < -3 || x > last + 3) {
      x = x < 0 ? -3 : last + 3;
      slope = 0;
    }
  }

  int64_t address(int64_t site) const {
    if (site >= 0 && site < length_) {
      return site;
    }
    switch (boundary_) {
    case AIGPU_SPATIAL_EDGE:
      return site < 0 ? 0 : length_ - 1;
    case AIGPU_SPATIAL_REFLECT: {
      if (length_ == 1) {
        return 0;
      }
      int64_t period = 2 * (int64_t(length_) - aligned_);
      int64_t position = site % period;
      if (position < 0) {
        position += period;
      }
      return position < length_ ? position : period - position - int64_t(!aligned_);
    }
    case AIGPU_SPATIAL_CIRCULAR: {
      int64_t position = site % length_;
      return position < 0 ? position + length_ : position;
    }
    default:
      return -1;
    }
  }

private:
  uint32_t length_;
  uint32_t boundary_;
  bool aligned_;

  static double residue(double x, double period) {
    double v = fmod(x, period);
    return v < 0 ? v + period : v;
  }
};

/// Each source axis needs at most four distinct sites. The sentinel
/// -1 selects a constant supplied by the channel. Merging repeats is
/// essential near padded boundaries and for singleton dimensions.
class Stencil {
public:
  static size_t support(uint32_t mode) {
    switch (mode) {
    case AIGPU_GRID_NEAREST:
      return 1;
    case AIGPU_GRID_LINEAR:
      return 2;
    case AIGPU_GRID_CUBIC:
      return 4;
    default:
      return 0;
    }
  }

  static size_t width(uint32_t mode) {
    return 1 + 3 * support(mode);
  }

  size_t size() const {
    return count_;
  }

  const Tap& operator[](size_t i) const {
    return taps_[i];
  }

  static Status make(const Axis& axis, uint32_t mode, double coordinate, Stencil& output) {
    if (!axis.valid() || !support(mode)) {
      return Status::invalid_argument;
    }
    if (!__builtin_isfinite(coordinate)) {
      return Status::nonfinite;
    }
    double slope;
    axis.position(mode, coordinate, slope);
    int64_t left = static_cast<int64_t>(coordinate);
    if (double(left) > coordinate) {
      --left;
    }
    Stencil result;
    if (mode == AIGPU_GRID_NEAREST) {
      double half = double(left) + .5;
      bool upper = coordinate > half || (coordinate == half && left % 2 != 0);
      result.add(axis.address(left + upper), 1, 0);
    } else if (mode == AIGPU_GRID_LINEAR) {
      result.add(axis.address(left), double(left + 1) - coordinate, -slope);
      result.add(axis.address(left + 1), coordinate - double(left), slope);
    } else {
      result.cubic(axis, left, coordinate, slope);
    }
    result.balance();
    output = result;
    return Status::ok;
  }

  Status save(Span<double> buffer, size_t index, uint32_t mode) const {
    size_t stride = width(mode);
    if (!count_ || count_ > support(mode)) {
      return Status::wrong_order;
    }
    if (!buffer.data || index >= buffer.size / stride) {
      return Status::insufficient_storage;
    }
    auto* row = buffer.data + index * stride;
    row[0] = static_cast<double>(count_);
    for (size_t i = 0; i < count_; ++i) {
      row[3*i+1] = static_cast<double>(taps_[i].index);
      row[3*i+2] = taps_[i].value;
      row[3*i+3] = taps_[i].slope;
    }
    return Status::ok;
  }

  static Status load(Span<double> buffer, size_t index, uint32_t mode, uint32_t length, Stencil& output) {
    size_t stride = width(mode);
    if (!buffer.data || index >= buffer.size / stride) {
      return Status::insufficient_storage;
    }
    const auto* row = buffer.data + index * stride;
    if (!(row[0] >= 1 && row[0] <= support(mode)) || size_t(row[0]) != row[0]) {
      return Status::malformed;
    }
    Stencil result;
    result.count_ = static_cast<size_t>(row[0]);
    for (size_t i = 0; i < result.count_; ++i) {
      double position = row[3*i+1];
      double value = row[3*i+2];
      double slope = row[3*i+3];
      if (!(position >= -1 && position < length) || int64_t(position) != position
          || !__builtin_isfinite(value) || !__builtin_isfinite(slope)) {
        return Status::malformed;
      }
      result.taps_[i] = {int64_t(position), value, slope};
    }
    output = result;
    return Status::ok;
  }

private:
  size_t count_ = 0;
  Tap taps_[4]{};

  void add(int64_t index, double value, double slope) {
    for (size_t i = 0; i < count_; ++i) {
      if (taps_[i].index == index) {
        taps_[i].value += value;
        taps_[i].slope += slope;
        return;
      }
    }
    taps_[count_++] = {index, value, slope};
  }

  /// Evaluate the four Keys basis functions and their derivatives
  /// from both endpoint distances. With x close to zero, computing
  /// |x-1| first can round a small but meaningful lobe to zero.
  void cubic(const Axis& axis, int64_t left, double coordinate, double slope) {
    constexpr double a = -.75;
    double t = coordinate - double(left);
    double u = double(left + 1) - coordinate;
    add(axis.address(left - 1), a * t * u * u, a * u * (1 - 3*t) * slope);
    add(axis.address(left), u * fma(-(a+2), t*t, 1+t),
        t * fma(3*(a+2), t, -2*(a+3)) * slope);
    add(axis.address(left + 1), t * fma(-(a+2), u*u, 1+u),
        -u * fma(3*(a+2), u, -2*(a+3)) * slope);
    add(axis.address(left + 2), a * u * t * t, a * t * (2 - 3*t) * slope);
  }

  /// Kernels reproduce constants. Accumulate a complement for the
  /// largest coefficient to keep small lobes and slopes intact.
  void balance() {
    size_t anchor = 0;
    for (size_t i = 1; i < count_; ++i) {
      if (__builtin_fabs(taps_[i].value) > __builtin_fabs(taps_[anchor].value)) {
        anchor = i;
      }
    }
    Total value{1};
    Total slope;
    for (size_t i = 0; i < count_; ++i) {
      if (i != anchor) {
        value.add(-taps_[i].value);
        slope.add(-taps_[i].slope);
      }
    }
    taps_[anchor].value = value.value();
    taps_[anchor].slope = slope.value();
  }
};

} // namespace aigpu::dnn::grid::detail
