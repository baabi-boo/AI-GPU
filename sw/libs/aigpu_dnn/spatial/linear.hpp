// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../grid/stencil.hpp"

namespace aigpu::dnn::spatial {

using kernels::Span;

/// Store the two distances separately. A displacement smaller than
/// half an ulp of the origin still contributes to the adjacent pixel.
class LinearPair {
public:
  static constexpr size_t cells = 4;

  static Status shift(int64_t origin, double displacement, uint32_t length,
                      uint32_t boundary, LinearPair& result) {
    grid::detail::Axis axis(length, boundary, true);
    if (!axis.valid()) {
      return Status::invalid_argument;
    }
    constexpr int64_t bound = INT64_C(1) << 34;
    if (origin < -bound || origin > bound) {
      return Status::overflow;
    }
    if (!__builtin_isfinite(displacement)) {
      return Status::nonfinite;
    }
    if (boundary == AIGPU_SPATIAL_CIRCULAR) {
      displacement = fmod(displacement, double(length));
    } else if (boundary == AIGPU_SPATIAL_REFLECT) {
      double period = length == 1 ? 1 : 2 * double(length - 1);
      displacement = fmod(displacement, period);
    } else if (__builtin_fabs(displacement) >= 0x1p36) {
      // Beyond any legal origin plus image extent, both neighbors
      // have the same address. Clamp before converting to an integer.
      displacement = displacement < 0 ? -0x1p36 : 0x1p36;
    }
    int64_t whole = static_cast<int64_t>(displacement);
    double fraction = displacement - double(whole);
    int64_t left = origin + whole - (fraction < 0);
    LinearPair pair;
    pair.length_ = length;
    pair.sites_[0] = axis.address(left);
    pair.sites_[1] = axis.address(left + 1);
    if (pair.sites_[0] == pair.sites_[1]) {
      pair.weights_[0] = 1;
      pair.weights_[1] = 0;
    } else {
      pair.weights_[0] = fraction < 0 ? -fraction : 1 - fraction;
      pair.weights_[1] = fraction < 0 ? 1 + fraction : fraction;
    }
    result = pair;
    return Status::ok;
  }

  uint32_t length() const {
    return length_;
  }

  int64_t site(bool upper) const {
    return sites_[upper];
  }

  double weight(bool upper) const {
    return weights_[upper];
  }

  Status save(Span<double> table, size_t index) const {
    if (!length_) {
      return Status::wrong_order;
    }
    if (!table.data || index >= table.size / cells) {
      return Status::insufficient_storage;
    }
    for (size_t i = 0; i < 2; ++i) {
      table[cells * index + i] = double(sites_[i]);
      table[cells * index + i + 2] = weights_[i];
    }
    return Status::ok;
  }

  static Status load(Span<double> table, size_t index, uint32_t length, LinearPair& result) {
    if (!table.data || index >= table.size / cells) {
      return Status::insufficient_storage;
    }
    LinearPair pair;
    pair.length_ = length;
    for (size_t i = 0; i < 2; ++i) {
      double site = table[cells * index + i];
      double weight = table[cells * index + i + 2];
      if (!length || !(site >= -1 && site < length) || int64_t(site) != site
          || !(weight >= 0 && weight <= 1)) {
        return Status::malformed;
      }
      pair.sites_[i] = int64_t(site);
      pair.weights_[i] = weight;
    }
    if (pair.weights_[0] + pair.weights_[1] != 1) {
      return Status::malformed;
    }
    result = pair;
    return Status::ok;
  }

private:
  uint32_t length_ = 0;
  int64_t sites_[2]{};
  double weights_[2]{};
};

/// One compensated scatter buffer per image plane. A single task
/// owns all writes to a given plane, including reflected duplicates.
class Accumulator {
public:
  Status clear(Span<double> storage, size_t plane, size_t sites) {
    high_ = nullptr;
    low_ = nullptr;
    size_ = 0;
    if (!storage.data || !sites || plane >= storage.size / 2 / sites) {
      return Status::insufficient_storage;
    }
    size_ = sites;
    high_ = storage.data + 2 * plane * sites;
    low_ = high_ + sites;
    for (size_t site = 0; site < sites; ++site) {
      high_[site] = 0;
      low_[site] = 0;
    }
    return Status::ok;
  }

  size_t size() const {
    return size_;
  }

  Status add(size_t site, double coefficient, double upstream) {
    if (site >= size_) {
      return Status::insufficient_storage;
    }
    Total value{high_[site], low_[site]};
    ffn::multiply(value, coefficient, upstream);
    if (!value.valid()) {
      return Status::overflow;
    }
    high_[site] = value.high;
    low_[site] = value.low;
    return Status::ok;
  }

  Status read(size_t site, double& result) const {
    if (site >= size_) {
      return Status::insufficient_storage;
    }
    result = high_[site] + low_[site];
    return Status::ok;
  }

private:
  double* high_ = nullptr;
  double* low_ = nullptr;
  size_t size_ = 0;
};

struct Interpolation {
  double sample = 0;
  double slope[dimensions]{};
};

/// Compile a tensor product of linear pairs for repeated channel
/// reads. A missing corner denotes a zero and is skipped by scatter.
class Linear {
public:
  static constexpr size_t missing = SIZE_MAX;

  Status compose(const LinearPair (&pairs)[dimensions], size_t rank) {
    rank_ = 0;
    size_ = 0;
    if (!rank || rank > dimensions) {
      return Status::invalid_shape;
    }
    size_t sites = 1;
    for (size_t d = 0; d < rank; ++d) {
      if (!pairs[d].length()) {
        return Status::wrong_order;
      }
      if (!kernels::checked_mul(sites, pairs[d].length(), sites)) {
        return Status::overflow;
      }
      pairs_[d] = pairs[d];
    }
    rank_ = rank;
    size_ = sites;
    for (size_t c = 0; c < corners(); ++c) {
      size_t site = 0;
      double weight = 1;
      for (size_t d = 0; d < rank; ++d) {
        bool upper = side(c, d);
        int64_t position = pairs_[d].site(upper);
        if (position < 0) {
          site = missing;
        } else if (site != missing) {
          site = site * pairs_[d].length() + size_t(position);
        }
        weight *= pairs_[d].weight(upper);
      }
      sites_[c] = site;
      weights_[c] = weight;
    }
    return Status::ok;
  }

  Status gather(Span<const float> values, Tensor tensor, size_t batch, size_t channel,
                bool slopes, Interpolation& result) const {
    if (!rank_ || size_ != tensor.spatial || channel >= tensor.channels) {
      return Status::invalid_shape;
    }
    if (!values.data || batch >= values.size / tensor.channels / size_) {
      return Status::insufficient_storage;
    }
    double x[capacity];
    double low = 0;
    double high = 0;
    bool first = true;
    Total sum;
    for (size_t c = 0; c < corners(); ++c) {
      x[c] = sites_[c] == missing ? 0 : values[tensor.offset(batch, channel, sites_[c])];
      if (!__builtin_isfinite(x[c])) {
        return Status::nonfinite;
      }
      if (weights_[c]) {
        if (first || x[c] < low) {
          low = x[c];
        }
        if (first || x[c] > high) {
          high = x[c];
        }
        first = false;
        ffn::multiply(sum, x[c], weights_[c]);
      }
    }
    if (!sum.valid()) {
      return Status::nonfinite;
    }
    Interpolation sample;
    // The multilinear interpolant lies within the convex hull.
    // Enforce this even when rounded products of the one-dimensional
    // weights do not sum to exactly one. In particular a constant
    // image must not acquire a spurious maximum at a later sample.
    double value = sum.value();
    sample.sample = value < low ? low : (value > high ? high : value);
    if (slopes) {
      for (size_t d = 0; d < rank_; ++d) {
        sample.slope[d] = derivative(x, d);
      }
    }
    result = sample;
    return Status::ok;
  }

  Status scatter(Accumulator& output, double upstream) const {
    if (!rank_ || size_ != output.size()) {
      return Status::invalid_shape;
    }
    for (size_t c = 0; c < corners(); ++c) {
      if (sites_[c] != missing && weights_[c]) {
        Status status = output.add(sites_[c], weights_[c], upstream);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  static constexpr size_t capacity = 1U << dimensions;
  LinearPair pairs_[dimensions];
  size_t sites_[capacity]{};
  double weights_[capacity]{};
  size_t rank_ = 0;
  size_t size_ = 0;

  size_t corners() const {
    return 1U << rank_;
  }

  static bool side(size_t corner, size_t d) {
    return (corner & (1U << d)) != 0;
  }

  /// Opposite faces differ only along d. Apply the common weight
  /// to the difference, so constant lines have exactly zero slope.
  double derivative(const double (&x)[capacity], size_t d) const {
    Total sum;
    for (size_t c = 0; c < corners(); ++c) {
      if (side(c, d)) {
        continue;
      }
      double weight = 1;
      for (size_t axis = 0; axis < rank_; ++axis) {
        if (axis != d) {
          weight *= pairs_[axis].weight(side(c, axis));
        }
      }
      size_t next = c | (1U << d);
      ffn::multiply(sum, x[next] - x[c], weight);
    }
    return sum.value();
  }
};

} // namespace aigpu::dnn::spatial
