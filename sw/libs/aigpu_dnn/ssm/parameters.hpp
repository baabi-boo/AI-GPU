// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "sequence.hpp"

namespace aigpu::dnn::ssm {

/// High and correction components interleave in the caller's FP64
/// scratch. Each pair has exactly one writer until the batch reduction.
class Accumulator {
public:
  static Accumulator parameter(const Data& data, size_t sequence, size_t operand) {
    const Model& m = data.model;
    if (!m.parameters(operand)) {
      return {};
    }
    size_t index = sequence * m.parameter_count() + m.parameter_offset(operand);
    return Accumulator(data.temporary(Partials).data + 2 * index);
  }

  static Accumulator per_step(const Data& data, const Cohort& cohort, size_t operand) {
    if (!data.model.dynamic_gradient(operand)) {
      return {};
    }
    const auto& c = data.model.config;
    size_t index = (cohort.sequence * c.groups + cohort.group) * c.states;
    return Accumulator(data.temporary(Dynamic).data + 2 * index);
  }

  Accumulator() = default;

  bool present() const {
    return values_ != nullptr;
  }

  void reset(Interval range, size_t width) const {
    if (values_) {
      for (size_t i = 2 * range.begin * width; i < 2 * range.end * width; ++i) {
        values_[i] = 0;
      }
    }
  }

  void add(size_t index, double value) const {
    Total total = read(index);
    total.add(value);
    values_[2 * index] = total.high;
    values_[2 * index + 1] = total.low;
  }

  Total read(size_t index) const {
    return {values_[2 * index], values_[2 * index + 1]};
  }

private:
  explicit Accumulator(double* values)
      : values_(values) {}

  double* values_ = nullptr;
};

/// B and C independently select global or token-local coefficients.
/// Only one of their reductions is live in a given direction of scan.
class Coefficient {
public:
  Coefficient(const Data& data, const Cohort& owner, size_t operand)
      : parameter_(Accumulator::parameter(data, owner.sequence, operand)),
        step_(Accumulator::per_step(data, owner, operand)),
        base_(owner.group), target_(derivative(operand)), count_(data.model.config.states) {
    parameter_.reset(owner.channels, count_);
  }

  void start() const {
    step_.reset({0, count_}, 1);
  }

  void add(const Channel& channel, size_t n, double value) const {
    if (parameter_.present()) {
      parameter_.add(channel.column + n, value);
    } else if (step_.present()) {
      step_.add(n, value);
    }
  }

  Status finish(const Data& data, const Token& token, Metrics& metrics) const {
    if (step_.present()) {
      size_t begin = (token.row * data.model.config.groups + base_) * count_;
      for (size_t n = 0; n < count_; ++n) {
        Status status = data.write(target_, begin + n, step_.read(n).value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  Accumulator parameter_;
  Accumulator step_;
  size_t base_;
  size_t target_;
  size_t count_;
};

struct Consolidate {
  static bool required(const Model& m) {
    return m.parameter_count() != 0;
  }

  static size_t tasks(const Model& m) {
    return m.parameter_count();
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& m = data.model;
    auto scratch = data.temporary(Partials);
    size_t stride = m.parameter_count();
    size_t start = 0;
    for (size_t operand = AIGPU_SSM_A; operand <= AIGPU_SSM_BIAS; ++operand) {
      size_t end = start + m.parameters(operand);
      size_t first = kernels::maximum(start, range.begin);
      size_t last = kernels::minimum(end, range.end);
      for (size_t i = first; i < last; ++i) {
        Total sum;
        for (size_t batch = 0; batch < m.config.batches; ++batch) {
          size_t base = 2 * (batch * stride + i);
          sum.merge({scratch[base], scratch[base + 1]});
        }
        Status status = data.write(derivative(operand), i - start, sum.value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      start = end;
    }
    return Status::ok;
  }
};

using ParameterGradient = batch::Pass<Model, Consolidate>;

} // namespace aigpu::dnn::ssm
