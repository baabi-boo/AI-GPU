// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../ctc/occupancy.hpp"

namespace aigpu::dnn::rnnt {

using Config = aigpu_rnnt_shape;
using Sizes = aigpu_rnnt_sizes;
using Arrays = aigpu_rnnt_arrays;
using kernels::Interval;
using ctc::Path;
using ctc::Paths;
using ctc::volume;

enum Slot : size_t {
  Likelihood,
  Checkpoints,
  Alpha,
  Beta,
  Activations,
  Slopes,
  Logits,
  HiddenAdjoint,
  EncoderRow,
  PredictorRows,
  ProjectionPartials,
  JointPartials,
  ClassPartials,
  Loss,
  BlankPosterior,
  LabelPosterior,
  DScores,
  DEncoder,
  DPredictor,
  DProjection,
  DJoint,
  DBias,
  DWeights,
  Scores,
  Encoder,
  Predictor,
  Projection,
  JointBias,
  Bias,
  Weights,
  Upstream,
  Targets,
  InputLengths,
  TargetLengths,
  First,
  Stop,
  SlotCount
};

/// Prediction position u counts labels already emitted. Its terminal
/// position S still has an outgoing blank. There is no public score
/// row at t=T, which is an accepting state only for a complete target.
struct alignas(8) Model : ctc::IndexedSchema<Loss, 10, 8, 5> {
  Config config{};

  bool joint() const {
    return config.kind == AIGPU_RNNT_JOINT;
  }

  bool normalized() const {
    return config.kind == AIGPU_RNNT_LOGITS || joint();
  }

  bool has(uint32_t controls) const {
    return (config.flags & controls) != 0;
  }

  bool requests(uint32_t gradients) const {
    return (config.gradients & gradients) != 0;
  }

  bool features() const {
    return requests(AIGPU_RNNT_D_ENCODER | AIGPU_RNNT_D_PREDICTOR | AIGPU_RNNT_D_JOINT_BIAS);
  }

  bool transpose() const {
    return requests(~uint32_t(AIGPU_RNNT_D_WEIGHTS));
  }

  bool reverse() const {
    return transpose() || has(AIGPU_RNNT_POSTERIOR);
  }

  size_t columns() const {
    return size_t(config.targets) + 1;
  }

  size_t cells() const {
    return volume(config.batches, config.tokens, columns());
  }

  size_t losses() const {
    return config.reduction == AIGPU_CTC_ROWS ? config.batches : 1;
  }

  size_t rolling() const {
    return kernels::maximum<size_t>(2, config.stride);
  }

  size_t checkpoints() const {
    return config.stride ? kernels::ceil_div(config.tokens, config.stride) : 0;
  }

  size_t count(size_t slot) const {
    const auto& c = config;
    size_t b = c.batches;
    size_t h = c.hidden;
    size_t v = c.classes;
    size_t t = c.tokens;
    size_t u = columns();
    switch (slot) {
    case Likelihood:
      return volume(b, 2);
    case Checkpoints:
      return volume(b, checkpoints(), u, 2);
    case Alpha:
      return volume(b, rolling(), u, 2);
    case Beta:
      return reverse() ? volume(b, u, 4) : 0;
    case Activations:
      return volume(b, h, 2);
    case Slopes:
      return features() ? volume(b, h) : 0;
    case Logits:
      return joint() ? volume(b, v, 2) : 0;
    case HiddenAdjoint:
      return features() ? volume(b, h, 2) : 0;
    case EncoderRow:
      return requests(AIGPU_RNNT_D_ENCODER) ? volume(b, h, 2) : 0;
    case PredictorRows:
      return requests(AIGPU_RNNT_D_PREDICTOR) ? volume(b, u, h, 2) : 0;
    case ProjectionPartials:
      return requests(AIGPU_RNNT_D_PROJECTION) ? volume(b, v, h, 2) : 0;
    case JointPartials:
      return requests(AIGPU_RNNT_D_JOINT_BIAS) ? volume(b, h, 2) : 0;
    case ClassPartials:
      return requests(AIGPU_RNNT_D_BIAS) ? volume(b, v, 2) : 0;
    case Loss:
      return losses();
    case BlankPosterior:
    case LabelPosterior:
      return has(AIGPU_RNNT_POSTERIOR) ? cells() : 0;
    case DScores:
      return requests(AIGPU_RNNT_D_SCORES) ? volume(b, t, u, v) : 0;
    case DEncoder:
      return requests(AIGPU_RNNT_D_ENCODER) ? volume(b, t, h) : 0;
    case DPredictor:
      return requests(AIGPU_RNNT_D_PREDICTOR) ? volume(b, u, h) : 0;
    case DProjection:
      return requests(AIGPU_RNNT_D_PROJECTION) ? volume(v, h) : 0;
    case DJoint:
      return requests(AIGPU_RNNT_D_JOINT_BIAS) ? h : 0;
    case DBias:
      return requests(AIGPU_RNNT_D_BIAS) ? v : 0;
    case DWeights:
      return requests(AIGPU_RNNT_D_WEIGHTS) ? b : 0;
    case Scores:
      return joint() ? 0 : volume(b, t, u, v);
    case Encoder:
      return volume(b, t, h);
    case Predictor:
      return volume(b, u, h);
    case Projection:
      return volume(v, h);
    case JointBias:
      return has(AIGPU_RNNT_JOINT_BIAS) ? h : 0;
    case Bias:
      return has(AIGPU_RNNT_BIAS) ? v : 0;
    case Weights:
      return has(AIGPU_RNNT_WEIGHTS) ? b : 0;
    case Upstream:
      return c.gradients ? losses() : 0;
    case Targets:
      return volume(b, c.targets);
    case InputLengths:
    case TargetLengths:
      return b;
    case First:
    case Stop:
      return has(AIGPU_RNNT_WINDOWS) ? volume(b, c.targets) : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.batches || !c.tokens || !c.classes || c.blank >= c.classes || joint() != bool(c.hidden)) {
      return Status::invalid_shape;
    }
    if (c.reserved || c.kind > AIGPU_RNNT_JOINT || c.activation > AIGPU_RNNT_SILU
        || c.reduction > AIGPU_CTC_BATCH_MEAN || c.flags > 63 || c.gradients > 127) {
      return Status::unsupported;
    }
    uint32_t kind = joint() ? uint32_t(AIGPU_CTC_LOGITS) : c.kind;
    Status status = ctc::score_options(kind, has(AIGPU_RNNT_BIAS), c.scale, c.cap);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::finite(c.delay)) {
      return Status::nonfinite;
    }
    if (c.delay < 0 || c.stride > c.tokens || bool(c.stride) != reverse()
        || (joint() && requests(AIGPU_RNNT_D_SCORES))
        || (!joint() && (c.activation || has(AIGPU_RNNT_JOINT_BIAS)
            || features() || requests(AIGPU_RNNT_D_PROJECTION)))
        || (requests(AIGPU_RNNT_D_JOINT_BIAS) && !has(AIGPU_RNNT_JOINT_BIAS))
        || (requests(AIGPU_RNNT_D_BIAS) && !has(AIGPU_RNNT_BIAS))
        || (requests(AIGPU_RNNT_D_WEIGHTS) && !has(AIGPU_RNNT_WEIGHTS))) {
      return Status::invalid_argument;
    }
    size_t u;
    if (!kernels::checked_add(c.targets, 1, u) || cells() == SIZE_MAX) {
      return Status::overflow;
    }
    for (size_t i = 0; i < slots; ++i) {
      if (count(i) == SIZE_MAX) {
        return Status::overflow;
      }
    }
    return Status::ok;
  }
};

using Data = batch::Frame<Model>;
using Plan = batch::Layout<Model>;

static_assert(Model::outputs == Loss && Model::inputs == Scores
              && Model::controls == Targets && Model::slots == SlotCount);
static_assert(sizeof(Config) == 64 && sizeof(Model) == 64);
static_assert(sizeof(Sizes) == 120 && sizeof(Arrays) == 23 * sizeof(void*));
static_assert(sizeof(Data) == sizeof(Model) + Model::slots * 16);

} // namespace aigpu::dnn::rnnt
