// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../rows.hpp"

namespace aigpu::dnn::optim {

using Configuration = aigpu_opt_shape;
using Group = aigpu_opt_group;
using Summary = aigpu_opt_summary;
using Scaling = aigpu_opt_scaling;
using ScaleState = aigpu_opt_scale_state;

inline constexpr uint32_t state_mask = AIGPU_OPT_FIRST | AIGPU_OPT_SECOND | AIGPU_OPT_THIRD;

inline Status validate(const Configuration& shape) {
  if (!shape.rows || !shape.cols || !shape.groups) {
    return Status::invalid_shape;
  }
  size_t elements;
  if (!kernels::checked_mul(shape.rows, shape.cols, elements)
      || elements > PTRDIFF_MAX / sizeof(float)) {
    return Status::overflow;
  }
  if (shape.groups > elements) {
    return Status::invalid_shape;
  }
  if (shape.norm > AIGPU_OPT_INFINITY || shape.flags & ~AIGPU_OPT_ALLOW_SKIP || shape.reserved) {
    return Status::unsupported;
  }
  if (!kernels::finite(shape.loss_scale) || !kernels::finite(shape.max_norm)
      || !kernels::finite(shape.max_value) || !kernels::finite(shape.clip_epsilon)) {
    return Status::nonfinite;
  }
  if (shape.loss_scale <= 0 || shape.max_norm < 0 || shape.max_value < 0 || shape.clip_epsilon < 0) {
    return Status::invalid_argument;
  }
  return Status::ok;
}

inline bool active(const Group& group) {
  return group.algorithm != AIGPU_OPT_HOLD;
}

inline bool adam(const Group& group) {
  return group.algorithm == AIGPU_OPT_ADAM || group.algorithm == AIGPU_OPT_ADAMW;
}

/// All channels have the full logical shape. The union over ranges
/// determines which channels a caller must provide.
inline uint32_t states(const Group& group) {
  switch (group.algorithm) {
  case AIGPU_OPT_SGD:
    return group.beta1 ? AIGPU_OPT_FIRST : 0;
  case AIGPU_OPT_ADAM:
  case AIGPU_OPT_ADAMW:
    return AIGPU_OPT_FIRST | AIGPU_OPT_SECOND | (group.flags & AIGPU_OPT_AMSGRAD ? AIGPU_OPT_THIRD : 0);
  case AIGPU_OPT_LION:
    return AIGPU_OPT_FIRST;
  case AIGPU_OPT_ADAGRAD:
    return AIGPU_OPT_SECOND;
  case AIGPU_OPT_RMSPROP:
    return (group.beta1 ? AIGPU_OPT_FIRST : 0) | AIGPU_OPT_SECOND
         | (group.flags & AIGPU_OPT_CENTERED ? AIGPU_OPT_THIRD : 0);
  default:
    return 0;
  }
}

inline Status validate(const Group& group) {
  if (group.algorithm > AIGPU_OPT_RMSPROP) {
    return Status::unsupported;
  }
  const double values[] = {group.beta1, group.beta2, group.learning_rate, group.weight_decay,
                           group.epsilon, group.dampening, group.lr_decay};
  for (double x : values) {
    if (!__builtin_isfinite(x)) {
      return Status::nonfinite;
    }
    if (x < 0 || x > 0x1.fffffep127 || (!active(group) && x != 0)) {
      return Status::invalid_argument;
    }
  }
  if (!active(group)) {
    return !group.step && !group.flags ? Status::ok : Status::invalid_argument;
  }
  if (!group.step || group.beta1 >= 1 || group.beta2 >= 1 || group.dampening > 1) {
    return Status::invalid_argument;
  }
  uint32_t flags = AIGPU_OPT_MAXIMIZE;
  bool denominator = true;
  switch (group.algorithm) {
  case AIGPU_OPT_SGD:
    flags |= AIGPU_OPT_NESTEROV;
    denominator = false;
    if (group.beta2 || (!group.beta1 && group.dampening)
        || ((group.flags & AIGPU_OPT_NESTEROV) && (!group.beta1 || group.dampening))) {
      return Status::invalid_argument;
    }
    break;
  case AIGPU_OPT_ADAM:
  case AIGPU_OPT_ADAMW:
    flags |= AIGPU_OPT_AMSGRAD;
    break;
  case AIGPU_OPT_LION:
    denominator = false;
    break;
  case AIGPU_OPT_ADAGRAD:
    if (group.beta1 || group.beta2) {
      return Status::invalid_argument;
    }
    break;
  case AIGPU_OPT_RMSPROP:
    flags |= AIGPU_OPT_CENTERED;
    break;
  default:
    return Status::unsupported;
  }
  if (group.flags & ~flags) {
    return Status::unsupported;
  }
  if ((group.epsilon > 0) != denominator || (denominator && group.epsilon < 0x1p-149)
      || (group.dampening && group.algorithm != AIGPU_OPT_SGD)
      || (group.lr_decay && group.algorithm != AIGPU_OPT_ADAGRAD)) {
    return Status::invalid_argument;
  }
  return Status::ok;
}

struct LayoutInfo {
  uint64_t active = 0;
  uint32_t states = 0;
};

/// Fully validate a host-readable table. Group ends can cross row
/// boundaries. Logical intervals partition the complete parameter.
inline Status inspect(const Configuration& shape, Span<const Group> groups, LayoutInfo& output) {
  Status status = validate(shape);
  if (status == Status::ok) {
    status = groups.check(shape.groups);
  }
  if (status != Status::ok) {
    return status;
  }
  uint64_t elements = uint64_t(shape.rows) * shape.cols;
  uint64_t first = 0;
  LayoutInfo info;
  for (size_t i = 0; i < shape.groups; ++i) {
    const auto& group = groups[i];
    if (group.end <= first || group.end > elements) {
      return Status::invalid_shape;
    }
    status = validate(group);
    if (status != Status::ok) {
      return status;
    }
    if (active(group)) {
      info.active += group.end - first;
    }
    info.states |= states(group);
    first = group.end;
  }
  if (first != elements) {
    return Status::invalid_shape;
  }
  output = info;
  return Status::ok;
}

/// Device metadata. Descriptor checks never dereference device storage
/// on the host. Validation against the table runs with the reduction.
struct alignas(8) Rules {
  Configuration shape{};
  Buffer table;
  uint64_t active = 0;
  uint32_t channels = 0;
  uint32_t reserved = 0;
  uint64_t generation = 1;

  size_t cells() const {
    return size_t(shape.rows) * shape.cols;
  }

  bool present(size_t slot) const {
    return slot == 0 || (slot <= 3 && (channels & (1u << (slot - 1))));
  }

  Status check() const {
    Status status = validate(shape);
    if (status != Status::ok) {
      return status;
    }
    if (!generation || reserved || channels & ~state_mask || active > cells()) {
      return Status::invalid_argument;
    }
    return records<Group>(table, shape.groups);
  }

  /// Keep the group table and inputs immutable within a generation.
  bool matches(const Rules& other) const {
    return generation == other.generation && table.address == other.table.address
        && table.bytes == other.table.bytes && active == other.active && channels == other.channels
        && shape.rows == other.shape.rows && shape.cols == other.shape.cols && !other.reserved
        && shape.groups == other.shape.groups && shape.norm == other.shape.norm
        && shape.flags == other.shape.flags && !other.shape.reserved
        && shape.loss_scale == other.shape.loss_scale && shape.max_value == other.shape.max_value
        && shape.max_norm == other.shape.max_norm && shape.clip_epsilon == other.shape.clip_epsilon;
  }

  Status verify() const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    LayoutInfo info;
    status = inspect(shape, table.as<const Group>(), info);
    if (status != Status::ok) {
      return status;
    }
    return active == info.active && channels == info.states ? Status::ok : Status::wrong_order;
  }

  static Status bind(const Configuration& shape, Span<const Group> groups, Rules& result) {
    LayoutInfo info;
    Status status = inspect(shape, groups, info);
    if (status == Status::ok) {
      Buffer table{reinterpret_cast<uintptr_t>(groups.data), shape.groups * sizeof(Group)};
      result = {shape, table, info.active, info.states, 0};
    }
    return status;
  }
};

/// Device kernels start each independent interval by binary search.
/// A cursor caches a copy of the selected group, so a subsequent lookup
/// within that interval needs no table access.
class Cursor {
public:
  /// Keep the borrowed table immutable while this cursor is active.
  Status open(const Rules& rules) {
    Status status = rules.check();
    if (status == Status::ok) {
      rules_ = rules;
      selected_ = {};
      start_ = 0;
    }
    return status;
  }

  Status locate(size_t index) {
    if (index >= rules_.cells()) {
      return Status::invalid_argument;
    }
    if (index >= start_ && index < selected_.end) {
      return Status::ok;
    }
    auto groups = rules_.table.as<const Group>();
    size_t lo = 0;
    size_t hi = rules_.shape.groups;
    while (lo < hi) {
      size_t middle = lo + (hi - lo) / 2;
      if (index < groups[middle].end) {
        hi = middle;
      } else {
        lo = middle + 1;
      }
    }
    if (lo == rules_.shape.groups || groups[lo].end > rules_.cells()) {
      return Status::malformed;
    }
    uint64_t begin = lo ? groups[lo - 1].end : 0;
    if (begin > index || index >= groups[lo].end) {
      return Status::malformed;
    }
    Status status = validate(groups[lo]);
    if (status != Status::ok) {
      return status;
    }
    if (states(groups[lo]) & ~rules_.channels) {
      return Status::wrong_order;
    }
    selected_ = groups[lo];
    start_ = begin;
    return Status::ok;
  }

  Group selected() const {
    return selected_;
  }

private:
  Rules rules_;
  Group selected_{};
  uint64_t start_ = 0;
};

static_assert(sizeof(Configuration) == 40 && sizeof(Group) == 80 && sizeof(Summary) == 80);
static_assert(sizeof(Rules) == 80);

} // namespace aigpu::dnn::optim
