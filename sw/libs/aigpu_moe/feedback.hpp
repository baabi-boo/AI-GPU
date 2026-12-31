// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tape.hpp"

namespace aigpu::moe {

enum class Response : uint8_t {
  sign,
  proportional
};

/// A dead band is a relative deviation from uniform demand. The optional
/// history tracks the mean signed load error before applying the response.
struct Control {
  float rate = 0.001f;
  float band = 0;
  float limit = 0;
  float momentum = 0;
  Response response = Response::sign;

  Status check() const {
    if (response != Response::sign && response != Response::proportional) {
      return Status::unsupported;
    }
    if (!kernels::finite(rate) || !kernels::finite(band) || !kernels::finite(limit)
        || !kernels::finite(momentum)) {
      return Status::nonfinite;
    }
    if (rate <= 0 || band < 0 || limit < 0 || momentum < 0 || momentum >= 1) {
      return Status::invalid_argument;
    }
    return Status::ok;
  }

  double update(double bias, double error) const {
    double adjustment = 0;
    if (__builtin_fabs(error) > band) {
      adjustment = response == Response::sign ? (error > 0 ? rate : -rate) : rate * error;
    }
    double next = bias + adjustment;
    if (limit) {
      next = kernels::maximum(-double(limit), kernels::minimum(next, double(limit)));
    }
    return next;
  }
};

/// Auxiliary-loss-free balancing updates ranking bias for the next
/// batch. Never use post-drop counts, which can conceal oversubscription.
struct alignas(8) Feedback {
  Tape tape;
  Tensor bias;
  Tensor history;
  Tensor next_bias;
  Tensor next_history;
  Control control;

  tensor::Destinations<2> targets() const & {
    return {{&next_bias, &next_history}};
  }

  tensor::Destinations<2> targets() const && = delete;

  size_t elements() const {
    return targets().elements();
  }

  bool overlaps(Region region) const {
    return tape.overlaps(region) || bias.overlaps(region) || history.overlaps(region)
        || targets().overlaps(region);
  }

  Status check() const {
    Status status = tape.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& spec = tape.spec();
    if (spec.grouping != Grouping::corrected_pair) {
      return Status::unsupported;
    }
    status = control.check();
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(bias, 1, spec.experts);
    if (status != Status::ok) {
      return status;
    }
    if (!history.absent()) {
      status = dnn::require_shape(history, 1, spec.experts);
      if (status != Status::ok) {
        return status;
      }
    }
    if (control.momentum && next_history.absent()) {
      return Status::invalid_argument;
    }
    if (!control.momentum && (!history.absent() || !next_history.absent())) {
      return Status::invalid_argument;
    }
    status = targets().check(1, spec.experts);
    if (status != Status::ok) {
      return status;
    }
    if (targets().overlaps(bias) || targets().overlaps(history)
        || tape.overlaps(next_bias) || tape.overlaps(next_history)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    const auto& summary = tape.map.summary.as<const Summary>()[0];
    Status status = summary.check(tape.spec());
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader current;
    status = tensor::Reader::open(bias, current);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader previous;
    if (!history.absent()) {
      status = tensor::Reader::open(history, previous);
      if (status != Status::ok) {
        return status;
      }
    }
    return targets().assign(workers, worker, metrics, [&](size_t, size_t expert, float* cell) {
      const auto& load = tape.loads.as<const Load>()[expert];
      Status step = load.check(tape.spec(), expert);
      if (step != Status::ok) {
        return step;
      }
      if (load.requested > summary.active) {
        return Status::malformed;
      }
      float value;
      step = current.read(0, expert, value);
      if (step != Status::ok) {
        return step;
      }
      float last = 0;
      if (!history.absent()) {
        step = previous.read(0, expert, last);
        if (step != Status::ok) {
          return step;
        }
      }
      if (!summary.requested) {
        cell[0] = value;
        cell[1] = last;
        return Status::ok;
      }
      double observed = 1 - (double(load.requested) * tape.spec().experts) / summary.requested;
      double error = control.momentum * double(last) + (1 - double(control.momentum)) * observed;
      if (!next_history.absent()) {
        step = dnn::narrow(error, cell[1]);
        if (step != Status::ok) {
          return step;
        }
      }
      return dnn::narrow(control.update(value, error), cell[0]);
    });
  }
};

using FeedbackLaunch = tensor::Launch<Feedback>;

} // namespace aigpu::moe
