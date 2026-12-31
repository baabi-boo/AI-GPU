// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "summary.hpp"

namespace aigpu::dnn {

struct alignas(8) ReductionInput {
  Tensor input;
  Domain domain;

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    return domain.check(input.rows, input.cols);
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || domain.overlaps(region);
  }

  /// Reduce a checked source interval. Masked lanes are never evaluated.
  Status accumulate(const tensor::Reader& reader, size_t row, size_t begin, size_t end,
                    Summary& result) const {
    if (row >= input.rows || begin > end || end > input.cols) {
      return Status::invalid_shape;
    }
    Selection selected;
    Status status = domain.select(row, input.cols, selected);
    if (status != Status::ok) {
      return status;
    }
    Selection active = selected.intersect(begin, end);
    Summary summary;
    for (size_t col = active.begin(); col < active.end(); ++col) {
      if (active.includes(col)) {
        float value;
        status = reader.read(row, col, value);
        if (status != Status::ok) {
          return status;
        }
        summary.add(static_cast<uint32_t>(col), value);
      }
    }
    result = summary;
    return Status::ok;
  }
};

/// Optionally retain full binary64 summaries alongside the scalar output.
/// The scalar tensor has one physical line of width one per input row.
struct alignas(8) ReductionOutput {
  Tensor values;
  Buffer summaries;
  Reduction reduction = Reduction::sum;
  uint8_t reserved[7]{};

  size_t elements() const {
    return values.rows;
  }

  bool overlaps(Region region) const {
    return values.overlaps(region) || summaries.region().overlaps(region);
  }

  Status check(size_t rows) const {
    for (uint8_t byte : reserved) {
      if (byte) {
        return Status::invalid_argument;
      }
    }
    if (!valid(reduction)) {
      return Status::unsupported;
    }
    if (values.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    Status status = require_shape(values, rows, 1, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    status = records<Summary>(summaries, rows, true);
    if (status != Status::ok) {
      return status;
    }
    return values.overlaps(summaries.region()) ? Status::overlap : Status::ok;
  }

  Status store(const tensor::Writer& writer, size_t row, const Summary& summary,
               Metrics& metrics) const {
    double raw;
    Status status = summary.value(reduction, raw);
    if (status != Status::ok) {
      return status;
    }
    float result;
    status = narrow(raw, result);
    if (status != Status::ok) {
      return status;
    }
    status = writer.store({row, 0, 1}, {&result, 1}, metrics);
    if (status == Status::ok && !summaries.absent()) {
      summaries.as<Summary>()[row] = summary;
    }
    return status;
  }

  template <typename Source>
  Status reduce(size_t workers, size_t worker, Metrics& metrics, Source read) const {
    kernels::Interval lines;
    Status status = kernels::partition(values.rows, workers, worker, lines);
    if (status != Status::ok || lines.begin == lines.end) {
      return status;
    }
    tensor::Writer writer;
    status = tensor::Writer::open(values, writer);
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = lines.begin; row < lines.end; ++row) {
      Summary summary;
      status = read(row, summary);
      if (status != Status::ok) {
        return status;
      }
      status = store(writer, row, summary, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct alignas(8) Reduce {
  ReductionInput source;
  ReductionOutput output;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return source.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = source.check();
    if (status != Status::ok) {
      return status;
    }
    status = output.check(source.input.rows);
    if (status != Status::ok) {
      return status;
    }
    if (source.overlaps(output.values.data.region())
        || source.overlaps(output.values.scales.region())
        || source.overlaps(output.summaries.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    tensor::Reader reader;
    Status status = tensor::Reader::open(source.input, reader);
    if (status != Status::ok) {
      return status;
    }
    return output.reduce(workers, worker, metrics, [&](size_t row, Summary& summary) {
      return source.accumulate(reader, row, 0, source.input.cols, summary);
    });
  }
};

/// One contiguous portion of a row. Its identity travels with the values
/// to detect a mismatched decomposition or a misplaced scratch record.
struct alignas(8) Partial {
  Summary summary;
  uint32_t row = 0;
  uint32_t part = 0;
  uint32_t start = 0;
  uint32_t stop = 0;
};

struct alignas(8) Partitions {
  Buffer storage;
  uint32_t rows = 0;
  uint32_t cols = 0;
  uint32_t parts = 0;
  uint32_t reserved = 0;

  size_t tasks() const {
    return static_cast<size_t>(rows) * parts;
  }

  Status bytes(size_t& result) const {
    if (!rows || !cols || !parts || parts > cols || reserved) {
      return Status::invalid_shape;
    }
    size_t count;
    if (!kernels::checked_mul(rows, parts, count)
        || !kernels::checked_mul(count, sizeof(Partial), result) || result > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }

  Status check() const {
    size_t size;
    Status status = bytes(size);
    if (status != Status::ok) {
      return status;
    }
    return storage.check(size, alignof(Partial));
  }

  Status combine(size_t row, Summary& output) const {
    if (row >= rows) {
      return Status::invalid_argument;
    }
    auto partials = storage.as<const Partial>();
    Summary result;
    for (uint32_t i = 0; i < parts; ++i) {
      const Partial& record = partials[row * parts + i];
      kernels::Interval columns;
      Status status = kernels::partition(cols, parts, i, columns);
      if (status != Status::ok) {
        return status;
      }
      if (record.row != row || record.part != i
          || record.start != columns.begin || record.stop != columns.end) {
        return Status::wrong_order;
      }
      status = result.merge(record.summary, columns.begin, columns.end);
      if (status != Status::ok) {
        return status;
      }
    }
    output = result;
    return Status::ok;
  }
};

struct alignas(8) PartialRows {
  ReductionInput source;
  Partitions partials;

  size_t elements() const {
    return 0;
  }

  bool overlaps(Region region) const {
    return source.overlaps(region) || partials.storage.region().overlaps(region);
  }

  Status check() const {
    Status status = source.check();
    if (status != Status::ok) {
      return status;
    }
    status = partials.check();
    if (status != Status::ok) {
      return status;
    }
    if (partials.rows != source.input.rows || partials.cols != source.input.cols) {
      return Status::invalid_shape;
    }
    return source.overlaps(partials.storage.region()) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    kernels::Interval tasks;
    Status status = kernels::partition(partials.tasks(), workers, worker, tasks);
    if (status != Status::ok || tasks.begin == tasks.end) {
      return status;
    }
    tensor::Reader reader;
    status = tensor::Reader::open(source.input, reader);
    if (status != Status::ok) {
      return status;
    }
    auto output = partials.storage.as<Partial>();
    for (size_t task = tasks.begin; task < tasks.end; ++task) {
      Partial record;
      record.row = static_cast<uint32_t>(task / partials.parts);
      record.part = static_cast<uint32_t>(task % partials.parts);
      kernels::Interval columns;
      status = kernels::partition(partials.cols, partials.parts, record.part, columns);
      if (status != Status::ok) {
        return status;
      }
      record.start = static_cast<uint32_t>(columns.begin);
      record.stop = static_cast<uint32_t>(columns.end);
      status = source.accumulate(reader, record.row, columns.begin, columns.end, record.summary);
      if (status != Status::ok) {
        return status;
      }
      output[task] = record;
    }
    return Status::ok;
  }
};

struct alignas(8) CombineRows {
  Partitions partials;
  ReductionOutput output;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return partials.storage.region().overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = partials.check();
    if (status != Status::ok) {
      return status;
    }
    status = output.check(partials.rows);
    if (status != Status::ok) {
      return status;
    }
    return output.overlaps(partials.storage.region()) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    return output.reduce(workers, worker, metrics, [&](size_t row, Summary& summary) {
      return partials.combine(row, summary);
    });
  }
};

using RowReduction = tensor::Launch<Reduce>;
using RowPieces = tensor::Launch<PartialRows>;
using RowMerge = tensor::Launch<CombineRows>;

static_assert(sizeof(Partial) == 88 && sizeof(Partitions) == 32);
static_assert(sizeof(RowReduction) == 232 && sizeof(RowPieces) == 176 && sizeof(RowMerge) == 160);

} // namespace aigpu::dnn
