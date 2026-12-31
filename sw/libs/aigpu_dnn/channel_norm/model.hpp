// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "geometry.hpp"

namespace aigpu::dnn::channel_norm {

enum Scratch : size_t {
  Partials,
  Statistics,
  ActivationGradient,
  Projections,
  ScratchCount
};

struct Model : batch::Contract<Config, AIGPU_CHANNEL_COUNT, 1, ScratchCount, 5, 1, 1> {
  static constexpr size_t Result = outputs;
  static constexpr size_t SavedMean = Result + 1;
  static constexpr size_t SavedInverse = Result + 2;
  static constexpr size_t UpdatedMean = Result + 3;
  static constexpr size_t UpdatedVariance = Result + 4;
  static constexpr size_t Upstream = inputs + operands;
  static constexpr size_t Enabled = controls;

  static constexpr size_t record_words = 6;
  static constexpr size_t moment_words = 5;
  static constexpr size_t covariance_words = 7;
  static constexpr size_t projection_words = 4;

  Geometry geometry() const {
    Geometry g;
    Geometry::describe(config, g);
    return g;
  }

  bool frozen() const {
    return config.mode == AIGPU_CHANNEL_FROZEN;
  }

  bool update() const {
    return has(AIGPU_CHANNEL_MEAN) && !frozen();
  }

  bool project() const {
    return wants(AIGPU_CHANNEL_X) && !frozen();
  }

  bool channel_gradient() const {
    return wants(AIGPU_CHANNEL_GAIN) || wants(AIGPU_CHANNEL_BIAS)
        || wants(AIGPU_CHANNEL_MEAN) || wants(AIGPU_CHANNEL_VARIANCE);
  }

  bool need_gradient() const {
    return project() || channel_gradient();
  }

  size_t partial_words() const {
    return project() ? covariance_words : moment_words;
  }

  size_t operand_count(size_t operand) const {
    switch (operand) {
    case AIGPU_CHANNEL_X:
    case AIGPU_CHANNEL_RESIDUAL:
      return geometry().values;
    case AIGPU_CHANNEL_GAIN:
    case AIGPU_CHANNEL_BIAS:
    case AIGPU_CHANNEL_MEAN:
    case AIGPU_CHANNEL_VARIANCE:
      return config.channels;
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Partials:
      return partial_words() * geometry().partials();
    case Statistics:
      return record_words * geometry().records;
    case ActivationGradient:
      return need_gradient() ? geometry().values : 0;
    case Projections:
      return project() ? projection_words * geometry().records : 0;
    case Result:
      return geometry().values;
    case SavedMean:
    case SavedInverse:
      return flag(AIGPU_CHANNEL_SAVE) ? geometry().records : 0;
    case UpdatedMean:
    case UpdatedVariance:
      return update() ? config.channels : 0;
    case Upstream:
      return config.gradients ? geometry().values : 0;
    case Enabled:
      return flag(AIGPU_CHANNEL_ENABLED) ? config.batches * geometry().image.spatial : 0;
    default:
      return extent(*this, slot);
    }
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_CHANNEL_LAST | AIGPU_CHANNEL_ENABLED
                               | AIGPU_CHANNEL_SAVE | AIGPU_CHANNEL_RMS;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    if (config.mode > AIGPU_CHANNEL_FROZEN || config.activation > AIGPU_CHANNEL_GELU_TANH) {
      return Status::unsupported;
    }
    if (!kernels::finite(config.epsilon) || !kernels::finite(config.momentum)) {
      return Status::nonfinite;
    }
    bool state = has(AIGPU_CHANNEL_MEAN);
    if (state != has(AIGPU_CHANNEL_VARIANCE) || (frozen() && !state)
        || (config.mode == AIGPU_CHANNEL_GROUP && state)
        || (!frozen() && (wants(AIGPU_CHANNEL_MEAN) || wants(AIGPU_CHANNEL_VARIANCE)))) {
      return Status::invalid_argument;
    }
    if (config.epsilon <= 0 || config.momentum < 0 || config.momentum > 1
        || (!update() && config.momentum != 0)) {
      return Status::invalid_argument;
    }
    Geometry g;
    status = Geometry::describe(config, g);
    if (status != Status::ok) {
      return status;
    }
    size_t n;
    if (!kernels::checked_mul(g.records, record_words, n)
        || !kernels::checked_mul(g.partials(), partial_words(), n)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Data = batch::Frame<Model>;
using Plan = batch::Layout<Model>;
static_assert(sizeof(Model) == 64);
static_assert(sizeof(Data) == sizeof(Model) + 16 * Model::slots);

namespace detail {

struct Inputs {
  Span<const float> x;
  Span<const float> gain;
  Span<const float> bias;
  Span<const float> residual;
  Span<const float> mean;
  Span<const float> variance;
  Span<const float> upstream;

  static Inputs read(const Data& data) {
    return {data.source(Model::source(AIGPU_CHANNEL_X)),
            data.source(Model::source(AIGPU_CHANNEL_GAIN)),
            data.source(Model::source(AIGPU_CHANNEL_BIAS)),
            data.source(Model::source(AIGPU_CHANNEL_RESIDUAL)),
            data.source(Model::source(AIGPU_CHANNEL_MEAN)),
            data.source(Model::source(AIGPU_CHANNEL_VARIANCE)), data.source(Model::Upstream)};
  }

  double scale(size_t channel) const {
    return gain.data ? gain[channel] : 1;
  }

  double shift(size_t channel) const {
    return bias.data ? bias[channel] : 0;
  }
};

} // namespace detail

} // namespace aigpu::dnn::channel_norm
