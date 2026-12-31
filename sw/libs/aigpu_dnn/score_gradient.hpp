// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "logits.hpp"

namespace aigpu::dnn {

enum class Representation : uint8_t { probability, logarithm };

inline Status require_representation(Representation kind, const uint8_t (&reserved)[7]) {
  for (uint8_t byte : reserved) {
    if (byte) {
      return Status::invalid_argument;
    }
  }
  return kind == Representation::probability || kind == Representation::logarithm
      ? Status::ok : Status::unsupported;
}

/// Anchor at the upstream derivative of the first maximum. For ordinary
/// probabilities, accumulate exp(score - maximum) * (dy - anchor). For
/// log probabilities, accumulate dy - anchor * exp(score - maximum).
/// Both forms retain information even when adding a tiny tail to the
/// mass of one or more dominant scores would round it away.
struct alignas(8) ScoreAdjoint {
  Total rest;
  Total direct;
  double anchor = 0;

  bool valid() const {
    return rest.valid() && direct.valid();
  }

  Status check(bool active) const {
    if (!valid() || !__builtin_isfinite(anchor) || __builtin_fabs(anchor) > 0x1.fffffep127) {
      return Status::malformed;
    }
    if (!active && (rest.high || rest.low || direct.high || direct.low || anchor)) {
      return Status::malformed;
    }
    return Status::ok;
  }

  /// Scores close enough to tie after exponentiation can still have
  /// distinct gradients. Subtract the common unit term analytically.
  double log_offset(double gradient, double gap) const {
    return gap >= -.5 ? (gradient - anchor) - anchor * expm1(gap)
                      : gradient - anchor * exp(gap);
  }

  void include(Representation kind, double gradient, double gap) {
    if (kind == Representation::probability) {
      double weight = exp(gap);
      direct.add(gradient * weight);
      rest.add((gradient - anchor) * weight);
    } else {
      direct.add(gradient);
      rest.add(log_offset(gradient, gap));
    }
  }

  /// Keep each correction separate when changing basis. The isolated
  /// unit mass represents the local anchor. Other columns always come
  /// from the recorded tail, including ties for the row maximum.
  void append(const ScoreAdjoint& source, const ExponentialSum& distribution,
              double maximum, Representation kind) {
    Total local = source.rest;
    Total raw = source.direct;
    if (kind == Representation::probability) {
      double offset = source.anchor - anchor;
      local.add(offset);
      local.add(offset * distribution.tail);
      double scale = exp(distribution.maximum - maximum);
      local.high *= scale;
      local.low *= scale;
      raw.high *= scale;
      raw.low *= scale;
    } else {
      double offset = log_offset(source.anchor, distribution.maximum - maximum);
      local.add(offset);
      local.add(offset * distribution.tail);
    }
    rest.merge(local);
    direct.merge(raw);
  }

  Status combine(const ExponentialSum& current, const ScoreAdjoint& other,
                 const ExponentialSum& incoming, Representation kind) {
    if (!incoming.count) {
      return Status::ok;
    }
    if (!current.count) {
      *this = other;
    } else if (incoming.maximum > current.maximum
               || (incoming.maximum == current.maximum && incoming.argmax < current.argmax)) {
      ScoreAdjoint result = other;
      result.append(*this, current, incoming.maximum, kind);
      *this = result;
    } else {
      append(other, incoming, current.maximum, kind);
    }
    return valid() ? Status::ok : Status::overflow;
  }

  /// With a saved normalizer every lane uses the same basis. An empty
  /// lane still reads the anchor so its partial can be merged directly.
  static Status saved(const ScoreReader& scores, const tensor::Reader& upstream,
                      const SoftmaxRecord& record, const Selection& selection,
                      Representation kind, ScoreAdjoint& output) {
    ScoreAdjoint result;
    if (!record.sum.count) {
      output = result;
      return Status::ok;
    }
    float primary;
    Status status = upstream.read(record.row, record.sum.argmax, primary);
    if (status != Status::ok) {
      return status;
    }
    result.anchor = primary;
    if (selection.includes(record.sum.argmax)) {
      result.direct.add(primary);
    }
    for (size_t col = selection.begin(); col < selection.end(); ++col) {
      if (col == record.sum.argmax || !selection.includes(col)) {
        continue;
      }
      float gradient;
      status = upstream.read(record.row, col, gradient);
      if (status != Status::ok) {
        return status;
      }
      Score score;
      status = scores.read(record.row, col, record.scale, score);
      if (status != Status::ok) {
        return status;
      }
      result.include(kind, gradient, score.value - record.sum.maximum);
    }
    if (!result.valid()) {
      return Status::overflow;
    }
    output = result;
    return Status::ok;
  }

  Status derivative(Representation kind, const Distribution& distribution, size_t column,
                    const Score& score, float gradient, float& input, float* bias) const {
    // Subtract in whichever basis has smaller operands. A very large
    // anchor can erase a modest dy when other large gradients cancel.
    // Retain a separately compensated unshifted sum for that case.
    bool probability = kind == Representation::probability;
    double p = distribution.probability(score.value);
    double factor = probability ? distribution.inverse : p;
    double raw = direct.value() * factor;
    double shifted = rest.value() * factor;
    double relative = gradient - anchor;
    if (!probability) {
      relative = column == distribution.state.sum.argmax
               ? 0 : log_offset(gradient, score.value - distribution.state.sum.maximum);
    }
    bool center = __builtin_fabs(relative) + __builtin_fabs(shifted)
                < __builtin_fabs(gradient) + __builtin_fabs(raw);
    double difference = center ? relative - shifted : gradient - raw;
    double value = probability ? p * difference : difference;
    double dz = value * score.derivative;
    Status status = narrow(dz * distribution.state.scale, input);
    if (status != Status::ok || !bias) {
      return status;
    }
    return narrow(dz, *bias);
  }
};

/// Partial from one independent lane or contiguous score interval.
struct alignas(8) ScoreGradient {
  ExponentialSum sum;
  ScoreAdjoint adjoint;
  Representation kind = Representation::probability;
  bool fixed = false;

  Status include(size_t column, double score, float gradient) {
    if (fixed) {
      return Status::wrong_order;
    }
    if (!kernels::finite(gradient)) {
      return Status::nonfinite;
    }
    ExponentialSum next = sum;
    Status status = next.add(column, score);
    if (status != Status::ok) {
      return status;
    }
    if (!sum.count) {
      adjoint.anchor = gradient;
      adjoint.direct.add(gradient);
    } else if (next.argmax != sum.argmax) {
      ScoreAdjoint updated;
      updated.anchor = gradient;
      updated.direct.add(gradient);
      updated.append(adjoint, sum, next.maximum, kind);
      adjoint = updated;
    } else {
      adjoint.include(kind, gradient, score - next.maximum);
    }
    sum = next;
    return adjoint.valid() ? Status::ok : Status::overflow;
  }

  Status merge(const ScoreGradient& other) {
    if (kind != other.kind || fixed != other.fixed) {
      return Status::wrong_order;
    }
    if (fixed) {
      if (adjoint.anchor != other.adjoint.anchor) {
        return Status::wrong_order;
      }
      adjoint.rest.merge(other.adjoint.rest);
      adjoint.direct.merge(other.adjoint.direct);
      return adjoint.valid() ? Status::ok : Status::overflow;
    }
    ExponentialSum combined = sum;
    Status status = combined.merge(other.sum);
    if (status == Status::ok) {
      status = adjoint.combine(sum, other.adjoint, other.sum, kind);
    }
    if (status == Status::ok) {
      sum = combined;
    }
    return status;
  }

  static Status accumulate(const ScoreReader& scores, const tensor::Reader& upstream,
                           const SoftmaxRecord& record, const Selection& selection,
                           Representation kind, bool saved, ScoreGradient& output) {
    ScoreGradient result;
    result.kind = kind;
    result.fixed = saved;
    if (saved) {
      Status status = ScoreAdjoint::saved(scores, upstream, record, selection, kind, result.adjoint);
      if (status != Status::ok) {
        return status;
      }
    } else {
      for (size_t col = selection.begin(); col < selection.end(); ++col) {
        if (!selection.includes(col)) {
          continue;
        }
        Score score;
        Status status = scores.read(record.row, col, record.scale, score);
        if (status != Status::ok) {
          return status;
        }
        float gradient;
        status = upstream.read(record.row, col, gradient);
        if (status != Status::ok) {
          return status;
        }
        status = result.include(col, score.value, gradient);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    output = result;
    return Status::ok;
  }
};

/// Apply a cached row adjoint at one selected position. Bias is the
/// derivative with respect to the affine score, before applying the cap.
inline Status differentiate_score(const ScoreReader& scores, const tensor::Reader& upstream,
                                  const Distribution& distribution, const ScoreAdjoint& adjoint,
                                  Representation kind, size_t column, float& input, float* bias) {
  const auto& row = distribution.state;
  float gradient;
  Status status = upstream.read(row.row, column, gradient);
  if (status != Status::ok) {
    return status;
  }
  Score score;
  status = scores.read(row.row, column, row.scale, score);
  if (status != Status::ok) {
    return status;
  }
  return adjoint.derivative(kind, distribution, column, score, gradient, input, bias);
}

static_assert(sizeof(ScoreAdjoint) == 40 && sizeof(ScoreGradient) == 80);

} // namespace aigpu::dnn
