// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::dnn::optim {

/// Compute 1 - beta^step without subtracting two rounded numbers close
/// to one. Squaring doubles the represented exponent. Each set bit
/// contributes the corresponding interval of the geometric series.
inline double bias_correction(double beta, uint64_t step) {
  double block = 1 - beta;
  double result = 0;
  while (step) {
    if (step & 1) {
      result += (1 - result) * block;
    }
    block *= 2 - block;
    step >>= 1;
  }
  return result;
}

struct Point {
  float parameter = 0;
  float first = 0;
  float second = 0;
  float third = 0;

  Status check(uint32_t mask) const {
    if (!kernels::finite(parameter) || !kernels::finite(first)
        || !kernels::finite(second) || !kernels::finite(third)) {
      return Status::nonfinite;
    }
    if ((mask & AIGPU_OPT_SECOND) && second < 0) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// A prepared step contains all coefficients shared by a group. Updates
/// are computed in binary64, then each live result is narrowed once.
class Step {
public:
  Status prepare(const Group& group) {
    Status status = validate(group);
    if (status != Status::ok) {
      return status;
    }
    Step next;
    next.group_ = group;
    next.rate_ = group.learning_rate;
    if (adam(group)) {
      next.correction1_ = bias_correction(group.beta1, group.step);
      next.correction2_ = bias_correction(group.beta2, group.step);
    }
    if (group.algorithm == AIGPU_OPT_ADAGRAD) {
      next.rate_ /= 1 + (group.step - 1) * group.lr_decay;
    }
    next.ready_ = true;
    *this = next;
    return Status::ok;
  }

  Status evaluate(const Point& point, double gradient, Point& output) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    Status status = point.check(states(group_));
    if (status != Status::ok) {
      return status;
    }
    if (!active(group_)) {
      output = point;
      return Status::ok;
    }
    if (!__builtin_isfinite(gradient)) {
      return Status::nonfinite;
    }
    if (__builtin_fabs(gradient) > 0x1.fffffep127) {
      return Status::overflow;
    }
    bool decoupled = group_.algorithm == AIGPU_OPT_ADAMW || group_.algorithm == AIGPU_OPT_LION;
    double g = group_.flags & AIGPU_OPT_MAXIMIZE ? -gradient : gradient;
    if (!decoupled) {
      g += group_.weight_decay * point.parameter;
    }
    Point next = point;
    double direction;
    switch (group_.algorithm) {
    case AIGPU_OPT_SGD:
      status = sgd(point, g, next, direction);
      break;
    case AIGPU_OPT_ADAM:
    case AIGPU_OPT_ADAMW:
      status = adaptive(point, g, next, direction);
      break;
    case AIGPU_OPT_LION:
      status = lion(point, g, next, direction);
      break;
    case AIGPU_OPT_ADAGRAD:
      status = accumulated(point, g, next, direction);
      break;
    case AIGPU_OPT_RMSPROP:
      status = rmsprop(point, g, next, direction);
      break;
    default:
      return Status::unsupported;
    }
    if (status != Status::ok) {
      return status;
    }
    double parameter = point.parameter;
    if (decoupled) {
      parameter *= 1 - rate_ * group_.weight_decay;
    }
    if (rate_) {
      status = narrow(parameter - rate_ * direction, next.parameter);
    }
    if (status == Status::ok) {
      output = next;
    }
    return status;
  }

private:
  Group group_{};
  double rate_ = 0;
  double correction1_ = 1;
  double correction2_ = 1;
  bool ready_ = false;

  static double average(double previous, double value, double beta) {
    return beta * previous + (1 - beta) * value;
  }

  Status sgd(const Point& point, double gradient, Point& next, double& direction) const {
    if (!group_.beta1) {
      direction = gradient;
      return Status::ok;
    }
    // The first update initializes momentum from the entire gradient.
    double momentum = group_.step == 1 ? gradient
        : group_.beta1 * point.first + (1 - group_.dampening) * gradient;
    direction = group_.flags & AIGPU_OPT_NESTEROV ? gradient + group_.beta1 * momentum : momentum;
    return narrow(momentum, next.first);
  }

  Status adaptive(const Point& point, double gradient, Point& next, double& direction) const {
    double first = average(point.first, gradient, group_.beta1);
    double second = average(point.second, gradient * gradient, group_.beta2);
    Status status = narrow(first, next.first);
    if (status == Status::ok) {
      status = narrow(second, next.second);
    }
    if (status != Status::ok) {
      return status;
    }
    if (group_.flags & AIGPU_OPT_AMSGRAD) {
      if (point.third < 0) {
        return Status::malformed;
      }
      second = kernels::maximum<double>(point.third, second);
      status = narrow(second, next.third);
    }
    double denominator = __builtin_sqrt(second / correction2_) + group_.epsilon;
    direction = first / correction1_ / denominator;
    return status;
  }

  Status lion(const Point& point, double gradient, Point& next, double& direction) const {
    double proposal = average(point.first, gradient, group_.beta1);
    direction = (proposal > 0) - (proposal < 0);
    return narrow(average(point.first, gradient, group_.beta2), next.first);
  }

  Status accumulated(const Point& point, double gradient, Point& next, double& direction) const {
    double second = point.second + gradient * gradient;
    direction = gradient / (__builtin_sqrt(second) + group_.epsilon);
    return narrow(second, next.second);
  }

  Status rmsprop(const Point& point, double gradient, Point& next, double& direction) const {
    double alpha = group_.beta2;
    double variance = average(point.second, gradient * gradient, alpha);
    Status status = narrow(variance, next.second);
    if (status != Status::ok) {
      return status;
    }
    if (group_.flags & AIGPU_OPT_CENTERED) {
      double mean = point.third;
      status = narrow(average(mean, gradient, alpha), next.third);
      if (status != Status::ok) {
        return status;
      }
      // Equivalently E[x^2] - E[x]^2. This form retains a small
      // change when a large constant gradient acquires a perturbation.
      double previous = kernels::maximum(0.0, point.second - mean * mean);
      double delta = gradient - mean;
      variance = alpha * (previous + (1 - alpha) * delta * delta);
    }
    direction = gradient / (__builtin_sqrt(variance) + group_.epsilon);
    if (group_.beta1) {
      direction += group_.beta1 * point.first;
      status = narrow(direction, next.first);
    }
    return status;
  }
};

} // namespace aigpu::dnn::optim
