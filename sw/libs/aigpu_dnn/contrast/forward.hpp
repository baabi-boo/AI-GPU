// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "distribution.hpp"

namespace aigpu::dnn::contrast::detail {

/// Both scans short-circuit dropped anchors. Negative-only rows
/// remain searchable and receive diagnostic predictions, even though
/// they cannot supply a supervised target of their own.
class Search {
public:
  explicit Search(const Data& data)
    : data_(data), score_(Scoring::from(data)) {}

  Search(const Data&&) = delete;

  Status evaluate(Index index, Partition& row, size_t& rank) const {
    Vector anchor;
    Status status = anchor.open(data_, index);
    if (status != Status::ok) {
      return status;
    }
    rank = 0;
    row = {};
    if (!anchor.label.active()) {
      return Status::ok;
    }
    Peak all;
    Peak target;
    status = scan(anchor, [&](size_t j, Total value, bool positive) {
      all.consider(j, value);
      if (positive) {
        target.consider(j, value);
      }
    });
    if (status != Status::ok) {
      return status;
    }
    if (!target.count && anchor.label.ordinary() && data_.model.has(AIGPU_CONTRAST_STRICT)) {
      return Status::malformed;
    }
    Terms candidates;
    Terms positives;
    Total others;
    rank = target.count ? 1 : 0;
    status = scan(anchor, [&](size_t j, Total value, bool positive) {
      double mass = candidates.add(all, j, value);
      if (positive) {
        positives.add(target, j, value);
      } else {
        others.add(mass);
        if (target.count && target.precedes(j, value)) {
          ++rank;
        }
      }
    });
    if (status != Status::ok) {
      return status;
    }
    row.all = candidates.finish(all);
    row.positives = positives.finish(target);
    row.negative_mass = others.value() / (1 + candidates.tail.value());
    if (row.negative_mass > 1) {
      row.negative_mass = 1;
    }
    return row.objective(data_.model);
  }

private:
  template <typename Visitor>
  Status scan(const Vector& anchor, Visitor visit) const {
    size_t n = anchor.index.candidates(data_.model);
    for (size_t j = 0; j < n; ++j) {
      Vector y;
      auto status = y.open(data_, anchor.index.opposite(j));
      if (status != Status::ok) {
        return status;
      }
      if (!y.label.active()) {
        continue;
      }
      bool positive = anchor.label.matches(y.label);
      auto logit = score_.logit(score_.similarity(anchor, y), y, positive);
      if (!logit.valid()) {
        return Status::overflow;
      }
      visit(j, logit, positive);
    }
    return Status::ok;
  }

  const Data& data_;
  Scoring score_;
};

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.rows();
  }

  static size_t elements(const Model& model) {
    return model.count(Statistics);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Search search(data);
    for (size_t i = range.begin; i < range.end; ++i) {
      Partition row;
      size_t rank;
      Status status = search.evaluate(Index::at(data.model, i), row, rank);
      if (status != Status::ok) {
        return status;
      }
      row.save(data, i);
      if (data.model.has(AIGPU_CONTRAST_STATS)) {
        status = report(data, i, row, rank, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  static Status report(const Data& data, size_t i, const Partition& row, size_t rank,
                       Metrics& metrics) {
    bool any = row.all.peak.count != 0;
    double result[Model::diagnostics] = {
      row.loss,
      double(row.positives.peak.count),
      any ? double(row.all.peak.index) : -1,
      any ? exp(-row.all.log_mass) : 0,
      row.positive_mass(),
      double(rank)
    };
    for (size_t j = 0; j < Model::diagnostics; ++j) {
      auto status = data.write(Statistics, i*Model::diagnostics+j, result[j], metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::contrast::detail
