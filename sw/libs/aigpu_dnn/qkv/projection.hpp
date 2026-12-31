// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "storage.hpp"

namespace aigpu::dnn::qkv {

/// Bind one head of a checked immutable descriptor. Compute Q/K
/// features on demand, including a partner outside the current strip
/// for split-half rotations. No tensor of expanded pairs is needed.
class Projection {
  friend struct HeadPass;
  friend struct BiasGradient;
  friend struct AffineGradient;
  friend struct RotaryGradient;

  Projection(const Storage& storage, Head row)
      : storage_(storage), g_(storage.geometry), row_(row),
        input_(g_.start(row)), output_(g_.output_start(row)) {}

  Projection(const Storage&&, Head) = delete;

  Status open() {
    Status status = storage_.active(row_.token, active_);
    if (status == Status::ok && active_ && row_.stream != Stream::value) {
      status = storage_.position(row_.token, position_);
    }
    return status;
  }

  Status forward(Metrics& metrics) const {
    Normal norm;
    if (row_.stream != Stream::value) {
      Status status = Normal::compute(g_, row_, active_, [this](size_t col, double& value) {
        return input(col, value);
      }, norm);
      if (status != Status::ok) {
        return status;
      }
      if (g_.saves_norm()) {
        storage_.planes[NormalTape].as<Normal>()[g_.record(row_)] = norm;
      }
    }
    for (size_t col = 0; col < g_.width(row_.stream); ++col) {
      double value = 0;
      if (active_) {
        Status status = row_.stream == Stream::value ? input(col, value) : rotate(norm, col, value);
        if (status != Status::ok) {
          return status;
        }
      }
      Status status = storage_.write(destination(row_.stream), output_ + col, value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status backward(Metrics& metrics) const {
    Normal norm;
    Delta delta;
    if (row_.stream != Stream::value && g_.normalized()) {
      Status status = restore(norm);
      if (status == Status::ok) {
        status = Delta::compute(g_, row_, norm, [this](size_t col, double& x) {
          return input(col, x);
        }, [this](size_t col, double& dy) {
          return before_affine(col, dy);
        }, delta);
      }
      if (status != Status::ok) {
        return status;
      }
      if (g_.saves_pullback()) {
        storage_.planes[DeltaTape].as<Delta>()[g_.record(row_)] = delta;
      }
    }
    if (!g_.wants(AIGPU_QKV_D_INPUT | AIGPU_QKV_D_RESIDUAL)) {
      return Status::ok;
    }
    for (size_t col = 0; col < g_.width(row_.stream); ++col) {
      double dx;
      Status status = derivative(norm, delta, col, dx);
      if (status == Status::ok && g_.wants(AIGPU_QKV_D_INPUT)) {
        status = storage_.write(DInput, input_ + col, dx, metrics);
      }
      if (status == Status::ok && g_.wants(AIGPU_QKV_D_RESIDUAL)) {
        status = storage_.write(DResidual, input_ + col, dx * g_.config.beta, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  /// Use the same FP64 pullback for packed bias and per-token gradients.
  /// This avoids rounding the contributions to FP32 before their sum.
  Status packed_bias(size_t col, Total& reduction) const {
    if (!active_) {
      return Status::ok;
    }
    Normal norm;
    Delta delta;
    if (row_.stream != Stream::value && g_.normalized()) {
      if (!g_.saves_pullback()) {
        return Status::wrong_order;
      }
      Status status = restore(norm);
      if (status != Status::ok) {
        return status;
      }
      delta = storage_.planes[DeltaTape].as<const Delta>()[g_.record(row_)];
      status = delta.check(g_, row_);
      if (status != Status::ok) {
        return status;
      }
    }
    double dx;
    Status status = derivative(norm, delta, col, dx);
    if (status == Status::ok) {
      reduction.add(dx);
    }
    return status;
  }

  Status parameters(size_t col, bool need_gain, Total& gain, Total& bias) const {
    if (!active_) {
      return Status::ok;
    }
    double dy;
    Status status = unrotate(col, dy);
    if (status != Status::ok) {
      return status;
    }
    bias.add(dy);
    if (need_gain) {
      Normal norm;
      double x;
      status = restore(norm);
      if (status == Status::ok) {
        status = input(col, x);
      }
      if (status == Status::ok) {
        gain.add(dy * norm.apply(x));
      }
    }
    return status;
  }

  Status coefficients(size_t low, size_t high, Total& dc, Total& ds) const {
    if (!active_) {
      return Status::wrong_order;
    }
    Normal norm;
    double x;
    double y;
    double da;
    double db;
    Status status = restore(norm);
    if (status == Status::ok) {
      status = affine(norm, low, x);
    }
    if (status == Status::ok) {
      status = affine(norm, high, y);
    }
    if (status == Status::ok) {
      status = storage_.load(upstream(row_.stream), output_ + low, da);
    }
    if (status == Status::ok) {
      status = storage_.load(upstream(row_.stream), output_ + high, db);
    }
    if (status != Status::ok) {
      return status;
    }
    dc.add(difference(da, x, -db, y));
    ds.add(difference(db, x, da, y));
    return Status::ok;
  }

private:
  const Storage& storage_;
  const Geometry& g_;
  Head row_;
  size_t input_;
  size_t output_;
  bool active_ = false;
  uint32_t position_ = 0;

  Status restore(Normal& norm) const {
    if (!g_.normalized()) {
      norm = {};
      return Status::ok;
    }
    if (!g_.saves_norm() || row_.stream == Stream::value) {
      return Status::wrong_order;
    }
    norm = storage_.planes[NormalTape].as<const Normal>()[g_.record(row_)];
    return norm.check(g_, row_, active_);
  }

  Status input(size_t col, double& result) const {
    double value;
    Status status = storage_.load(Input, input_ + col, value);
    if (status != Status::ok) {
      return status;
    }
    Total total;
    total.add(value);
    if (g_.has(AIGPU_QKV_RESIDUAL)) {
      status = storage_.load(Residual, input_ + col, value);
      if (status != Status::ok) {
        return status;
      }
      total.add(value * g_.config.beta);
    }
    if (g_.has(AIGPU_QKV_BIAS)) {
      status = storage_.load(Bias, input_ % g_.channels() + col, value);
      if (status != Status::ok) {
        return status;
      }
      total.add(value);
    }
    float combined;
    status = narrow(total.value(), combined);
    if (status == Status::ok) {
      result = combined;
    }
    return status;
  }

  Status gain(size_t col, double& result) const {
    bool query = row_.stream == Stream::query;
    if (!g_.has(query ? AIGPU_QKV_Q_GAIN : AIGPU_QKV_K_GAIN)) {
      result = 1;
      return Status::ok;
    }
    Status status = storage_.load(query ? QGain : KGain, g_.parameter(row_, col), result);
    if (status == Status::ok && g_.has(AIGPU_QKV_UNIT_OFFSET)) {
      result += 1;
    }
    return status;
  }

  Status affine(const Normal& norm, size_t col, double& result) const {
    double x;
    double factor;
    Status status = input(col, x);
    if (status == Status::ok) {
      status = gain(col, factor);
    }
    if (status != Status::ok) {
      return status;
    }
    bool query = row_.stream == Stream::query;
    double bias = 0;
    if (g_.has(query ? AIGPU_QKV_Q_BIAS : AIGPU_QKV_K_BIAS)) {
      status = storage_.load(query ? QBias : KBias, g_.parameter(row_, col), bias);
      if (status != Status::ok) {
        return status;
      }
    }
    result = fma(norm.apply(x), factor, bias);
    return Status::ok;
  }

  template <typename Producer>
  Status pair(size_t col, flash::Direction direction, Producer produce, double& result) const {
    flash::Rotation rotation;
    Status status = storage_.rotation().combination(position_, col, direction, rotation);
    double current;
    if (status == Status::ok) {
      status = produce(col, current);
    }
    if (status != Status::ok) {
      return status;
    }
    if (!rotation.cross) {
      result = rotation.diagonal * current;
      return Status::ok;
    }
    double other;
    status = produce(rotation.other, other);
    if (status == Status::ok) {
      result = difference(current, rotation.diagonal, -other, rotation.cross);
    }
    return status;
  }

  Status rotate(const Normal& norm, size_t col, double& result) const {
    return pair(col, flash::Direction::forward, [&](size_t channel, double& value) {
      return affine(norm, channel, value);
    }, result);
  }

  Status unrotate(size_t col, double& result) const {
    return pair(col, flash::Direction::adjoint, [&](size_t channel, double& value) {
      return storage_.load(upstream(row_.stream), output_ + channel, value);
    }, result);
  }

  Status before_affine(size_t col, double& result) const {
    double factor;
    Status status = gain(col, factor);
    double gradient;
    if (status == Status::ok) {
      status = unrotate(col, gradient);
    }
    if (status == Status::ok) {
      result = gradient * factor;
    }
    return status;
  }

  Status derivative(const Normal& norm, const Delta& delta, size_t col, double& result) const {
    if (!active_) {
      result = 0;
      return Status::ok;
    }
    if (row_.stream == Stream::value) {
      return storage_.load(GValue, output_ + col, result);
    }
    double g;
    Status status = before_affine(col, g);
    if (status != Status::ok) {
      return status;
    }
    if (!g_.normalized()) {
      result = g;
      return Status::ok;
    }
    double x;
    status = input(col, x);
    if (status == Status::ok) {
      result = delta.apply(norm, x, g);
    }
    return status;
  }
};

} // namespace aigpu::dnn::qkv
