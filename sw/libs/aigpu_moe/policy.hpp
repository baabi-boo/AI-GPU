// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../aigpu_dnn/summary.hpp"

namespace aigpu::moe {

using kernels::Buffer;
using kernels::Layout;
using kernels::Region;
using kernels::Span;
using kernels::Status;
using tensor::Access;
using tensor::Metrics;
using tensor::Tensor;

constexpr uint32_t none = UINT32_MAX;

enum class Scoring : uint8_t {
  softmax,
  sigmoid
};

/// Group maxima use raw probabilities. Pair priorities sum the two
/// largest bias-corrected sigmoid scores in each group.
enum class Grouping : uint8_t {
  maximum,
  corrected_pair
};

/// Normalize either before or after enforcing capacity. Without
/// normalization, omitted probability mass is never redistributed.
enum class Normalize : uint8_t {
  off,
  selected,
  accepted
};

/// Capacity conflicts are local to an expert. Ties use token order.
enum class Priority : uint8_t {
  token,
  probability,
  choice
};

struct alignas(8) Spec {
  uint32_t tokens = 0;
  uint32_t experts = 0;
  uint32_t top = 0;
  uint32_t groups = 1;
  uint32_t selected_groups = 1;
  uint32_t capacity = 0;
  uint32_t alignment = 1;
  float scale = 1;
  Scoring scoring = Scoring::softmax;
  Grouping grouping = Grouping::maximum;
  Normalize normalize = Normalize::selected;
  Priority priority = Priority::token;
  uint32_t reserved = 0;
  uint64_t epoch = 1;

  size_t group_width() const {
    return experts / groups;
  }

  size_t assignments() const {
    return size_t(tokens) * top;
  }

  size_t scores() const {
    return size_t(tokens) * experts;
  }

  size_t per_expert() const {
    return capacity ? kernels::minimum(capacity, tokens) : tokens;
  }

  size_t heap_slots() const {
    return size_t(top) + (groups == selected_groups ? 0 : selected_groups);
  }

  size_t candidates() const {
    return size_t(tokens) * heap_slots();
  }

  /// Each first assignment at an expert can consume an entire tile. Every
  /// subsequent tile at that expert needs another alignment assignments.
  uint64_t row_bound() const {
    uint64_t requests = uint64_t(tokens) * top;
    uint64_t first = kernels::minimum<uint64_t>(requests, experts);
    uint64_t by_traffic = first + (requests - first) / alignment;
    uint64_t by_capacity = uint64_t(experts) * kernels::ceil_div(per_expert(), alignment);
    return kernels::minimum(by_capacity, by_traffic) * alignment;
  }

  uint32_t rows() const {
    return static_cast<uint32_t>(row_bound());
  }

  size_t entry(size_t token, size_t expert) const {
    return token * experts + expert;
  }

  size_t slot(size_t token, size_t rank) const {
    return token * top + rank;
  }

  Status check() const {
    if (!tokens || !experts || !top || !alignment || !groups || !selected_groups
        || experts % groups || selected_groups > groups
        || top > group_width() * selected_groups) {
      return Status::invalid_shape;
    }
    if (scoring != Scoring::softmax && scoring != Scoring::sigmoid) {
      return Status::unsupported;
    }
    if (grouping == Grouping::corrected_pair) {
      if (scoring != Scoring::sigmoid || group_width() < 2) {
        return Status::invalid_argument;
      }
    } else if (grouping != Grouping::maximum) {
      return Status::unsupported;
    }
    if (normalize != Normalize::off && normalize != Normalize::selected
        && normalize != Normalize::accepted) {
      return Status::unsupported;
    }
    if (priority != Priority::token && priority != Priority::probability
        && priority != Priority::choice) {
      return Status::unsupported;
    }
    if (!kernels::finite(scale)) {
      return Status::nonfinite;
    }
    if (reserved || !epoch || scale <= 0) {
      return Status::invalid_argument;
    }
    if (uint64_t(tokens) * top > UINT32_MAX || uint64_t(tokens) * experts > SIZE_MAX
        || uint64_t(tokens) * (uint64_t(top) + selected_groups) > SIZE_MAX
        || row_bound() > UINT32_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

/// Compute an integer capacity from a rational factor applied to the
/// uniform load. The product of two uint32 values fits in uint64.
inline Status capacity_factor(const Spec& spec, uint32_t numerator,
                              uint32_t denominator, uint32_t minimum, uint32_t& output) {
  Status status = spec.check();
  if (status != Status::ok) {
    return status;
  }
  if (!numerator || !denominator || minimum > spec.tokens) {
    return Status::invalid_argument;
  }
  uint64_t scaled = uint64_t(spec.assignments()) * numerator;
  uint64_t divisor = uint64_t(spec.experts) * denominator;
  uint64_t limit = scaled / divisor + (scaled % divisor != 0);
  limit = kernels::maximum<uint64_t>(minimum, kernels::minimum<uint64_t>(spec.tokens, limit));
  output = static_cast<uint32_t>(limit);
  return Status::ok;
}

struct alignas(8) Inputs {
  Tensor logits;
  Tensor correction;
  Buffer enabled;

  Status check(const Spec& spec) const {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(logits, spec.tokens, spec.experts);
    if (status != Status::ok) {
      return status;
    }
    if (spec.grouping == Grouping::corrected_pair) {
      status = dnn::require_shape(correction, 1, spec.experts);
      if (status != Status::ok) {
        return status;
      }
    } else if (!correction.absent()) {
      return Status::invalid_argument;
    }
    return dnn::records<uint8_t>(enabled, spec.tokens, true);
  }

  bool overlaps(Region region) const {
    return logits.overlaps(region) || correction.overlaps(region) || enabled.region().overlaps(region);
  }

  bool overlaps(const Tensor& tensor) const {
    return overlaps(tensor.data.region()) || overlaps(tensor.scales.region());
  }

  Status active(size_t token, bool& value) const {
    if (token >= logits.rows) {
      return Status::invalid_argument;
    }
    Status status = dnn::records<uint8_t>(enabled, logits.rows, true);
    if (status != Status::ok) {
      return status;
    }
    if (enabled.absent()) {
      value = true;
    } else {
      uint8_t item = enabled.as<const uint8_t>()[token];
      if (item > 1) {
        return Status::malformed;
      }
      value = item != 0;
    }
    return Status::ok;
  }
};

inline double sigmoid(double x) {
  double tail = exp(-__builtin_fabs(x));
  return x >= 0 ? 1 / (1 + tail) : tail / (1 + tail);
}

static_assert(sizeof(Spec) == 48);

} // namespace aigpu::moe
