// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "path.hpp"

namespace aigpu::dnn::ctc {

/// The expanded state sequence alternates blanks with transcript
/// positions. Distinct positions can represent the same class.
struct Target {
  const uint32_t* labels = nullptr;
  const uint32_t* first = nullptr;
  const uint32_t* stop = nullptr;
  uint32_t blank = 0;
  size_t length = 0;
  size_t frames = 0;

  size_t states() const {
    return length * 2 + 1;
  }

  size_t finals() const {
    return length ? states() - 2 : 0;
  }

  uint32_t label(size_t state) const {
    return state & 1 ? labels[state / 2] : blank;
  }

  bool allowed(size_t state, size_t time) const {
    if (!first || !(state & 1)) {
      return true;
    }
    size_t position = state / 2;
    return first[position] <= time && time < stop[position];
  }

  bool skip(size_t destination) const {
    return destination >= 3 && (destination & 1)
        && label(destination) != label(destination - 2);
  }

  size_t minimum_frames() const {
    size_t count = length;
    for (size_t i = 1; i < length; ++i) {
      count += labels[i - 1] == labels[i];
    }
    return count;
  }

  Status check(size_t classes) const {
    if (blank >= classes || (length && !labels) || bool(first) != bool(stop)) {
      return Status::invalid_shape;
    }
    for (size_t i = 0; i < length; ++i) {
      if (labels[i] == blank || labels[i] >= classes) {
        return Status::malformed;
      }
      if (first && (first[i] > stop[i] || stop[i] > frames)) {
        return Status::malformed;
      }
    }
    return Status::ok;
  }

  static Status load(const Data& data, size_t batch, Target& result) {
    const auto& c = data.model.config;
    if (batch >= c.batches) {
      return Status::invalid_argument;
    }
    auto integers = [&](size_t slot) {
      return data.planes[slot].as<const uint32_t>().data;
    };
    size_t frames = integers(InputLengths)[batch];
    size_t length = integers(TargetLengths)[batch];
    if (frames > c.tokens || length > c.targets) {
      return Status::malformed;
    }
    size_t base = batch * c.targets;
    Target next;
    next.blank = c.blank;
    next.length = length;
    next.frames = frames;
    if (length) {
      next.labels = integers(Targets) + base;
      if (data.model.has(AIGPU_CTC_WINDOWS)) {
        next.first = integers(First) + base;
        next.stop = integers(Stop) + base;
      }
    }
    Status status = next.check(c.classes);
    if (status == Status::ok) {
      result = next;
    }
    return status;
  }

  /// Prefixes end immediately before the new emission. For successive
  /// equal labels the blank in between is mandatory.
  Path incoming(const Paths& prefix, size_t state) const {
    Path path = prefix.get(state);
    if (state) {
      path.join(prefix.get(state - 1));
      if (skip(state)) {
        path.join(prefix.get(state - 2));
      }
    }
    return path;
  }

  Path finish(const Paths& prefix) const {
    Path path = prefix.get(states() - 1);
    if (length) {
      path.join(prefix.get(states() - 2));
    }
    return path;
  }
};

/// Every legal next emission has a unique successor. Only the current
/// label, an adjacent state and a skip can be selected from a prefix.
struct Choices {
  uint32_t classes[3]{};
  size_t count = 0;

  static Choices after(const Target& target, size_t origin, size_t time) {
    Choices list;
    size_t end = kernels::minimum(origin + 3, target.states());
    for (size_t state = origin; state < end; ++state) {
      if ((state - origin < 2 || target.skip(state)) && target.allowed(state, time)) {
        list.classes[list.count++] = target.label(state);
      }
    }
    return list;
  }

  bool contains(uint32_t label) const {
    for (size_t i = 0; i < count; ++i) {
      if (label == classes[i]) {
        return true;
      }
    }
    return false;
  }
};

} // namespace aigpu::dnn::ctc
