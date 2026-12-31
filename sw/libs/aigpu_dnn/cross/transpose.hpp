// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "attention.hpp"

namespace aigpu::dnn::cross::detail {

struct Seed {
  static bool required(const Model& m) {
    return m.attention();
  }

  static size_t tasks(const Model& m) {
    return m.geometry().q.rows();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Attention a = Attention::bind(data);
    Output output = Output::bind(data);
    auto rows = data.temporary(Mass);
    Pairs weighted{data.temporary(Weighted)};
    for (size_t row = range.begin; row < range.end; ++row) {
      Query query = a.g.decode(row);
      Row record;
      Status status = Row::read(rows, row, record);
      if (status != Status::ok) {
        return status;
      }
      for (size_t v = 0; v < a.g.v.depth; ++v) {
        size_t index = a.g.context(row, v);
        Total gradient;
        if (record.mass.value()) {
          size_t column = query.head * a.g.v.depth + v;
          gradient = output.transpose(a.g.token(query), column);
          if (!gradient.valid()) {
            return Status::overflow;
          }
        }
        a.context.set(index, gradient);
      }
      if (weighted.size()) {
        Total sum;
        if (record.mass.value()) {
          status = reduce(a, query, record, sum);
          if (status != Status::ok) {
            return status;
          }
        }
        weighted.set(row, sum);
      }
    }
    return Status::ok;
  }

private:
  static Status reduce(const Attention& a, Query query, const Row& record, Total& weighted) {
    auto interval = a.masks.window(query);
    size_t row = a.g.row(query);
    for (size_t k = interval.begin; k < interval.end; ++k) {
      double dropout = a.masks.dropout(row, k);
      if (!dropout || !a.masks.include(query, k)) {
        continue;
      }
      Score score;
      Status status = a.score(query, k, score);
      if (status != Status::ok) {
        return status;
      }
      double term = record.weight(score);
      if (term) {
        Total importance = a.importance(row, a.g.kv_row(query, k), dropout);
        ffn::multiply(weighted, importance.high, term);
        ffn::multiply(weighted, importance.low, term);
      }
    }
    return weighted.valid() ? Status::ok : Status::overflow;
  }
};

/// Regenerate an individual softmax edge. A dropped value still
/// contributes to the denominator, so its score can carry a gradient.
struct Edge {
  double value = 0;
  double dot = 0;
  double gain = 0;
  double gradient = 0;

  static Status evaluate(const Attention& a, Query query, size_t k, const Row& record,
                         Pairs weighted, bool logits, Edge& result) {
    size_t row = a.g.row(query);
    Score score;
    Status status = a.score(query, k, score);
    if (status != Status::ok) {
      return status;
    }
    Edge edge;
    double probability = record.probability(score);
    if (probability) {
      double dropout = a.masks.dropout(row, k);
      edge.value = probability * dropout;
      if (logits && score.slope) {
        if (row >= weighted.size()) {
          return Status::insufficient_storage;
        }
        Total direct = a.importance(row, a.g.kv_row(query, k), dropout);
        double gradient = record.derivative(score, probability, direct, weighted.get(row));
        edge.dot = gradient * a.factor(query.head);
        edge.gain = gradient * (score.dot * a.scale);
        edge.gradient = gradient;
        if (!__builtin_isfinite(edge.dot) || !__builtin_isfinite(edge.gradient)
            || !__builtin_isfinite(edge.gain)) {
          return Status::overflow;
        }
      }
    }
    result = edge;
    return Status::ok;
  }
};

struct Transpose {
  Attention attention;
  Span<double> records;
  Pairs weighted;
  Pairs heads;

  static Transpose bind(const Data& data) {
    return {Attention::bind(data), data.temporary(Mass),
            {data.temporary(Weighted)}, {data.temporary(HeadSlope)}};
  }

  Status query(size_t row) const {
    const auto& a = attention;
    auto dq = a.q.derivatives;
    size_t base = row * a.g.q.depth;
    if (dq.size()) {
      dq.clear(base, a.g.q.depth);
    }
    Row record;
    Status status = Row::read(records, row, record);
    if (status != Status::ok) {
      return status;
    }
    Total gain;
    Total slope;
    if (record.mass.value()) {
      Query q = a.g.decode(row);
      auto window = a.masks.window(q);
      for (size_t k = window.begin; k < window.end; ++k) {
        if (!a.masks.include(q, k)) {
          continue;
        }
        Edge edge;
        status = Edge::evaluate(a, q, k, record, weighted, true, edge);
        if (status != Status::ok) {
          return status;
        }
        if (heads.size()) {
          gain.add(edge.gain);
          ffn::multiply(slope, edge.gradient, a.position(q, k));
        }
        if (dq.size() && edge.dot) {
          size_t kv = a.g.kv_row(q, k);
          for (size_t d = 0; d < a.g.q.depth; ++d) {
            dq.add(base + d, edge.dot, a.k.at(kv, d));
          }
        }
      }
    }
    if (heads.size()) {
      heads.set(2 * row, gain);
      heads.set(2 * row + 1, slope);
    }
    return Status::ok;
  }

  /// One task per token and KV head owns the complete vector.
  /// It gathers over the query-head group, and over all batches
  /// when the context is shared. No cross-task accumulation is needed.
  Status memory(size_t kv) const {
    const auto& a = attention;
    size_t token = kv / a.g.k.heads;
    size_t key = token % a.g.keys;
    auto batches = a.g.batches_for(token);
    auto group = a.g.heads_for(kv % a.g.k.heads);
    if (a.k.derivatives.size()) {
      a.k.derivatives.clear(kv * a.g.k.depth, a.g.k.depth);
    }
    if (a.v.derivatives.size()) {
      a.v.derivatives.clear(kv * a.g.v.depth, a.g.v.depth);
    }
    for (size_t b = batches.begin; b < batches.end; ++b) {
      for (size_t t = 0; t < a.g.queries; ++t) {
        Query q{b, t, group.begin};
        auto window = a.masks.window(q);
        if (key < window.begin || key >= window.end || !a.masks.active(a.g.token(q))
            || !a.masks.include(q, key)) {
          continue;
        }
        for (; q.head < group.end; ++q.head) {
          Status status = accumulate(q, key, kv);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }

private:
  Status accumulate(Query query, size_t key, size_t kv) const {
    const auto& a = attention;
    auto dk = a.k.derivatives;
    auto dv = a.v.derivatives;
    size_t row = a.g.row(query);
    Row record;
    Status status = Row::read(records, row, record);
    if (status != Status::ok || !record.mass.value()) {
      return status;
    }
    Edge edge;
    status = Edge::evaluate(a, query, key, record, weighted, dk.size() != 0, edge);
    if (status != Status::ok) {
      return status;
    }
    if (dk.size() && edge.dot) {
      for (size_t d = 0; d < a.g.k.depth; ++d) {
        dk.add(kv * a.g.k.depth + d, edge.dot, a.q.at(row, d));
      }
    }
    if (dv.size() && edge.value) {
      for (size_t i = 0; i < a.g.v.depth; ++i) {
        Total gradient = a.context.get(a.g.context(row, i));
        size_t column = kv * a.g.v.depth + i;
        dv.add(column, edge.value, gradient.high);
        dv.add(column, edge.value, gradient.low);
      }
    }
    return Status::ok;
  }
};

struct Edges {
  static bool required(const Model& m) {
    return m.attention();
  }

  static size_t query_rows(const Model& m, const Geometry& g) {
    return m.dq() || m.head() ? g.q.rows() : 0;
  }

  static size_t tasks(const Model& m) {
    Geometry g = m.geometry();
    return query_rows(m, g) + (m.dk() || m.dv() ? g.k.rows() : 0);
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Transpose op = Transpose::bind(data);
    size_t split = query_rows(data.model, op.attention.g);
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status = i < split ? op.query(i) : op.memory(i - split);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::cross::detail
