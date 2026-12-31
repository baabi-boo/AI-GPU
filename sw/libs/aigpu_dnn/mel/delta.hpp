// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::mel::detail {

/// Interleaved high and low terms of compensated working sums.
struct Sums {
  double* data;

  void set(size_t i, Total sum) const {
    data[2*i] = sum.high;
    data[2*i+1] = sum.low;
  }

  Total get(size_t i) const {
    return {data[2*i], data[2*i+1]};
  }

  void add(size_t i, double value) const {
    auto sum = get(i);
    sum.add(value);
    set(i, sum);
  }

  void product(size_t i, double value, double weight) const {
    double term = value*weight;
    auto sum = get(i);
    sum.add(term);
    sum.add(fma(value, weight, -term));
    set(i, sum);
  }
};

/// A symmetric least-squares slope estimate, replicating the nearest
/// active endpoint for each missing tap. Its transpose must add every
/// replicated contribution to the same endpoint.
struct Delta {
  size_t frames;
  size_t channels;
  size_t radius;

  template <typename Callback>
  void pairs(size_t time, size_t channel, Callback use) const {
    double divisor = double(radius)*(radius+1)*(2*radius+1) / 3;
    for (size_t d = 1; d <= radius; ++d) {
      size_t a = time > d ? time-d : 0;
      size_t b = kernels::minimum(time+d, frames-1);
      if (a != b) {
        use(a*channels+channel, b*channels+channel, d/divisor);
      }
    }
  }

  double slope(const double* data, size_t time, size_t channel) const {
    Total sum;
    pairs(time, channel, [&](size_t a, size_t b, double weight) {
      sum.add((data[b] - data[a])*weight);
    });
    return sum.value();
  }

  void scatter(Sums output, size_t time, size_t channel, double value) const {
    pairs(time, channel, [&](size_t a, size_t b, double weight) {
      output.product(a, -value, weight);
      output.product(b, value, weight);
    });
  }
};

/// Interleaving order planes inside each frame lets a downstream
/// projection consume all derivatives as a single feature dimension.
class Series {
public:
  Series(const Data& data, size_t batch, size_t frames, Metrics& metrics)
      : data_(data), batch_(batch), metrics_(metrics),
        shape_{frames, data.model.channels(), data.model.config.radius},
        order_(data.model.config.order), base_(scratch(Static)), first_(scratch(First)),
        pooled_{scratch(Pooled)} {}

  Series(const Data&&, size_t, size_t, Metrics&) = delete;

  Status emit(size_t time, size_t channel, double value, double centered) const {
    if (order_) {
      base_[time*shape_.channels+channel] = centered;
    }
    return write(time, 0, channel, value);
  }

  Status finish() const {
    for (size_t level = 1; level <= order_; ++level) {
      const double* input = level == 1 ? base_ : first_;
      for (size_t t = 0; t < shape_.frames; ++t) {
        for (size_t i = 0; i < shape_.channels; ++i) {
          double slope = shape_.slope(input, t, i);
          if (level == 1 && order_ == 2) {
            first_[t*shape_.channels+i] = slope;
          }
          Status status = write(t, level, i, slope);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    size_t n = data_.model.config.frames;
    for (size_t i = index(shape_.frames, 0, 0); i < index(n, 0, 0); ++i) {
      Status status = data_.write(Result, i, 0, metrics_);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  void transpose() const {
    for (size_t level = order_; level; --level) {
      // Once its forward values are no longer needed, reuse the
      // static plane for the seed of the next transpose.
      for (size_t t = 0; t < shape_.frames; ++t) {
        for (size_t i = 0; i < shape_.channels; ++i) {
          pooled_.set(t*shape_.channels+i, {upstream(t, level-1, i), 0});
        }
      }
      for (size_t t = 0; t < shape_.frames; ++t) {
        for (size_t i = 0; i < shape_.channels; ++i) {
          double g = level == order_ ? upstream(t, level, i) : base_[t*shape_.channels+i];
          shape_.scatter(pooled_, t, i, g);
        }
      }
      for (size_t i = 0; i < shape_.frames*shape_.channels; ++i) {
        base_[i] = pooled_.get(i).value();
      }
    }
  }

  double gradient(size_t time, size_t channel) const {
    return order_ ? base_[time*shape_.channels+channel] : upstream(time, 0, channel);
  }

private:
  const Data& data_;
  size_t batch_;
  Metrics& metrics_;
  Delta shape_;
  size_t order_;
  double* base_;
  double* first_;
  Sums pooled_;

  double* scratch(size_t slot) const {
    auto region = data_.temporary(slot);
    return region.data ? region.data + batch_ * (region.size/data_.model.config.batches) : nullptr;
  }

  size_t index(size_t time, size_t level, size_t channel) const {
    size_t row = batch_*data_.model.config.frames + time;
    return (row*(order_+1)+level)*shape_.channels + channel;
  }

  Status write(size_t time, size_t level, size_t channel, double value) const {
    return data_.write(Result, index(time, level, channel), value, metrics_);
  }

  double upstream(size_t time, size_t level, size_t channel) const {
    return data_.source(Upstream)[index(time, level, channel)];
  }
};

} // namespace aigpu::dnn::mel::detail
