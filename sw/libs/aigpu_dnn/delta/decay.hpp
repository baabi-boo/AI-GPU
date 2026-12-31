// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "history.hpp"

namespace aigpu::dnn::delta {
namespace detail {

/// For direct log gates the gradient of log retention is P times
/// the gradient of P. Apply the duration and rate Jacobians only
/// after summing over every feature using the same coefficient.
struct Decay {
  Accumulators bucket;
  Accumulators rate;
  Accumulators bias;

  static Decay at(const Data& data, size_t owner) {
    return {{data.temporary(DecayAdjoint), owner * data.model.decays()},
            {data.temporary(RatePartial), owner},
            {data.temporary(BiasPartial), owner}};
  }

  void reset() const {
    rate.clear(1);
    bias.clear(1);
  }

  Status emit(const Data& data, const Step& step, Metrics& metrics) const {
    if (!bucket.present()) {
      return Status::ok;
    }
    const auto& m = data.model;
    auto steps = data.temporary(StepSlope);
    auto rates = data.temporary(RateSlope);
    for (size_t i = 0; i < m.decays(); ++i) {
      size_t index = step.rate + i;
      Total adjoint = bucket.read(i);
      if (!adjoint.valid()) {
        return Status::overflow;
      }
      if (rate.present()) {
        rate.merge(0, scaled(adjoint, rates[index]));
      }
      if (m.step()) {
        Total gradient = steps.data ? scaled(adjoint, steps[index]) : adjoint;
        if (bias.present()) {
          bias.merge(0, gradient);
        }
        if (m.wants(AIGPU_DELTA_DECAY)) {
          Status status = data.write(Model::derivative(AIGPU_DELTA_DECAY), index,
                                     gradient.value(), metrics);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }
};

/// Parameter gradients are private to a sequence until the final
/// reduction. Replaying a checkpoint never touches these partials.
struct Parameters {
  static bool required(const Model& m) {
    return m.parameters();
  }

  static size_t tasks(const Model& m) {
    return m.config.heads;
  }

  static size_t elements(const Model& m) {
    return m.count(Model::derivative(AIGPU_DELTA_LOG_A))
         + m.count(Model::derivative(AIGPU_DELTA_DT_BIAS));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& c = data.model.config;
    for (size_t head = range.begin; head < range.end; ++head) {
      Total rate;
      Total bias;
      for (size_t batch = 0; batch < c.batches; ++batch) {
        auto partial = Decay::at(data, batch * c.heads + head);
        if (partial.rate.present()) {
          rate.merge(partial.rate.read(0));
        }
        if (partial.bias.present()) {
          bias.merge(partial.bias.read(0));
        }
      }
      Status status = Status::ok;
      if (data.model.wants(AIGPU_DELTA_LOG_A)) {
        status = data.write(Model::derivative(AIGPU_DELTA_LOG_A), head, rate.value(), metrics);
      }
      if (status == Status::ok && data.model.wants(AIGPU_DELTA_DT_BIAS)) {
        status = data.write(Model::derivative(AIGPU_DELTA_DT_BIAS), head, bias.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Reduce = batch::Pass<Model, detail::Parameters>;

} // namespace aigpu::dnn::delta
