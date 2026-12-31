// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cell.hpp"

namespace aigpu::dnn::rnnt {

namespace detail {

/// At entry the row contains paths arriving from the preceding frame
/// by a blank. Overwrite it from left to right with the complete alpha
/// after also admitting same-frame target transitions. Only blank
/// transitions seed the following frame.
inline Status advance(const Example& item, size_t time, Paths current, Paths next,
                      Total* rejected) {
  Path left;
  for (size_t u = 0; u < current.count; ++u) {
    Cell cell(item, time, u);
    Status status = cell.evaluate(false);
    if (status != Status::ok) {
      return status;
    }
    Path prefix = current.get(u);
    prefix.join(left);
    current.set(u, prefix);
    if (rejected && prefix.reachable() && cell.excluded > 0) {
      ffn::multiply(*rejected, prefix.mass(), cell.excluded);
    }
    if (next.values) {
      next.set(u, prefix.extend(cell.blank_log));
    }
    left = cell.emission(prefix);
  }
  return Status::ok;
}

inline Status forward(const Example& item) {
  auto first = item.alpha(0);
  first.clear();
  first.set(0, Path::unit());
  size_t stride = item.config.stride;
  Total rejected;
  auto previous = first;
  for (size_t t = 0; t < item.target.frames; ++t) {
    if (stride > 1 && !(t % stride)) {
      item.checkpoint(t / stride).copy(previous);
    }
    Paths next = item.alpha((t + 1) % 2);
    bool measure = item.model.normalized() && rejected.value() < .5;
    Status status = advance(item, t, previous, next, measure ? &rejected : nullptr);
    if (status != Status::ok) {
      return status;
    }
    if (stride == 1) {
      // Retain completed rows so a full tape skips all replay work.
      item.checkpoint(t).copy(previous);
    }
    previous = next;
  }
  Path result = previous.get(item.target.length);
  if (item.model.normalized() && result.reachable() && result.log.value() > -.7
      && rejected.value() >= 0 && rejected.value() < .5) {
    result = Path{{log1p(-rejected.value()), 0}};
  }
  return item.record(result);
}

class Replay {
public:
  explicit Replay(const Example& item)
      : item_(item) {}

  Replay(const Example&&) = delete;

  Status prepare(size_t begin, size_t end) const {
    size_t stride = item_.config.stride;
    if (!stride || begin >= end || end > item_.target.frames || begin % stride
        || end - begin > stride) {
      return Status::invalid_argument;
    }
    if (stride == 1) {
      return Status::ok;
    }
    item_.alpha(0).copy(item_.checkpoint(begin / stride));
    for (size_t t = begin; t < end; ++t) {
      Paths current = item_.alpha(t - begin);
      Paths next = t + 1 < end ? item_.alpha(t - begin + 1) : Paths{};
      Status status = advance(item_, t, current, next, nullptr);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Paths prefix(size_t begin, size_t time) const {
    return item_.config.stride == 1 ? item_.checkpoint(time) : item_.alpha(time - begin);
  }

private:
  const Example& item_;
};

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Example item(data, b);
      Status status = item.open();
      if (status == Status::ok) {
        status = forward(item);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Forward = batch::Pass<Model, detail::Forward>;

} // namespace aigpu::dnn::rnnt
