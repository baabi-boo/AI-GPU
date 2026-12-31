// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "integral.hpp"

namespace aigpu::dnn::resample {

namespace detail {

class Channel {
public:
  Channel(const Data& data, const Bank& bank, size_t channel, Metrics& metrics)
      : data_(data), config_(data.model.config), bank_(bank), channel_(channel), metrics_(metrics),
        samples_(Partials::at(data, InputSums, channel)), sums_(Partials::at(data, PartialsSlot, channel)) {}

  Channel(const Data&&, const Bank&, size_t, Metrics&) = delete;
  Channel(const Data&, const Bank&&, size_t, Metrics&) = delete;

  Status process() const {
    size_t batch = channel_ / config_.channels;
    auto lengths = data_.planes[Lengths].as<const uint32_t>();
    uint32_t length = lengths.data ? lengths[batch] : config_.samples;
    if (length > config_.samples) {
      return Status::malformed;
    }
    double delay;
    Status status = shift(data_, batch, delay);
    if (status != Status::ok) {
      return status;
    }
    samples_.clear();
    sums_.clear();
    size_t count = bank_.shape.active(length);
    size_t first = channel_ * bank_.shape.count;
    const float* source = data_.source(Input).data + channel_*config_.samples;
    for (size_t i = 0; i < count; ++i) {
      Row row{source, bank_, bank_.coefficients(batch, i), bank_.shape.center(i),
              length, config_.padding, delay};
      Integral integral;
      status = integral.evaluate(row, config_.normalization);
      if (status == Status::ok) {
        status = data_.write(Result, first+i, integral.value, metrics_);
      }
      if (status != Status::ok) {
        return status;
      }
      if (data_.model.gradients()) {
        transpose(row, integral, data_.source(Upstream)[first+i]);
      }
    }
    for (size_t i = count; i < bank_.shape.count; ++i) {
      status = data_.write(Result, first+i, 0, metrics_);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t i = 0; i < samples_.count; ++i) {
      size_t index = channel_*config_.samples + i;
      status = data_.write(DInput, index, samples_.get(i).value(), metrics_);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  const Data& data_;
  const Config& config_;
  const Bank& bank_;
  size_t channel_;
  Metrics& metrics_;
  Partials samples_;
  Partials sums_;

  void transpose(const Row& row, const Integral& integral, double upstream) const {
    for (size_t p = 0; p < sums_.count; ++p) {
      sums_.multiply(p, upstream, integral.derivative[p]);
    }
    if (samples_.count && upstream) {
      double seed = upstream / integral.denominator;
      for (size_t i = 0; i < bank_.shape.taps; ++i) {
        size_t at = row.index(i);
        if (at != SIZE_MAX) {
          samples_.multiply(at, seed, row.tap(i).value);
        }
      }
    }
  }
};

struct Process {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.channels();
  }

  static size_t elements(const Model& model) {
    return model.count(Result) + model.count(DInput);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Bank bank(data);
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status = Channel(data, bank, i, metrics).process();
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Delay is shared across channels of the same recording. Rolloff
/// and Kaiser beta each have one gradient for the complete batch.
struct Reduce {
  static bool required(const Model& model) {
    return model.parameters() != 0;
  }

  static size_t tasks(const Model& model) {
    return model.count(DDelays) + model.count(DRolloff) + model.count(DBeta);
  }

  static size_t elements(const Model& model) {
    return tasks(model);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const Model& model = data.model;
    Parameters params(model);
    size_t base = 0;
    for (size_t p = 0; p < params.count(); ++p) {
      size_t destination = params.slot(p);
      size_t rows = model.count(destination);
      size_t group = model.channels() / rows;
      size_t begin = kernels::maximum(base, range.begin);
      size_t end = kernels::minimum(base + rows, range.end);
      for (size_t i = begin; i < end; ++i) {
        size_t first = (i-base)*group;
        Total sum;
        for (size_t j = first; j < first+group; ++j) {
          sum.merge(Partials::at(data, PartialsSlot, j).get(p));
        }
        Status status = data.write(destination, i-base, sum.value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      base += rows;
    }
    return Status::ok;
  }
};

} // namespace detail

using Process = batch::Pass<Model, detail::Process>;
using Reduce = batch::Pass<Model, detail::Reduce>;

} // namespace aigpu::dnn::resample
