// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::mel::detail {

/// Only relative spacing on the perceptual scale matters. In the
/// HTK case the constant change of logarithm base cancels out.
class Scale {
public:
  explicit Scale(const Config& c)
      : kind_(c.mode), low_(c.low), high_(c.high), intervals_(size_t(c.bands)+1),
        first_(encode(low_)), last_(encode(high_)) {}

  double frequency(size_t vertex) const {
    if (!vertex) {
      return low_;
    }
    if (vertex == intervals_) {
      return high_;
    }
    // Interpolate from the closer endpoint to avoid losing narrow
    // intervals at the high-frequency end of a large filter bank.
    double step = (last_ - first_) / intervals_;
    double scale = vertex <= intervals_/2 ? fma(step, vertex, first_)
                                         : fma(-step, intervals_ - vertex, last_);
    return decode(scale);
  }

private:
  uint32_t kind_;
  double low_;
  double high_;
  size_t intervals_;
  double first_;
  double last_;

  static double log_step() {
    return log(6.4) / 27.;
  }

  double encode(double hz) const {
    if (kind_ == AIGPU_MEL_HTK) {
      return log1p(hz / 700.);
    }
    if (kind_ == AIGPU_MEL_SLANEY) {
      return hz < 1000 ? .015 * hz : 15 + log(hz / 1000.) / log_step();
    }
    return hz;
  }

  double decode(double x) const {
    if (kind_ == AIGPU_MEL_HTK) {
      return 700. * expm1(x);
    }
    if (kind_ == AIGPU_MEL_SLANEY) {
      return x < 15 ? x / .015 : 1000. * exp((x-15) * log_step());
    }
    return x;
  }
};

/// Every frequency has at most two nonzero triangular weights.
/// Store one interval number and the two weights per FFT bin. This
/// avoids a dense bands-by-bins pass for both kinds of transpose.
struct Segment {
  size_t interval = 0;
  double left = 0;
  double right = 0;

  void store(double* record) const {
    record[0] = interval;
    record[1] = left;
    record[2] = right;
  }

  static Status load(const double* record, size_t bands, Segment& result) {
    double index = record[0];
    if (!(index >= 0 && index <= bands && index <= UINT32_MAX)
        || static_cast<size_t>(index) != index || !__builtin_isfinite(record[1])
        || !__builtin_isfinite(record[2]) || record[1] < 0 || record[2] < 0
        || (!index && record[1]) || (index == bands && record[2])) {
      return Status::malformed;
    }
    result = {static_cast<size_t>(index), record[1], record[2]};
    return Status::ok;
  }

  double weight(size_t band) const {
    if (band == interval) {
      return right;
    }
    return band+1 == interval ? left : 0;
  }

  template <typename Callback>
  void each(Callback use) const {
    if (left) {
      use(interval-1, left);
    }
    if (right) {
      use(interval, right);
    }
  }
};

class Triangles {
public:
  explicit Triangles(const Model& model)
      : c_(model.config), scale_(c_), area_(model.has(AIGPU_MEL_AREA)) {}

  Triangles(const Model&&) = delete;

  Status build(double* records, size_t bins) const {
    size_t segment = 0;
    double a = scale_.frequency(0);
    double b = scale_.frequency(1);
    size_t covered = 0;
    bool require = c_.flags & AIGPU_MEL_REQUIRE_NONEMPTY;
    for (size_t k = 0; k < bins; ++k) {
      double hz = double(c_.sample_rate) * k / c_.fft;
      Segment value;
      if (hz >= c_.low && hz <= c_.high) {
        while (segment < c_.bands && hz > b) {
          a = b;
          b = scale_.frequency(++segment + 1);
        }
        if (!(b > a)) {
          return Status::invalid_shape;
        }
        value.interval = segment;
        if (segment) {
          value.left = (b-hz) / (b-a);
          if (area_) {
            value.left *= 2 / (b-scale_.frequency(segment-1));
          }
        }
        if (segment < c_.bands) {
          value.right = (hz-a) / (b-a);
          if (area_) {
            value.right *= 2 / (scale_.frequency(segment+2)-a);
          }
        }
        if (!__builtin_isfinite(value.left) || !__builtin_isfinite(value.right)
            || value.left < 0 || value.right < 0) {
          return Status::invalid_shape;
        }
        if (require) {
          // Supports arrive in increasing order. A hole in the prefix
          // cannot be filled by any later interval.
          value.each([&](size_t band, double) {
            if (band == covered) {
              ++covered;
            }
          });
        }
      }
      value.store(records + 3*k);
    }
    return require && covered != c_.bands ? Status::rejected : Status::ok;
  }

private:
  const Config& c_;
  Scale scale_;
  bool area_;
};

class Filters {
public:
  explicit Filters(const Data& data)
      : rows_(data.model.config.bands), columns_(data.model.bins()),
        custom_(data.source(Filter).data), records_(data.temporary(Intervals).data) {}

  Filters(const Data&&) = delete;

  Status prepare(const Model& model) const {
    if (!custom_) {
      return Triangles(model).build(records_, columns_);
    }
    for (size_t i = 0; i < rows_; ++i) {
      bool active = false;
      for (size_t k = 0; k < columns_; ++k) {
        double value = custom_[i*columns_ + k];
        if (value < 0) {
          return Status::invalid_argument;
        }
        active |= value != 0;
      }
      if (!active && model.has(AIGPU_MEL_REQUIRE_NONEMPTY)) {
        return Status::rejected;
      }
    }
    return Status::ok;
  }

  template <typename Callback>
  Status visit(size_t column, Callback use) const {
    if (column >= columns_) {
      return Status::invalid_argument;
    }
    if (custom_) {
      for (size_t i = 0; i < rows_; ++i) {
        double weight = custom_[i*columns_ + column];
        if (weight) {
          use(i, weight);
        }
      }
      return Status::ok;
    }
    Segment item;
    Status status = Segment::load(records_ + 3*column, rows_, item);
    if (status == Status::ok) {
      item.each(use);
    }
    return status;
  }

  Status publish(const Data& data, Metrics& metrics) const {
    if (!data.model.has(AIGPU_MEL_RETURN_BANK)) {
      return Status::ok;
    }
    for (size_t k = 0; k < columns_; ++k) {
      Segment item;
      if (!custom_) {
        Status status = Segment::load(records_ + 3*k, rows_, item);
        if (status != Status::ok) {
          return status;
        }
      }
      for (size_t i = 0; i < rows_; ++i) {
        size_t at = i*columns_ + k;
        Status status = data.write(Bank, at, custom_ ? custom_[at] : item.weight(i), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  size_t rows_;
  size_t columns_;
  const float* custom_;
  double* records_;
};

} // namespace aigpu::dnn::mel::detail
