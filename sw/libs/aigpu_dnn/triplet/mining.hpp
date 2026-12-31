// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tuple.hpp"

namespace aigpu::dnn::triplet::detail {

struct Candidate {
  size_t index = UINT32_MAX;
  Distance distance;
  bool swap = false;

  bool present() const {
    return index != UINT32_MAX;
  }

  void offer(const Candidate& item, bool closest) {
    int order = item.distance.compare(distance);
    if (!present() || (closest ? order < 0 : order > 0)) {
      *this = item;
    }
  }
};

/// Scan the bank in physical row order. Fixed ordering and strict
/// comparisons make both ties and the semi-hard boundary reproducible
/// when changing worker counts. Never retain an all-pairs distance map.
class Miner {
public:
  explicit Miner(const Data& data)
    : data_(data), cfg_(data.model.config), geometry_(data),
      labels_(data.planes[Labels].as<const uint32_t>().data),
      groups_(data.planes[Groups].as<const uint32_t>().data) {}

  Miner(const Data&&) = delete;

  Status select(size_t item, Tuple& tuple) const {
    if (item >= cfg_.items) {
      return Status::invalid_argument;
    }
    tuple = {};
    if (!data_.model.mining()) {
      return supplied(item, tuple);
    }
    if (labels_[item] >= UINT32_MAX-1) {
      return Status::ok;
    }
    Vector anchor;
    auto status = geometry_.vector(item, anchor);
    Candidate pos;
    if (status == Status::ok) {
      status = positive(item, anchor, pos);
    }
    if (status != Status::ok || !pos.present()) {
      return status == Status::ok ? missing() : status;
    }
    Vector match;
    status = geometry_.vector(pos.index, match);
    Candidate neg;
    if (status == Status::ok) {
      status = negative(item, anchor, match, pos.distance, neg);
    }
    if (status != Status::ok || !neg.present()) {
      return status == Status::ok ? missing() : status;
    }
    tuple.rows[0] = item;
    tuple.rows[1] = pos.index;
    tuple.rows[2] = neg.index;
    tuple.swap = neg.swap;
    return tuple.evaluate(data_, item, pos.distance, neg.distance);
  }

private:
  Status missing() const {
    return data_.model.has(AIGPU_TRIPLET_STRICT) ? Status::malformed : Status::ok;
  }

  Status supplied(size_t item, Tuple& tuple) const {
    auto indices = data_.planes[Tuples].as<const uint32_t>().data + item*3;
    for (size_t j = 0; j < 3; ++j) {
      tuple.rows[j] = indices[j];
    }
    if (!tuple.valid(cfg_.rows)) {
      return Status::malformed;
    }
    if (!tuple.present()) {
      return Status::ok;
    }
    Vector anchor;
    Vector match;
    Distance pos;
    Candidate neg;
    auto status = geometry_.vector(indices[0], anchor);
    if (status == Status::ok) {
      status = geometry_.vector(indices[1], match);
    }
    if (status == Status::ok) {
      status = geometry_.measure(anchor, match, pos);
    }
    if (status == Status::ok) {
      status = measure(indices[2], anchor, match, neg);
    }
    if (status != Status::ok) {
      return status;
    }
    tuple.swap = neg.swap;
    return tuple.evaluate(data_, item, pos, neg.distance);
  }

  Status positive(size_t i, const Vector& anchor, Candidate& best) const {
    for (size_t j = 0; j < cfg_.rows; ++j) {
      if (i == j || labels_[i] != labels_[j] || (groups_ && groups_[i] == groups_[j])) {
        continue;
      }
      Candidate item;
      item.index = j;
      Vector target;
      auto status = geometry_.vector(j, target);
      if (status == Status::ok) {
        status = geometry_.measure(anchor, target, item.distance);
      }
      if (status != Status::ok) {
        return status;
      }
      best.offer(item, false);
    }
    return Status::ok;
  }

  Status measure(size_t j, const Vector& anchor, const Vector& match, Candidate& item) const {
    item.index = j;
    Vector other;
    auto status = geometry_.vector(j, other);
    if (status == Status::ok) {
      status = geometry_.measure(anchor, other, item.distance);
    }
    if (status == Status::ok && data_.model.has(AIGPU_TRIPLET_SWAP)) {
      Distance swapped;
      status = geometry_.measure(match, other, swapped);
      if (status == Status::ok && swapped.compare(item.distance) < 0) {
        item.distance = swapped;
        item.swap = true;
      }
    }
    return status;
  }

  Status negative(size_t i, const Vector& anchor, const Vector& match, const Distance& pos,
                  Candidate& best) const {
    Candidate fallback;
    for (size_t j = 0; j < cfg_.rows; ++j) {
      if (labels_[j] == UINT32_MAX || labels_[i] == labels_[j]) {
        continue;
      }
      Candidate item;
      auto status = measure(j, anchor, match, item);
      if (status != Status::ok) {
        return status;
      }
      if (cfg_.mining == AIGPU_TRIPLET_HARD || item.distance.compare(pos) > 0) {
        best.offer(item, true);
      } else if (cfg_.mining == AIGPU_TRIPLET_SEMI) {
        fallback.offer(item, false);
      }
    }
    if (!best.present()) {
      best = fallback;
    }
    return Status::ok;
  }

  const Data& data_;
  const Config& cfg_;
  Geometry geometry_;
  const uint32_t* labels_;
  const uint32_t* groups_;
};

struct Select {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.items;
  }

  static size_t elements(const Model& model) {
    return model.count(Report);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Miner miner(data);
    for (size_t i = range.begin; i < range.end; ++i) {
      Tuple selected;
      auto status = miner.select(i, selected);
      if (status == Status::ok && data.model.has(AIGPU_TRIPLET_REPORT)) {
        status = selected.report(data, i, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
      selected.store(data, i);
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::triplet::detail
