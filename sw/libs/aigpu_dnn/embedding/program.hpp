// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "plan.hpp"

namespace aigpu::dnn::embedding {

/// Bind the same typed operations to host arrays or device slices.
/// The max winners and normalized rows remain resident until the last
/// derivative has consumed them.
class Program {
public:
  static Status build(const Plan& plan, Cardinality count, const Views& views, Program& output) {
    if (!plan.ready()) {
      return Status::wrong_order;
    }
    Status status = validate(plan, views);
    if (status != Status::ok) {
      return status;
    }
    Index index{plan.request(), count, views[token_records], views[positions],
                views[row_groups], views[bag_records]};
    status = index.check();
    Program program;
    if (status == Status::ok) {
      status = program.bind(index, views);
    }
    if (status == Status::ok) {
      program.ready_ = true;
      output = program;
    }
    return status;
  }

  template <typename Runner>
  Status execute(Runner& runner) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    Status status = Status::ok;
    if (normalize_.elements()) {
      status = runner.run(normalize_);
    }
    if (status == Status::ok && gather_.elements()) {
      status = runner.run(gather_);
    }
    if (status == Status::ok && table_.elements()) {
      status = runner.run(table_);
    }
    if (status == Status::ok && sample_.elements()) {
      status = runner.run(sample_);
    }
    return status;
  }

private:
  bool ready_ = false;
  Renormalize normalize_;
  Gather gather_;
  TableGradient table_;
  SampleGradient sample_;

  static Status validate(const Plan& plan, const Views& views) {
    for (size_t i = 0; i < sections; ++i) {
      size_t size = plan.address(i).bytes;
      Buffer part = views.records[i];
      if (part.bytes != size) {
        return Status::invalid_shape;
      }
      Status status = part.check(size);
      if (status != Status::ok) {
        return status;
      }
      for (size_t j = 0; j < i; ++j) {
        if ((!plan.upload(i) || !plan.upload(j)) && part.region().overlaps(views.records[j].region())) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }

  static Status dense(Buffer data, size_t rows, size_t width, Access access, Tensor& view) {
    if (!rows) {
      return data.check(0);
    }
    quant::Shape shape{rows, width, Layout::row_major, {}};
    return Tensor::bind(shape, data, {}, access, view);
  }

  Status bind(const Index& index, const Views& views) {
    Request request = index.request;
    size_t width = request.config.width;
    Tensor table;
    Status status = Status::ok;
    if (request.physical_rows()) {
      quant::Shape shape;
      status = request.table_shape(true, shape);
      if (status == Status::ok) {
        status = Tensor::bind(shape, views[payload], views[metadata], Access::input, table);
      }
    }
    if (status == Status::ok && request.clipping()) {
      Tensor updated;
      status = dense(views[replacements], request.capacity(), width, Access::writable, updated);
      if (status == Status::ok) {
        normalize_ = {index, table, updated, views[norm_records]};
        status = normalize_.check();
        table = updated;
      }
    }
    Tensor output;
    if (status == Status::ok) {
      status = dense(views[destinations], request.output_rows(), width, Access::writable, output);
    }
    if (status == Status::ok) {
      gather_ = {index, table, views[weights], output, views[winners]};
      status = gather_.check();
    }
    Tensor dy;
    if (status == Status::ok && request.needs_upstream()) {
      status = dense(views[derivatives], request.output_rows(), width, Access::input, dy);
    }
    if (status == Status::ok && request.has(AIGPU_EMB_TABLE_GRAD)) {
      Tensor gradient;
      status = dense(views[table_gradient], request.gradient_rows(), width, Access::writable, gradient);
      if (status == Status::ok) {
        table_ = {index, dy, views[weights], views[winners], gradient};
        status = table_.check();
      }
    }
    if (status == Status::ok && request.has(AIGPU_EMB_SAMPLE_GRAD)) {
      Tensor gradient;
      status = dense(views[sample_gradient], request.config.tokens, 1, Access::writable, gradient);
      if (status == Status::ok) {
        sample_ = {index, table, dy, gradient};
        status = sample_.check();
      }
    }
    return status;
  }
};

} // namespace aigpu::dnn::embedding
