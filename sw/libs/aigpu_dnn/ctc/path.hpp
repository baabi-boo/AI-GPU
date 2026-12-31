// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../summary.hpp"

namespace aigpu::dnn::ctc {

inline Total difference(Total left, Total right) {
  left.add(-right.high);
  left.add(-right.low);
  return left;
}

/// A reachable path carries a compensated log mass. Negative infinity
/// represents an empty path set, never a finite input with tiny mass.
/// Two large opposite log terms can cancel during posterior evaluation.
struct Path {
  Total log{-INFINITY, 0};

  static Path unit() {
    return Path{{0, 0}};
  }

  static Path load(const double* data) {
    return Path{{data[0], data[1]}};
  }

  void store(double* data) const {
    data[0] = log.high;
    data[1] = log.low;
  }

  bool reachable() const {
    return log.high != -INFINITY;
  }

  bool valid() const {
    return reachable() ? log.valid() : log.low == 0;
  }

  double mass() const {
    return reachable() ? exp(log.value()) : 0;
  }

  bool greater(const Path& other) const {
    return reachable() && (!other.reachable() || difference(log, other.log).value() > 0);
  }

  Path extend(Total emission) const {
    Path next = *this;
    if (reachable()) {
      next.log.merge(emission);
    }
    return next;
  }

  Path combine(const Path& suffix) const {
    return suffix.reachable() ? extend(suffix.log) : Path{};
  }

  /// Accumulate disjoint paths. A separate log1p term retains a
  /// runner-up more than 53 binary orders below the leading path.
  void join(const Path& other) {
    if (!other.reachable()) {
      return;
    }
    if (!reachable()) {
      *this = other;
      return;
    }
    double delta = difference(other.log, log).value();
    if (delta > 0) {
      log = other.log;
      delta = -delta;
    }
    log.add(log1p(exp(delta)));
  }
};

/// Each lane owns a contiguous slab of pairs of doubles. All reads
/// and writes are relative to a checked frame and validated lengths.
struct Paths {
  double* values;
  size_t count;

  Path get(size_t index) const {
    return Path::load(values + index * 2);
  }

  void set(size_t index, const Path& path) const {
    path.store(values + index * 2);
  }

  void clear() const {
    for (size_t i = 0; i < count; ++i) {
      set(i, Path{});
    }
  }

  void copy(const Paths& source) const {
    for (size_t i = 0; i < count; ++i) {
      set(i, source.get(i));
    }
  }

  void add(size_t index, const Path& path) const {
    Path destination = get(index);
    destination.join(path);
    set(index, destination);
  }
};

} // namespace aigpu::dnn::ctc
