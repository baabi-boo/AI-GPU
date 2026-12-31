// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "index.hpp"

namespace aigpu::dnn::embedding {

/// Raw table reads preserve the encoder's physical orientation. The
/// replacement rows from clipping always use compact slot coordinates.
class Table {
public:
  static Status check(const Request& request, const Tensor& data, bool updated) {
    if (updated) {
      return fp32_matrix(data, request.capacity(), request.config.width, Access::input);
    }
    size_t rows = request.physical_rows();
    Status status = matrix(data, rows, request.config.width, Access::input);
    if (status != Status::ok || !rows) {
      return status;
    }
    quant::Shape shape;
    status = request.table_shape(true, shape);
    if (status != Status::ok) {
      return status;
    }
    auto expected = shape.spec;
    if (data.layout != shape.layout || data.format != expected.format
        || data.scaling != expected.scaling || data.tensor_scale != expected.tensor_scale) {
      return Status::invalid_layout;
    }
    return Status::ok;
  }

  static Status open(const Request& request, const Tensor& data, bool updated, Table& result) {
    Status status = check(request, data, updated);
    Table table;
    if (status == Status::ok && !data.absent()) {
      status = tensor::Reader::open(data, table.reader_);
    }
    if (status == Status::ok) {
      table.compact_ = updated || request.compact_table();
      result = table;
    }
    return status;
  }

  static Status open(const Request&, const Tensor&&, bool, Table&) = delete;

  Status read(size_t row, size_t slot, size_t column, float& result) const {
    return reader_.read(compact_ ? slot : row, column, result);
  }

private:
  tensor::Reader reader_;
  bool compact_ = false;
};

struct alignas(8) Norm {
  double length = 0;
  double factor = 1;
  uint32_t row = missing;
  uint32_t clipped = 0;

  Status check(const Request& request, uint32_t expected) const {
    if (row != expected || !__builtin_isfinite(length) || length < 0
        || !__builtin_isfinite(factor) || factor <= 0 || factor > 1
        || clipped != static_cast<uint32_t>(length > request.config.max_norm)) {
      return Status::malformed;
    }
    if ((expected == missing && length != 0) || (!clipped && factor != 1)) {
      return Status::malformed;
    }
    if (clipped) {
      double reconstructed = (length + request.config.epsilon) * factor;
      double maximum = request.config.max_norm;
      if (__builtin_fabs(reconstructed - maximum) > 4 * 0x1p-52 * maximum) {
        return Status::malformed;
      }
    }
    return Status::ok;
  }
};

/// Divide by the largest magnitude before raising to p. This permits
/// both very large p and rows near the ends of the FP32 exponent range.
class Length {
public:
  static Status measure(const Request& request, const Table& table,
                        size_t slot, uint32_t row, Norm& result) {
    const auto& config = request.config;
    double maximum = 0;
    for (size_t col = 0; col < config.width; ++col) {
      float value;
      Status status = table.read(row, slot, col, value);
      if (status != Status::ok) {
        return status;
      }
      maximum = kernels::maximum(maximum, __builtin_fabs(static_cast<double>(value)));
    }
    double length = maximum;
    if (maximum > 0 && __builtin_isfinite(config.order)) {
      Total total;
      for (size_t col = 0; col < config.width; ++col) {
        float value;
        Status status = table.read(row, slot, col, value);
        if (status != Status::ok) {
          return status;
        }
        total.add(power(__builtin_fabs(static_cast<double>(value)) / maximum, config.order));
      }
      length *= root(total.value(), config.order);
    }
    Norm norm{length, 1, row, 0};
    if (length > config.max_norm) {
      norm.factor = config.max_norm / (length + config.epsilon);
      norm.clipped = 1;
    }
    Status status = norm.check(request, row);
    if (status == Status::ok) {
      result = norm;
    }
    return status;
  }

private:
  static double power(double x, double p) {
    if (p == 1 || x == 0 || x == 1) {
      return x;
    }
    return p == 2 ? x * x : pow(x, p);
  }

  static double root(double x, double p) {
    if (p == 1 || x == 1) {
      return x;
    }
    return p == 2 ? sqrt(x) : pow(x, 1.0 / p);
  }
};

/// Each worker owns all replacements for a subset of the distinct
/// referenced rows. Padding participates in max-norm just as in lookup.
struct alignas(8) Renormalize {
  Index index;
  Tensor table;
  Tensor updated;
  Buffer norms;

  size_t elements() const {
    return updated.elements();
  }

  size_t tasks() const {
    return index.request.capacity();
  }

  bool overlaps(Region region) const {
    return index.overlaps(region) || table.overlaps(region) || updated.overlaps(region)
        || norms.region().overlaps(region);
  }

  Status check() const {
    const auto& request = index.request;
    if (!request.clipping()) {
      return Status::wrong_order;
    }
    Status status = index.check();
    if (status == Status::ok) {
      status = Table::check(request, table, false);
    }
    if (status == Status::ok) {
      status = fp32_matrix(updated, tasks(), request.config.width, Access::writable);
    }
    if (status == Status::ok) {
      status = storage<Norm>(norms, tasks());
    }
    if (status != Status::ok) {
      return status;
    }
    if (index.overlaps(updated) || index.overlaps(norms.region()) || table.overlaps(updated)
        || table.overlaps(norms.region()) || updated.overlaps(norms.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval interval;
    Status status = kernels::partition(tasks(), workers, worker, interval);
    if (status != Status::ok || interval.begin == interval.end) {
      return status;
    }
    Cursor cursor;
    status = Cursor::open(index, cursor);
    Table reader;
    if (status == Status::ok) {
      status = Table::open(index.request, table, false, reader);
    }
    RowWriter<1> writer;
    if (status == Status::ok) {
      status = writer.open({{&updated}});
    }
    if (status != Status::ok) {
      return status;
    }
    auto saved = norms.as<Norm>();
    for (size_t slot = interval.begin; slot < interval.end; ++slot) {
      Norm norm;
      if (slot < index.count.touched) {
        Group group;
        status = cursor.group(slot, group);
        if (status == Status::ok) {
          status = Length::measure(index.request, reader, slot, group.row, norm);
        }
        if (status != Status::ok) {
          return status;
        }
      }
      status = writer.start(slot);
      if (status != Status::ok) {
        return status;
      }
      for (size_t col = 0; col < updated.cols; ++col) {
        float cell[1]{};
        if (slot < index.count.touched) {
          float value;
          status = reader.read(norm.row, slot, col, value);
          if (status == Status::ok) {
            status = narrow(norm.factor * value, cell[0]);
          }
          if (status != Status::ok) {
            return status;
          }
        }
        status = writer.push(cell, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      saved[slot] = norm;
    }
    return writer.finish();
  }
};

static_assert(sizeof(Norm) == 24 && sizeof(Renormalize) == 272);

} // namespace aigpu::dnn::embedding
