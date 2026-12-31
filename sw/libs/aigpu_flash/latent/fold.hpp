// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::flash::latent {

/// Fold the query up-projection and the attention output projection
/// into the compact basis. The query input width is the Q adapter rank
/// or the hidden width when the model has no query adapter.
struct alignas(8) Basis {
  Contract spec;
  uint32_t query_width = 0;
  uint32_t output_width = 0;

  Status check() const {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    if (!query_width || !output_width) {
      return Status::invalid_shape;
    }
    const auto& grid = spec.grid;
    auto compact = spec.compact();
    if (grid.heads > UINT32_MAX / grid.width || grid.heads > UINT32_MAX / grid.values
        || grid.heads > UINT32_MAX / compact.width) {
      return Status::overflow;
    }
    return Status::ok;
  }

  size_t tokens() const {
    return static_cast<size_t>(spec.grid.batches) * spec.grid.queries;
  }

  size_t query_rows(bool folded) const {
    return static_cast<size_t>(spec.grid.heads) * (folded ? spec.compact().width : spec.grid.width);
  }

  size_t value_columns(bool folded) const {
    return static_cast<size_t>(spec.grid.heads) * (folded ? spec.rank : spec.grid.values);
  }

  Status query(const Tensor& tensor, bool folded, Access access) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    return require_shape(tensor, query_rows(folded), query_width, access);
  }

  Status output(const Tensor& tensor, bool folded, Access access) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    return require_shape(tensor, output_width, value_columns(folded), access);
  }
};

struct alignas(8) Projections {
  Tensor query;
  Tensor kv;
  Tensor output;

  Status check(const Basis& basis, Access access) const {
    Status status = basis.query(query, false, access);
    if (status != Status::ok) {
      return status;
    }
    status = basis.spec.weights(kv, access);
    if (status != Status::ok) {
      return status;
    }
    status = basis.output(output, false, access);
    if (status != Status::ok) {
      return status;
    }
    if (access == Access::writable
        && (query.overlaps(kv) || query.overlaps(output) || kv.overlaps(output))) {
      return Status::overlap;
    }
    size_t cells;
    if (!kernels::checked_add(query.elements(), kv.elements(), cells)
        || !kernels::checked_add(cells, output.elements(), cells)) {
      return Status::overflow;
    }
    return Status::ok;
  }

  bool overlaps(Region region) const {
    return query.overlaps(region) || kv.overlaps(region) || output.overlaps(region);
  }

  size_t elements() const {
    return query.elements() + kv.elements() + output.elements();
  }

  size_t tasks() const {
    return kernels::maximum(query.chunks(), kernels::maximum(kv.chunks(), output.chunks()));
  }
};

struct alignas(8) Folded {
  Tensor query;
  Tensor output;

  Status check(const Basis& basis, Access access = Access::input) const {
    Status status = basis.query(query, true, access);
    if (status != Status::ok) {
      return status;
    }
    status = basis.output(output, true, access);
    if (status != Status::ok) {
      return status;
    }
    if (access == Access::writable && query.overlaps(output)) {
      return Status::overlap;
    }
    size_t cells;
    return kernels::checked_add(query.elements(), output.elements(), cells)
         ? Status::ok : Status::overflow;
  }

  bool overlaps(Region region) const {
    return query.overlaps(region) || output.overlaps(region);
  }

  size_t elements() const {
    return query.elements() + output.elements();
  }

  size_t tasks() const {
    return kernels::maximum(query.chunks(), output.chunks());
  }
};

/// Two independently strided lines of logical tensor coordinates.
/// A zero column increment traverses rows, e.g. a projection column.
class Line {
public:
  static Line down(const tensor::Reader& tensor, size_t row, size_t column) {
    return {tensor, row, column, 1, 0};
  }

  static Line across(const tensor::Reader& tensor, size_t row, size_t column = 0) {
    return {tensor, row, column, 0, 1};
  }

  static Line down(const tensor::Reader&&, size_t, size_t) = delete;
  static Line across(const tensor::Reader&&, size_t, size_t = 0) = delete;

  Status load(size_t i, float& result) const {
    return tensor.read(row + i * row_step, column + i * column_step, result);
  }

  Status accumulate(Line other, size_t count, dnn::Total& sum) const {
    for (size_t i = 0; i < count; ++i) {
      float left;
      Status status = load(i, left);
      if (status != Status::ok) {
        return status;
      }
      float right;
      status = other.load(i, right);
      if (status != Status::ok) {
        return status;
      }
      sum.add(static_cast<double>(left) * right);
    }
    return Status::ok;
  }

  Status dot(Line other, size_t count, float& result) const {
    dnn::Total sum;
    Status status = accumulate(other, count, sum);
    return status == Status::ok ? narrow(sum.value(), result) : status;
  }

private:
  const tensor::Reader& tensor;
  size_t row;
  size_t column;
  size_t row_step;
  size_t column_step;

  Line(const tensor::Reader& source, size_t first_row, size_t first_col,
       size_t delta_row, size_t delta_col)
      : tensor(source)
      , row(first_row)
      , column(first_col)
      , row_step(delta_row)
      , column_step(delta_col) {}
};

/// One-time conversion for a layer. The position-projection rows are
/// copied unchanged. Rotary mixing therefore remains outside the matrix
/// product and can vary with each query position.
struct alignas(8) Fold {
  Basis basis;
  Projections original;
  Folded output;

  size_t elements() const {
    return output.elements();
  }

  size_t tasks() const {
    return output.tasks();
  }

  bool overlaps(Region region) const {
    return original.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = original.check(basis, Access::input);
    if (status != Status::ok) {
      return status;
    }
    status = output.check(basis, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    return intersects(original, output.query) || intersects(original, output.output)
         ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    tensor::Reader q;
    tensor::Reader kv;
    tensor::Reader o;
    Status status = tensor::Reader::open(original.query, q);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(original.kv, kv);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(original.output, o);
    if (status != Status::ok) {
      return status;
    }
    const auto& spec = basis.spec;
    const auto& grid = spec.grid;
    size_t width = spec.compact().width;
    tensor::Destinations<1> query{{&output.query}};
    status = query.assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      size_t head = row / width;
      size_t channel = row % width;
      size_t start = head * grid.width;
      if (channel >= spec.rank) {
        return q.read(start + spec.content() + (channel - spec.rank), col, cell[0]);
      }
      size_t first = spec.projection_row(grid.kv_head(head), false, 0);
      return Line::down(q, start, col).dot(Line::down(kv, first, channel), spec.content(), cell[0]);
    });
    if (status != Status::ok) {
      return status;
    }
    tensor::Destinations<1> values{{&output.output}};
    return values.assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      size_t head = col / spec.rank;
      size_t channel = col % spec.rank;
      size_t first = spec.projection_row(grid.kv_head(head), true, 0);
      return Line::across(o, row, head * grid.values).dot(Line::down(kv, first, channel),
                                                         grid.values, cell[0]);
    });
  }
};

using FoldLaunch = tensor::Launch<Fold>;

static_assert(sizeof(Basis) == 48 && sizeof(FoldLaunch) == 408);

} // namespace aigpu::flash::latent
